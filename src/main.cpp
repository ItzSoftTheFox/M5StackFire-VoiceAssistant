#include <M5Unified.h>
#include <driver/adc.h>
#include <FastLED.h>
#include <stdint.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <BluetoothSerial.h>
#include <lwip/sockets.h>
#include <errno.h>
#include "font_cz17.h"  // anti-aliased VLW font with Czech glyphs (tools/make_vlw_font.py)

// === TRANSPORT: USB serial, or WiFi TCP when a gateway connects over the network ===
// Credentials live in include/wifi_config.h (gitignored); copy wifi_config.example.h.
#if __has_include("wifi_config.h")
#include "wifi_config.h"
#endif
#ifndef WIFI_SSID
#define WIFI_SSID ""
#endif
#ifndef WIFI_PASSWORD
#define WIFI_PASSWORD ""
#endif
#ifndef WIFI_HOSTNAME
#define WIFI_HOSTNAME "m5voice"
#endif
#ifndef WIFI_PORT
#define WIFI_PORT 5555
#endif

WiFiServer wifi_server(WIFI_PORT);
WiFiClient wifi_client;
bool wifi_enabled = false;
bool wifi_server_started = false;

bool linkIsWifi() { return wifi_client && wifi_client.connected(); }
Stream& link() { return linkIsWifi() ? (Stream&)wifi_client : (Stream&)Serial; }
size_t linkReadBulk(uint8_t* dst, size_t n) {
    return linkIsWifi() ? wifi_client.read(dst, n) : Serial.read(dst, n);
}
// WiFiClient::flush() discards RX data on ESP32; only drain TX on the UART.
void linkFlushTx() { if (!linkIsWifi()) Serial.flush(); }

// Keep a frame on one transport, retry partial TCP writes, and bound stalls.
bool sendAudioFrame(const uint8_t* data, size_t size, bool ev3, bool use_wifi) {
    char header[40];
    int header_size = snprintf(header, sizeof(header), ev3 ? "AUDIO:EV3:%u\n" : "AUDIO:%u\n", (unsigned)size);
    if (!use_wifi) {
        Serial.write((const uint8_t*)header, header_size);
        size_t written = Serial.write(data, size);
        Serial.flush();
        return written == size;
    }
    if (!linkIsWifi()) return false;
    const int fd = wifi_client.fd();
    uint8_t chunk[1024];
    size_t offset = 0;
    const size_t total = header_size + size;
    uint32_t last_progress = millis();
    while (offset < total) {
        size_t length;
        if (offset < (size_t)header_size) {
            length = header_size - offset;
            memcpy(chunk, header + offset, length);
        } else {
            size_t audio_offset = offset - header_size;
            length = min(sizeof(chunk), size - audio_offset);
            memcpy(chunk, data + audio_offset, length);
        }
        int sent = send(fd, chunk, length, MSG_DONTWAIT);
        if (sent > 0) {
            offset += sent;
            last_progress = millis();
        } else if ((sent < 0 && errno != EAGAIN && errno != EWOULDBLOCK) ||
                   !wifi_client.connected() || millis() - last_progress > 8000) {
            wifi_client.stop();
            return false;
        }
        delay(1);
    }
    return true;
}

void wifiBegin() {
    if (strlen(WIFI_SSID) == 0) return;
    wifi_enabled = true;
    WiFi.mode(WIFI_STA);
    WiFi.setHostname(WIFI_HOSTNAME);
    // ESP-IDF 4.4 requires Wi-Fi modem sleep for Wi-Fi/Bluetooth coexistence.
    WiFi.setSleep(true);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

// Called from loop() only while idle, so the transport never switches mid-exchange.
void wifiService() {
    if (!wifi_enabled || WiFi.status() != WL_CONNECTED) return;
    if (!wifi_server_started) {
        MDNS.begin(WIFI_HOSTNAME);
        MDNS.addService("m5voice", "tcp", WIFI_PORT);
        wifi_server.begin();
        wifi_server.setNoDelay(true);
        wifi_server_started = true;
    }
    WiFiClient incoming = wifi_server.available();
    if (incoming) {
        if (wifi_client) wifi_client.stop();  // newest gateway wins
        wifi_client = incoming;
        wifi_client.setNoDelay(true);
    }
}

// === GATEWAY LIVENESS / ON-SCREEN NOTICES ===
// The gateway sends "PING" every few seconds while idle; any received line counts.
uint32_t last_gateway_rx = 0;
const uint32_t GATEWAY_OFFLINE_MS = 10000;
const uint32_t THINKING_TIMEOUT_MS = 45000;
uint32_t thinking_since = 0;
const char* notice_text = nullptr;
uint32_t notice_until = 0;

bool gatewayOnline() { return last_gateway_rx != 0 && millis() - last_gateway_rx < GATEWAY_OFFLINE_MS; }
void showNotice(const char* text, uint32_t ms = 4000) { notice_text = text; notice_until = millis() + ms; }
bool noticeActive() { return notice_text && (int32_t)(notice_until - millis()) > 0; }
const char* noticeForCode(const String& code) {
    if (code == "NO_SPEECH") return "NEROZUMĚL JSEM";
    if (code == "STT_FAILED") return "CHYBA PŘEPISU";
    if (code == "FAILED") return "CHYBA SERVERU";
    return "CHYBA";
}

String wifiStatusText() {
    if (!wifi_enabled) return "WiFi: nenastaveno";
    if (WiFi.status() != WL_CONNECTED) return "WiFi: připojuji...";
    String text = "WiFi: " + WiFi.localIP().toString() + ":" + String(WIFI_PORT);
    if (linkIsWifi()) text += " (spojeno)";
    return text;
}

enum State { IDLE, LISTENING, THINKING, SPEAKING, MENU };
State current_state = IDLE;

// === GLOBAL SETTINGS ===
uint8_t global_volume = 255;
bool dnd_mode = false;
int menu_index = 0;
const int MENU_ITEMS = 4;
bool bluetooth_menu = false;
BluetoothSerial bt_serial;
portMUX_TYPE bt_lock = portMUX_INITIALIZER_UNLOCKED;
struct BluetoothDevice { char name[40]; uint8_t address[6]; };
BluetoothDevice bt_devices[8];
int bt_count = 0, bt_selected = 0;
volatile bool bt_busy = false;
bool bt_started = false;
bool recording_ev3 = false;
bool recording_wifi = false;
char bt_status[48] = "Bluetooth vypnut";

void btSetStatus(const char* status) {
    portENTER_CRITICAL(&bt_lock);
    strlcpy(bt_status, status, sizeof(bt_status));
    portEXIT_CRITICAL(&bt_lock);
}

void btFound(BTAdvertisedDevice* device) {
    BTAddress address = device->getAddress();
    std::string name = device->getName();
    portENTER_CRITICAL(&bt_lock);
    for (int i = 0; i < bt_count; ++i) {
        if (memcmp(bt_devices[i].address, address.getNative(), 6) == 0) {
            if (!name.empty()) strlcpy(bt_devices[i].name, name.c_str(), sizeof(bt_devices[i].name));
            portEXIT_CRITICAL(&bt_lock);
            return;
        }
    }
    if (bt_count < 8) {
        BluetoothDevice& entry = bt_devices[bt_count++];
        memcpy(entry.address, address.getNative(), 6);
        strlcpy(entry.name, name.empty() ? "Bez názvu" : name.c_str(), sizeof(entry.name));
    }
    portEXIT_CRITICAL(&bt_lock);
}

void btScanTask(void*) {
    btSetStatus("Spouštím Bluetooth...");
    if (!bt_started) {
        bt_started = bt_serial.begin("M5Voice", true);
        if (bt_started) bt_serial.setPin("1234");
    }
    if (!bt_started) {
        btSetStatus("Chyba Bluetooth");
    } else {
        if (bt_serial.connected()) bt_serial.disconnect();
        portENTER_CRITICAL(&bt_lock);
        bt_count = 0;
        portEXIT_CRITICAL(&bt_lock);
        btSetStatus("Hledám (cca 10 s)...");
        if (bt_serial.discoverAsync(btFound, 10240)) {
            vTaskDelay(pdMS_TO_TICKS(10500));
            bt_serial.discoverAsyncStop();
            btSetStatus("Vyber zařízení tlačítkem A");
        } else {
            btSetStatus("Hledání selhalo");
        }
    }
    bt_busy = false;
    vTaskDelete(nullptr);
}

void btConnectTask(void* parameter) {
    BluetoothDevice* device = static_cast<BluetoothDevice*>(parameter);
    btSetStatus("Připojuji... PIN 1234");
    bool connected = bt_serial.connect(device->address);
    btSetStatus(connected ? "SPP spojeno" : "Spojení selhalo");
    delete device;
    bt_busy = false;
    vTaskDelete(nullptr);
}

void btStartTask(TaskFunction_t task, void* parameter = nullptr) {
    bt_busy = true;
    if (xTaskCreate(task, "bt_menu", 6144, parameter, 1, nullptr) != pdPASS) {
        bt_busy = false;
        if (parameter) delete static_cast<BluetoothDevice*>(parameter);
        btSetStatus("Chyba spuštění úlohy");
    }
}

// A/C are front motors, B/D rear motors mounted in the opposite direction.
// Each motor brakes after 1 s on the brick.
bool ev3Drive(const String& command) {
    if (!bt_started || !bt_serial.connected()) return false;
    if (command == "STOP") {
        const uint8_t packet[] = { 0x09, 0x00, 0x00, 0x00, 0x80, 0x00, 0x00, 0xA3, 0x00, 0x0F, 0x01 };
        return bt_serial.write(packet, sizeof(packet)) == sizeof(packet);
    }
    int8_t left = 100, right = 100;
    if (command == "BACK") left = right = -100;
    else if (command == "LEFT") left = -100;
    else if (command == "RIGHT") right = -100;
    else if (command != "FORWARD") return false;
    const uint8_t packet[] = {
        0x31, 0x00, 0x00, 0x00, 0x80, 0x00, 0x00,
        0xAD, 0x00, 0x01, 0x81, (uint8_t)right, 0x00, 0x82, 0xE8, 0x03, 0x00, 0x01,
        0xAD, 0x00, 0x02, 0x81, (uint8_t)-right, 0x00, 0x82, 0xE8, 0x03, 0x00, 0x01,
        0xAD, 0x00, 0x04, 0x81, (uint8_t)left, 0x00, 0x82, 0xE8, 0x03, 0x00, 0x01,
        0xAD, 0x00, 0x08, 0x81, (uint8_t)-left, 0x00, 0x82, 0xE8, 0x03, 0x00, 0x01
    };
    return bt_serial.write(packet, sizeof(packet)) == sizeof(packet);
}
// =======================

#define LED_PIN 15
#define NUM_LEDS 10
CRGB leds[NUM_LEDS];

void updateLEDs() {
    static uint8_t wave_offset = 0;
    static uint32_t last_update = 0;
    
    if (millis() - last_update < 20) return; 
    last_update = millis();
    
    wave_offset += 1;

    switch (current_state) {
        case IDLE:
            fill_solid(leds, NUM_LEDS, CRGB(40, 8, 6));
            break;
        case LISTENING:
            for (int i = 0; i < NUM_LEDS; i++) {
                uint8_t wave = sin8((i * 30) + (wave_offset * 2)); 
                uint8_t r = map(wave, 0, 255, 30, 255); 
                leds[i] = CRGB(r, 0, 0);
            }
            break;
        case THINKING:
            {
                uint8_t pulse = sin8(wave_offset * 2); 
                uint8_t r = map(pulse, 0, 255, 20, 140);
                fill_solid(leds, NUM_LEDS, CRGB(r, r / 6, r / 8));
            }
            break;
        case SPEAKING:
            fill_solid(leds, NUM_LEDS, CRGB(120, 24, 16));
            break;
    }
    FastLED.show();
}

const uint32_t SAMPLE_RATE = 16000;
const uint32_t RECORD_TIME = 30;
const uint32_t MAX_SAMPLES = SAMPLE_RATE * RECORD_TIME;
const uint32_t BUFFER_SIZE = MAX_SAMPLES * sizeof(int16_t);

int16_t* audio_buffer = nullptr;
uint8_t* receive_buffer = nullptr;
uint32_t receive_count = 0;
uint32_t receive_expected = 0;
const char* receive_error = nullptr;
volatile uint32_t sample_index = 0;
volatile bool is_recording = false;

uint32_t last_voice_time = 0;
bool voice_detected = false;
const int VAD_MIN_LEVEL = 500;       // mean |sample| per 100 ms counted as voice (at least)
int32_t noise_level = 0x7fffffff;    // quietest 100 ms window of the current recording
const uint32_t SILENCE_TIMEOUT = 1500;

hw_timer_t * timer = NULL;
portMUX_TYPE timerMux = portMUX_INITIALIZER_UNLOCKED;

void IRAM_ATTR onTimer() {
    portENTER_CRITICAL_ISR(&timerMux);
    if (is_recording && sample_index < MAX_SAMPLES) {
        // Track the ADC midpoint (≈1890 on this board, not 2048) with a slow IIR
        // (~5 Hz high-pass) and apply x8 gain; x16 clipped ~2 % of samples.
        static int32_t dc_q8 = 2048 << 8;
        int32_t val_q8 = (int32_t)adc1_get_raw(ADC1_CHANNEL_6) << 8;
        dc_q8 += (val_q8 - dc_q8) >> 9;
        int32_t s = (val_q8 - dc_q8) >> 5;
        audio_buffer[sample_index++] = (int16_t)(s > 32767 ? 32767 : (s < -32768 ? -32768 : s));
        if (sample_index >= MAX_SAMPLES) {
            is_recording = false;
        }
    }
    portEXIT_CRITICAL_ISR(&timerMux);
}

M5Canvas canvas(&M5.Display);

// Matte red palette (RGB565 via color565).
#define C_BG       M5.Display.color565(22, 13, 13)
#define C_PANEL    M5.Display.color565(38, 19, 18)
#define C_RED      M5.Display.color565(190, 60, 52)
#define C_RED_HI   M5.Display.color565(222, 78, 66)
#define C_RED_DIM  M5.Display.color565(112, 40, 36)
#define C_TEXT     M5.Display.color565(176, 128, 122)

static const int PANEL_X = 28, PANEL_Y = 44, PANEL_W = 264, PANEL_H = 158, PANEL_R = 30;
static const int EYE_W = 36, EYE_H = 46, EYE_SPACING = 62;

static void drawEye(int cx, int cy, int w, int h, uint16_t color) {
    canvas.fillSmoothRoundRect(cx - w / 2, cy - h / 2, w, h, min(w, h) / 2, color);
}

// Top-right WiFi glyph: bright = gateway linked over WiFi, dim = WiFi up but no
// gateway, dim + blinking slash = WiFi down / connecting; steady slash = not configured.
static void drawWifiIndicator() {
    const int x = 296, y = 30;
    bool up = wifi_enabled && WiFi.status() == WL_CONNECTED;
    uint16_t color = linkIsWifi() ? C_RED_HI : C_RED_DIM;
    canvas.fillSmoothCircle(x, y, 2, color);
    canvas.fillArc(x, y, 6, 8, 225, 315, color);
    canvas.fillArc(x, y, 11, 13, 225, 315, color);
    if (!up && (!wifi_enabled || (millis() / 500) % 2)) {
        canvas.drawWideLine(x - 10, y - 14, x + 10, y + 2, 2, C_RED_HI);
    }
}

// Bluetooth Classic SPP: bright when connected, dim and crossed out otherwise.
static void drawBluetoothIndicator() {
    const int x = 302, y = 64;
    const bool connected = bt_started && bt_serial.connected();
    const uint16_t color = connected ? C_RED_HI : C_RED_DIM;
    canvas.drawWideLine(x, y - 10, x, y + 10, 2, color);
    canvas.drawWideLine(x, y - 10, x + 6, y - 5, 2, color);
    canvas.drawWideLine(x + 6, y - 5, x - 6, y + 5, 2, color);
    canvas.drawWideLine(x - 6, y - 5, x + 6, y + 5, 2, color);
    canvas.drawWideLine(x + 6, y + 5, x, y + 10, 2, color);
    if (!connected) canvas.drawWideLine(x - 9, y - 11, x + 9, y + 11, 2, C_RED_HI);
}

// Top-left power state (primary info): charging = bright lightning bolt,
// on battery = dim battery outline with level fill (blinks when <= 25 %).
static void drawBatteryIndicator() {
    static uint32_t last_read = 0;
    static int32_t level = -1;
    static bool charging = false;
    if (last_read == 0 || millis() - last_read > 2000) {  // IP5306 over I2C: read rarely
        last_read = millis();
        level = M5.Power.getBatteryLevel();
        charging = M5.Power.isCharging() == m5::Power_Class::is_charging;
    }
    const int x = 14, y = 22;
    if (charging) {
        // Lightning bolt, ~14x20 px.
        canvas.fillTriangle(x + 10, y - 4, x + 1, y + 9, x + 8, y + 9, C_RED_HI);
        canvas.fillTriangle(x + 6, y + 20, x + 15, y + 5, x + 8, y + 5, C_RED_HI);
        return;
    }
    if (level < 0) return;  // no battery info
    const int w = 26, h = 14;
    canvas.drawRoundRect(x, y, w, h, 3, C_RED_DIM);
    canvas.fillRect(x + w, y + 4, 3, h - 8, C_RED_DIM);  // terminal nub
    bool low = level <= 25;
    if (!low || (millis() / 500) % 2) {
        int fill = (w - 4) * constrain(level, 0, 100) / 100;
        if (fill > 0) canvas.fillRect(x + 2, y + 2, fill, h - 4, low ? C_RED_HI : C_RED_DIM);
    }
}

void drawFace(State state, bool blink = false, int y_offset = 0) {
    canvas.fillScreen(C_BG);

    if (state == MENU) {
        if (bluetooth_menu) {
            char status[48];
            BluetoothDevice selected = {};
            int count;
            portENTER_CRITICAL(&bt_lock);
            strlcpy(status, bt_status, sizeof(status));
            count = bt_count;
            if (count && bt_selected < count) selected = bt_devices[bt_selected];
            portEXIT_CRITICAL(&bt_lock);
            canvas.setTextDatum(top_center);
            canvas.setTextColor(C_RED);
            canvas.drawString("BLUETOOTH CLASSIC", 160, 15);
            canvas.setTextColor(C_TEXT);
            canvas.drawString(status, 160, 48);
            if (count) {
                canvas.drawString(String(bt_selected + 1) + "/" + String(count) + " " + String(selected.name), 160, 85);
                char address[18];
                snprintf(address, sizeof(address), "%02X:%02X:%02X:%02X:%02X:%02X", selected.address[0], selected.address[1], selected.address[2], selected.address[3], selected.address[4], selected.address[5]);
                canvas.drawString(address, 160, 115);
            } else {
                canvas.drawString("Zapni viditelnost EV3", 160, 90);
            }
            canvas.setTextColor(C_RED_DIM);
            canvas.drawString("PIN: 1234", 160, 150);
            canvas.setTextDatum(bottom_center);
            canvas.drawString("A: další  B: připojit  C: zpět", 160, 230);
            canvas.pushSprite(0, 0);
            return;
        }
        canvas.setTextDatum(top_center);
        canvas.setTextColor(C_RED);
        canvas.drawString("TAJNÉ MENU", 160, 20);

        canvas.setTextColor(C_RED_DIM);
        canvas.drawString(wifiStatusText(), 160, 50);

        for (int i = 0; i < MENU_ITEMS; i++) {
            int y = 78 + (i * 34);
            if (i == menu_index) {
                canvas.fillSmoothRoundRect(40, y - 6, 240, 34, 17, C_PANEL);
                canvas.setTextColor(C_RED_HI);
            } else {
                canvas.setTextColor(C_TEXT);
            }

            String label = "";
            if (i == 0) label = "Hlasitost: " + String(map(global_volume, 0, 255, 0, 100)) + " %";
            if (i == 1) label = "Nerušit: " + String(dnd_mode ? "ZAP" : "VYP");
            if (i == 2) label = "Bluetooth EV3";
            if (i == 3) label = "Zavřít menu";

            canvas.drawString(label, 160, y);
        }

        canvas.setTextDatum(bottom_center);
        canvas.setTextColor(C_RED_DIM);
        canvas.drawString("[A] Další  [B] Změnit  [C] Zavřít", 160, 230);

        canvas.pushSprite(0, 0);
        return;
    }

    // Static visor panel; facial features float inside it.
    canvas.fillSmoothRoundRect(PANEL_X, PANEL_Y, PANEL_W, PANEL_H, PANEL_R, C_PANEL);

    const int cx = 160;
    const int cy = 108 + y_offset;          // eye line
    const int lx = cx - EYE_SPACING, rx = cx + EYE_SPACING;
    const int my = cy + 52;                 // mouth line
    const char* statusText = "";

    switch (state) {
        case IDLE: {
            statusText = gatewayOnline() ? "" : "ČEKÁM NA SERVER";
            if (!blink) {
                drawEye(lx, cy, EYE_W, EYE_H, C_RED);
                drawEye(rx, cy, EYE_W, EYE_H, C_RED);
            } else {
                drawEye(lx, cy + 8, EYE_W, 8, C_RED);
                drawEye(rx, cy + 8, EYE_W, 8, C_RED);
            }
            canvas.fillArc(cx, my - 30, 30, 37, 30, 150, C_RED);   // soft smile
            canvas.fillTriangle(65, 226, 58, 216, 72, 216, C_RED_DIM);
            break;
        }

        case LISTENING: {
            statusText = "POSLOUCHÁM";
            static float pulse = 0;
            pulse += 0.2;
            int r = 22 + sin(pulse) * 3;
            canvas.fillSmoothCircle(lx, cy, r, C_RED_HI);
            canvas.fillSmoothCircle(rx, cy, r, C_RED_HI);
            canvas.fillArc(cx, my, 8, 14, 0, 360, C_RED_HI);      // little "o"
            break;
        }

        case THINKING: {
            statusText = "PŘEMÝŠLÍM";
            uint32_t cycle = (millis() / 2000) % 3;
            int lookX = cycle == 0 ? 10 : (cycle == 1 ? -10 : 0);
            drawEye(lx + lookX, cy, EYE_W, EYE_H, C_RED);
            drawEye(rx + lookX, cy, EYE_W, EYE_H, C_RED);
            // Half-closed lids: cover the upper part of each eye with panel colour.
            canvas.fillRect(lx + lookX - EYE_W / 2 - 1, cy - EYE_H / 2 - 1, EYE_W + 2, EYE_H / 2 - 2, C_PANEL);
            canvas.fillRect(rx + lookX - EYE_W / 2 - 1, cy - EYE_H / 2 - 1, EYE_W + 2, EYE_H / 2 - 2, C_PANEL);
            // Three "typing" dots.
            int active = (millis() / 300) % 3;
            for (int i = 0; i < 3; i++) {
                canvas.fillSmoothCircle(cx - 20 + i * 20, my, 5, i == active ? C_RED_HI : C_RED_DIM);
            }
            break;
        }

        case SPEAKING: {
            statusText = "MLUVÍM";
            drawEye(lx, cy, EYE_W, EYE_H, C_RED);
            drawEye(rx, cy, EYE_W, EYE_H, C_RED);
            static int mouthH = 6;
            int target = M5.Speaker.isPlaying(0) ? 6 + (rand() % 24) : 6;
            mouthH = (mouthH + target) / 2;                      // smoother flap
            canvas.fillSmoothRoundRect(cx - 32, my - mouthH / 2, 64, mouthH, mouthH / 2, C_RED);
            break;
        }

        default:
            break;
    }

    drawWifiIndicator();
    drawBatteryIndicator();
    drawBluetoothIndicator();

    // Status label above the panel; a transient notice (error) overrides it.
    canvas.setTextDatum(top_center);
    if (noticeActive()) {
        canvas.setTextColor(C_RED_HI);
        canvas.drawString(notice_text, 160, 16);
    } else {
        canvas.setTextColor(C_RED_DIM);
        canvas.drawString(statusText, 160, 16);
    }

    if (state != IDLE) {
        canvas.setTextDatum(bottom_center);
        canvas.setTextColor(C_RED_DIM);
        if (state == LISTENING) canvas.drawString("HOTOVO", 160, 235);
        canvas.drawString("ZRUŠIT", 255, 235);
    }

    canvas.pushSprite(0, 0);
}

void updateDynamicUI() {
    static uint32_t last_anim = 0;
    static float anim_angle = 0;
    static bool is_blinking = false;
    static uint32_t last_blink = 0;

    if (millis() - last_anim > 40) { 
        last_anim = millis();
        
        if (current_state != MENU) {
            anim_angle += 0.08;
            int y_offset = sin(anim_angle) * 6;

            if (millis() - last_blink > (is_blinking ? 120 : 3500)) {
                is_blinking = !is_blinking;
                last_blink = millis();
            }

            drawFace(current_state, is_blinking, y_offset);
        } else {
            drawFace(MENU);
        }
    }
}

void drawUI(State state) {
    // Legacy function now handled by updateDynamicUI for animations
}

void drawError(const char* msg) {
    M5.Display.fillScreen(C_BG);
    M5.Display.setTextColor(C_RED_HI);
    M5.Display.loadFont(font_cz17);
    M5.Display.setTextDatum(middle_center);
    M5.Display.drawString("CHYBA", 160, 80);
    M5.Display.setTextColor(C_TEXT);
    M5.Display.drawString(msg, 160, 120);
}

// M5Unified drives the Fire's DAC speaker with a dynamic zero level that starts from 0 V
// and ramps by itself. Manually biasing GPIO25 to mid-scale first made I2S start jump
// 128 -> 0 (the loud pop), and the reverse on power-off, so no manual dacWrite ramps.
bool speakerPowerOn() {
    if (!M5.Speaker.isRunning() && !M5.Speaker.begin()) return false;
    M5.Speaker.setVolume(0);
    for(int v = 0; v <= global_volume; v += 15) {
        M5.Speaker.setVolume(v);
        delay(2);
    }
    M5.Speaker.setVolume(global_volume);
    return true;
}

void speakerPowerOff() {
    for(int v = global_volume; v >= 0; v -= 15) {
        M5.Speaker.setVolume(v);
        delay(2);
    }
    M5.Speaker.end();
}

void setup() {
    auto cfg = M5.config();
    M5.begin(cfg);
    
    Serial.setRxBufferSize(16384);
    Serial.begin(921600); 
    Serial.setTimeout(1000); 

    FastLED.addLeds<SK6812, LED_PIN, GRB>(leds, NUM_LEDS);
    FastLED.setBrightness(40);
    fill_solid(leds, NUM_LEDS, CRGB::Black);
    FastLED.show();

    M5.Speaker.begin();
    M5.Speaker.end();
    dacWrite(25, 0);
    M5.Speaker.setChannelVolume(0, 255);

    if (!psramFound()) {
        drawError("Chybí PSRAM!");
        while(1) delay(100);
    }
    audio_buffer = (int16_t*)heap_caps_malloc(BUFFER_SIZE, MALLOC_CAP_SPIRAM);
    // Receive into separate storage so playback cannot delay serial consumption.
    receive_buffer = (uint8_t*)heap_caps_malloc(BUFFER_SIZE, MALLOC_CAP_SPIRAM);
    if (audio_buffer == nullptr || receive_buffer == nullptr) {
        drawError("Chyba paměti!");
        while(1) delay(100);
    }
    
    adc1_config_width(ADC_WIDTH_BIT_12);
    adc1_config_channel_atten(ADC1_CHANNEL_6, ADC_ATTEN_DB_12);
    
    // 80 MHz / 5 gives a 16 MHz timer: exactly 1000 ticks per sample.
    timer = timerBegin(0, 5, true);
    timerAttachInterrupt(timer, &onTimer, true);
    timerAlarmWrite(timer, 16000000 / SAMPLE_RATE, true);
    timerAlarmEnable(timer);

    canvas.createSprite(320, 240);
    canvas.setColorDepth(16);
    canvas.loadFont(font_cz17);  // single UI font; stays loaded on the canvas

    wifiBegin();

    drawUI(IDLE);
}

void handleCancellation() {
    is_recording = false;
    timerAlarmDisable(timer);
    timerAlarmEnable(timer);
    
    M5.Speaker.stop();
    if (!dnd_mode) {
        // Soft, short descending "blip" at ~1/6 volume instead of a loud warning beep.
        speakerPowerOn();
        M5.Speaker.setVolume(global_volume / 6);
        M5.Speaker.tone(660, 40);
        delay(45);
        M5.Speaker.tone(440, 60);
        delay(70);
        speakerPowerOff();
        M5.Speaker.setVolume(global_volume);
    }
    
    link().println("CMD:CANCEL");
    
    current_state = IDLE;
    sample_index = 0;
    link().setTimeout(1000);
    drawUI(IDLE);
}

void finishConversation();

void handleProtocolError(const char* reason) {
    finishConversation();
    link().printf("CMD:ERROR:%s\n", reason);
}

void handleReceiveError() {
    finishConversation();
    link().printf("CMD:ERROR:%s received=%u expected=%u\n", receive_error, receive_count, receive_expected);
}

// Headers count bytes, while the speaker and sample_index count int16_t samples.
bool parseAudioSize(const String& text, uint32_t& size) {
    if (text.length() == 0) return false;
    size = 0;
    for (size_t i = 0; i < text.length(); ++i) {
        char digit = text[i];
        if (digit < '0' || digit > '9') return false;
        uint32_t value = digit - '0';
        if (size > (UINT32_MAX - value) / 10) return false;
        size = size * 10 + value;
    }
    return size <= BUFFER_SIZE && size % sizeof(int16_t) == 0;
}

bool receiveAudio(uint8_t* destination, uint32_t size, bool& cancelled) {
    uint32_t received = 0;
    receive_count = 0;
    receive_expected = size;
    receive_error = nullptr;
    uint32_t started = millis();
    uint32_t last_data = started;
    cancelled = false;
    while (received < size) {
        M5.update();
        // LCD/SK6812 updates can block draining UART. Keep the existing face
        // during the binary transfer; normal animations resume afterwards.
        if (M5.BtnC.wasPressed()) cancelled = true;
        // Finish consuming the binary frame after cancellation to preserve framing.
        while (link().available() > 0 && received < size) {
            uint8_t discarded[128];
            uint32_t remaining = size - received;
            size_t count = link().available();
            if (count > remaining) count = remaining;
            uint8_t* target = destination != nullptr && !cancelled ? destination + received : discarded;
            if (target == discarded && count > sizeof(discarded)) count = sizeof(discarded);
            size_t read = linkReadBulk(target, count);
            if (read == 0) break;
            received += read;
            receive_count = received;
            last_data = millis();
        }
        // 960 kB takes about 10.4 s at 921600 baud; allow scheduling headroom.
        if (millis() - last_data >= 1000 || millis() - started >= 16000) {
            receive_error = millis() - last_data >= 1000 ? "RX_IDLE_TIMEOUT" : "RX_FRAME_TIMEOUT";
            return false;
        }
        delay(1);
    }
    return true;
}

bool waitForSpeaker(size_t occupied_limit = 1) {
    uint32_t started = millis();
    while (M5.Speaker.isPlaying(0) >= occupied_limit) {
        M5.update();
        updateLEDs();
        updateDynamicUI();
        if (M5.BtnC.wasPressed()) {
            handleCancellation();
            return false;
        }
        if (millis() - started > 32000) {
            handleProtocolError("PLAYBACK_TIMEOUT");
            return false;
        }
        delay(5);
    }
    return true;
}

void finishConversation() {
    is_recording = false;
    M5.Speaker.stop();
    if (current_state == SPEAKING && !dnd_mode) speakerPowerOff();
    sample_index = 0;
    link().setTimeout(1000);
    timerAlarmEnable(timer);
    current_state = IDLE;
}

void rejectAudioFrame() {
    handleProtocolError("INVALID_FRAME");
    // An invalid header gives no usable length. Discard its payload until quiet.
    uint32_t started = millis();
    uint32_t last_data = started;
    while (millis() - last_data < 1000 && millis() - started < 16000) {
        while (link().available() > 0) {
            link().read();
            last_data = millis();
        }
        M5.update();
        updateLEDs();
        updateDynamicUI();
        delay(1);
    }
}

void loop() {
    M5.update();
    updateLEDs();
    updateDynamicUI();
    if (current_state == IDLE || current_state == MENU) wifiService();

    // Menu activation logic (Hold C for 5s)
    static uint32_t btnC_press_start = 0;
    if (M5.BtnC.isPressed()) {
        if (btnC_press_start == 0) btnC_press_start = millis();
        if (current_state == IDLE && (millis() - btnC_press_start > 5000)) {
            current_state = MENU;
            btnC_press_start = 0;
            // Short feedback tone
            M5.Speaker.tone(1000, 100);
        }
    } else {
        // If it was a short press and we were not in IDLE/MENU, cancel
        if (btnC_press_start != 0 && (millis() - btnC_press_start < 5000)) {
            if (current_state != IDLE && current_state != MENU) {
                handleCancellation();
            }
        }
        btnC_press_start = 0;
    }

    if (current_state == MENU) {
        if (bluetooth_menu) {
            if (M5.BtnA.wasPressed() && !bt_busy) {
                portENTER_CRITICAL(&bt_lock);
                if (bt_count) bt_selected = (bt_selected + 1) % bt_count;
                portEXIT_CRITICAL(&bt_lock);
            }
            if (M5.BtnB.wasPressed() && !bt_busy) {
                BluetoothDevice selected = {};
                bool found = false;
                portENTER_CRITICAL(&bt_lock);
                if (bt_count && bt_selected < bt_count) { selected = bt_devices[bt_selected]; found = true; }
                portEXIT_CRITICAL(&bt_lock);
                if (found) btStartTask(btConnectTask, new BluetoothDevice(selected));
                else { bt_selected = 0; btStartTask(btScanTask); }
            }
            if (M5.BtnC.wasPressed() && !bt_busy) bluetooth_menu = false;
            return;
        }
        if (M5.BtnA.wasPressed()) {
            menu_index = (menu_index + 1) % MENU_ITEMS;
        }
        if (M5.BtnB.wasPressed()) {
            if (menu_index == 0) { // Volume
                global_volume = (global_volume >= 255) ? 0 : global_volume + 51;
                M5.Speaker.setVolume(global_volume);
                // Audible feedback if not in DND
                if (!dnd_mode && global_volume > 0) {
                    speakerPowerOn();
                    M5.Speaker.tone(800, 100);
                    delay(100);
                    speakerPowerOff();
                }
            } else if (menu_index == 1) { // DND
                dnd_mode = !dnd_mode;
                // Short feedback when turning DND OFF
                if (!dnd_mode) {
                    speakerPowerOn();
                    M5.Speaker.tone(1200, 50);
                    delay(50);
                    speakerPowerOff();
                }
            } else if (menu_index == 2) {
                bluetooth_menu = true;
                bt_selected = 0;
                if (!bt_busy) btStartTask(btScanTask);
            } else if (menu_index == 3) { // Exit
                current_state = IDLE;
            }
        }
        if (M5.BtnC.wasPressed()) { // Quick exit
            current_state = IDLE;
        }
        return; 
    }

    if (link().available() > 0) {
        String line = link().readStringUntil('\n');
        line.trim();
        if (line.length() > 0) last_gateway_rx = millis();
        
        if (line == "PING") {
            // keep-alive from the gateway; nothing else to do
        } else if (line.startsWith("CMD:EV3:") && current_state == THINKING && recording_ev3) {
            if (!bt_started || !bt_serial.connected()) showNotice("EV3 ODPOJENO", 5000);
            else if (ev3Drive(line.substring(8))) showNotice("PŘÍKAZ ODESLÁN", 5000);
            else showNotice("CHYBA PŘÍKAZU EV3", 5000);
        } else if (line == "CMD:EV3_UNKNOWN" && current_state == THINKING && recording_ev3) {
            showNotice("NEZNÁMÝ PŘÍKAZ", 5000);
        } else if (line.startsWith("CMD:MSG:")) {
            showNotice(noticeForCode(line.substring(8)));
        } else if (line == "CMD:STREAM") {
            if (current_state != THINKING) return;

            timerAlarmDisable(timer);
            current_state = SPEAKING;
            
            uint32_t bytes_received = 0;
            uint32_t last_chunk = millis();
            bool speaker_started = false;

            while (true) {
                M5.update();
                updateLEDs();
                updateDynamicUI();
                // Check for quick cancel during streaming
                if (M5.BtnC.wasPressed()) {
                    handleCancellation();
                    return;
                }

                if (millis() - last_chunk >= 5000) {
                    handleProtocolError("STREAM_TIMEOUT");
                    return;
                }

                if (link().available() > 0) {
                    String chunk_line = link().readStringUntil('\n');
                    chunk_line.trim();
                    last_chunk = millis();

                    if (chunk_line.startsWith("CHUNK:")) {
                        uint32_t chunk_size = 0;
                        if (!parseAudioSize(chunk_line.substring(6), chunk_size)
                            || chunk_size > BUFFER_SIZE - bytes_received) {
                            rejectAudioFrame();
                            return;
                        }
                        if (chunk_size == 0) break;
                        bool cancelled = false;
                        if (!receiveAudio((uint8_t*)audio_buffer + bytes_received, chunk_size, cancelled)) {
                            if (cancelled) handleCancellation(); else handleReceiveError();
                            return;
                        }
                        if (cancelled) {
                            handleCancellation();
                            return;
                        }
                        last_chunk = millis();
                        {
                            if (!dnd_mode) {
                                if (!waitForSpeaker(2)) return;
                                if (!speaker_started) {
                                    if (!speakerPowerOn()) {
                                        handleProtocolError("SPEAKER_START_FAILED");
                                        return;
                                    }
                                    speaker_started = true;
                                }
                                if (!M5.Speaker.playRaw(audio_buffer + (bytes_received / 2), chunk_size / 2, SAMPLE_RATE, false, 1, 0, false)) {
                                    handleProtocolError("SPEAKER_REJECTED");
                                    return;
                                }
                            }
                            bytes_received += chunk_size;
                            link().println("ACK");
                            last_chunk = millis();
                        }
                    } else if (chunk_line == "CMD:CANCEL") {
                        M5.Speaker.stop(0);
                        break;
                    } else if (chunk_line == "" && bytes_received > 0) {
                        break;
                    }
                }
            }

            if (!dnd_mode) {
                if (!waitForSpeaker()) return;
            }
            finishConversation();
        } else if (line.startsWith("CMD:PLAY:")) {
            uint32_t bytes_to_receive = 0;
            if (!parseAudioSize(line.substring(9), bytes_to_receive) || bytes_to_receive == 0) {
                rejectAudioFrame();
                return;
            }
            if (current_state != THINKING && current_state != SPEAKING) {
                bool cancelled = false;
                receiveAudio(nullptr, bytes_to_receive, cancelled);
                return;
            }

            bool starting_playback = current_state == THINKING;
            if (starting_playback) {
                timerAlarmDisable(timer);
                current_state = SPEAKING;
                sample_index = 0;
            }

            bool cancelled = false;
            if (!receiveAudio(receive_buffer, bytes_to_receive, cancelled)) {
                if (cancelled) handleCancellation(); else handleReceiveError();
                return;
            }
            if (cancelled) {
                handleCancellation();
                return;
            }

            if (bytes_to_receive > BUFFER_SIZE - sample_index * sizeof(int16_t)) {
                // Speaker retains pointers into this buffer. Do not overwrite it
                // on wrap until every queued playback has released the old data.
                if (!waitForSpeaker()) return;
                sample_index = 0;
            }

            memcpy((uint8_t*)audio_buffer + sample_index * sizeof(int16_t), receive_buffer, bytes_to_receive);
            if (!dnd_mode) {
                if (!waitForSpeaker(2)) return;
                if (starting_playback && !speakerPowerOn()) {
                    handleProtocolError("SPEAKER_START_FAILED");
                    return;
                }
                if (!M5.Speaker.playRaw(audio_buffer + sample_index, bytes_to_receive / 2, SAMPLE_RATE, false, 1, 0, false)) {
                    handleProtocolError("SPEAKER_REJECTED");
                    return;
                }
            }
            sample_index += bytes_to_receive / sizeof(int16_t);
            link().println("ACK");
        } else if (line == "CMD:DONE") {
            if (current_state == THINKING || current_state == SPEAKING) {
                if (!dnd_mode && !waitForSpeaker()) return;
                finishConversation();
            }
        } else if (line == "CMD:CANCEL") {
            finishConversation();
        }
    }

    static uint32_t speaking_idle_time = 0;
    if (current_state == SPEAKING) {
        if (!M5.Speaker.isPlaying(0)) {
            if (speaking_idle_time == 0) {
                speaking_idle_time = millis();
            } else if (millis() - speaking_idle_time > 120000) {
                // Allow a slow LLM/TTS sentence; DONE normally ends the session.
                handleProtocolError("RESPONSE_TIMEOUT");
                speaking_idle_time = 0;
            }
        } else {
            speaking_idle_time = 0;
        }
    } else {
        speaking_idle_time = 0;
    }

    if (current_state == THINKING) {
        uint32_t since = max(thinking_since, last_gateway_rx);
        if (millis() - since > THINKING_TIMEOUT_MS) {
            handleProtocolError("RESPONSE_TIMEOUT");
            showNotice("ČASOVÝ LIMIT, ZKUS ZNOVU", 5000);
        }
    }

    if (M5.BtnA.wasPressed() && current_state == IDLE && !gatewayOnline()) {
        showNotice("SERVER NEDOSTUPNÝ");
    } else if (M5.BtnA.wasPressed() && current_state == IDLE) {
        recording_ev3 = bt_started && bt_serial.connected();
        recording_wifi = linkIsWifi();
        current_state = LISTENING;
        drawUI(LISTENING);
        
        link().println("CMD:RECORD"); 
        
        portENTER_CRITICAL(&timerMux);
        sample_index = 0;
        is_recording = true;
        portEXIT_CRITICAL(&timerMux);

        last_voice_time = millis();
        voice_detected = false;
        noise_level = 0x7fffffff;
    }

    if (current_state == LISTENING && M5.BtnB.wasPressed()) {
        // Freeze the sample count before sending, just as on automatic silence.
        portENTER_CRITICAL(&timerMux);
        is_recording = false;
        portEXIT_CRITICAL(&timerMux);
    }

    if (current_state == LISTENING && is_recording) {
        static uint32_t last_vad_check = 0;
        if (millis() - last_vad_check > 100) {
            last_vad_check = millis();
            
            uint32_t current_idx = sample_index;
            uint32_t window_size = 1600;
            uint32_t check_start = (current_idx > window_size) ? current_idx - window_size : 0;
            
            // Mean |sample| over the last 100 ms; threshold adapts to the quietest
            // window seen so far (noise ~150, speech 1000-9000 at x8 gain).
            int64_t sum_abs = 0;
            for (uint32_t i = check_start; i < current_idx; i++) {
                sum_abs += abs((int32_t)audio_buffer[i]);
            }
            int32_t level = current_idx > check_start ? (int32_t)(sum_abs / (current_idx - check_start)) : 0;
            if (current_idx >= 3200 && level < noise_level) noise_level = level;  // skip the first 200 ms (IIR settling)
            // Capped so speech from the very first moment can't push the threshold above itself.
            int32_t threshold = constrain(noise_level * 4, (int32_t)VAD_MIN_LEVEL, (int32_t)1200);

            if (current_idx >= 3200 && level > threshold) {
                last_voice_time = millis();
                voice_detected = true;
            }
            
            if (voice_detected) {
                if (millis() - last_voice_time > SILENCE_TIMEOUT) {
                    is_recording = false;
                }
            } else {
                if (millis() - last_voice_time > 5000) {
                    is_recording = false;
                }
            }
        }
    }

    if (current_state == LISTENING && !is_recording) {
        current_state = THINKING;
        thinking_since = millis();
        drawUI(THINKING);
        
        int bytes_to_send = sample_index * sizeof(int16_t);
        
        if (!sendAudioFrame((uint8_t*)audio_buffer, bytes_to_send, recording_ev3, recording_wifi)) {
            last_gateway_rx = 0;
            finishConversation();
            showNotice("CHYBA PŘENOSU ZVUKU", 5000);
        }
    }
}
