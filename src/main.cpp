#include <M5Unified.h>
#include <driver/adc.h>
#include <FastLED.h>
#include <stdint.h>

enum State { IDLE, LISTENING, THINKING, SPEAKING, MENU };
State current_state = IDLE;

// === GLOBAL SETTINGS ===
uint8_t global_volume = 255;
bool dnd_mode = false;
int menu_index = 0;
const int MENU_ITEMS = 3;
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
            fill_solid(leds, NUM_LEDS, CRGB(50, 50, 50));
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
                uint8_t g = map(pulse, 0, 255, 0, 150);
                uint8_t b = map(pulse, 0, 255, 0, 255);
                fill_solid(leds, NUM_LEDS, CRGB(0, g, b));
            }
            break;
        case SPEAKING:
            fill_solid(leds, NUM_LEDS, CRGB(0, 100, 0));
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
const int VAD_THRESHOLD = 5000;
const uint32_t SILENCE_TIMEOUT = 1500;

hw_timer_t * timer = NULL;
portMUX_TYPE timerMux = portMUX_INITIALIZER_UNLOCKED;

void IRAM_ATTR onTimer() {
    portENTER_CRITICAL_ISR(&timerMux);
    if (is_recording && sample_index < MAX_SAMPLES) {
        int val = adc1_get_raw(ADC1_CHANNEL_6);
        audio_buffer[sample_index++] = (val - 2048) * 16; 
        if (sample_index >= MAX_SAMPLES) {
            is_recording = false;
        }
    }
    portEXIT_CRITICAL_ISR(&timerMux);
}

M5Canvas canvas(&M5.Display);

void drawFace(State state, bool blink = false, int y_offset = 0) {
    canvas.fillScreen(M5.Display.color565(18, 18, 18));

    if (state == MENU) {
        canvas.setTextDatum(top_center);
        canvas.setTextColor(TFT_WHITE);
        canvas.setFont(&fonts::FreeSansBold12pt7b);
        canvas.drawString("SECRET MENU", 160, 20);
        
        canvas.setFont(&fonts::FreeSans9pt7b);
        canvas.setTextColor(M5.Display.color565(150, 150, 150));
        canvas.drawString("WiFi: Not Connected (WIP)", 160, 50);

        for (int i = 0; i < MENU_ITEMS; i++) {
            int y = 90 + (i * 40);
            if (i == menu_index) {
                canvas.fillRoundRect(40, y - 5, 240, 35, 6, M5.Display.color565(60, 60, 60));
                canvas.setTextColor(TFT_YELLOW);
            } else {
                canvas.setTextColor(TFT_WHITE);
            }
            
            String label = "";
            if (i == 0) label = "Volume: " + String(map(global_volume, 0, 255, 0, 100)) + "%";
            if (i == 1) label = "DND Mode: " + String(dnd_mode ? "ON" : "OFF");
            if (i == 2) label = "Exit Menu";
            
            canvas.drawString(label, 160, y);
        }

        canvas.setTextDatum(bottom_center);
        canvas.setFont(&fonts::FreeSansBold9pt7b);
        canvas.setTextColor(M5.Display.color565(100, 100, 100));
        canvas.drawString("[A] Next  [B] Adjust  [C] Exit", 160, 230);
        
        canvas.pushSprite(0, 0);
        return;
    }

    int centerX = 160;
    int centerY = 110 + y_offset; // Moved back to original center
    int eyeSpacing = 65;
    int eyeSize = 30;

    uint16_t eyeColor = TFT_WHITE;
    uint16_t mouthColor = TFT_WHITE;
    const char* statusText = "";

    switch (state) {
        case IDLE: {
            statusText = "Ask me anything";
            eyeColor = M5.Display.color565(50, 255, 50);
            if (!blink) {
                canvas.fillRect(centerX - eyeSpacing - eyeSize/2, centerY - eyeSize/2, eyeSize, eyeSize, eyeColor);
                canvas.fillRect(centerX + eyeSpacing - eyeSize/2, centerY - eyeSize/2, eyeSize, eyeSize, eyeColor);
            } else {
                canvas.fillRect(centerX - eyeSpacing - eyeSize/2, centerY, eyeSize, 6, eyeColor);
                canvas.fillRect(centerX + eyeSpacing - eyeSize/2, centerY, eyeSize, 6, eyeColor);
            }
            canvas.fillRect(centerX - 25, centerY + 45, 50, 8, mouthColor);
            canvas.fillRect(centerX - 33, centerY + 37, 8, 8, mouthColor);
            canvas.fillRect(centerX + 25, centerY + 37, 8, 8, mouthColor);

            // Simple gray arrow for Button A
            canvas.fillTriangle(65, 225, 58, 215, 72, 215, M5.Display.color565(100, 100, 100));
            break;
        }

        case LISTENING: {
            statusText = "Listening";
            eyeColor = M5.Display.color565(255, 50, 50);
            static float pulse = 0;
            pulse += 0.2;
            int s = eyeSize + sin(pulse) * 5;
            canvas.fillRect(centerX - eyeSpacing - s/2, centerY - s/2, s, s, eyeColor);
            canvas.fillRect(centerX + eyeSpacing - s/2, centerY - s/2, s, s, eyeColor);
            canvas.drawRect(centerX - 12, centerY + 40, 24, 24, mouthColor);
            canvas.drawRect(centerX - 11, centerY + 41, 22, 22, mouthColor);
            break;
        }

        case THINKING: {
            statusText = "Thinking";
            eyeColor = M5.Display.color565(50, 150, 255);
            uint16_t handColor = M5.Display.color565(200, 200, 200);
            int lookX = 0;
            uint32_t cycle = (millis() / 2000) % 3;
            if (cycle == 0) lookX = 10;
            else if (cycle == 1) lookX = -10;
            else lookX = 0;
            canvas.fillRect(centerX - eyeSpacing - eyeSize/2 + lookX, centerY - eyeSize/2, eyeSize, eyeSize, eyeColor);
            canvas.fillRect(centerX + eyeSpacing - eyeSize/2 + lookX, centerY - eyeSize/2, eyeSize, eyeSize, eyeColor);
            canvas.fillRect(centerX - eyeSpacing - 15 + lookX, centerY - 35, 12, 6, eyeColor);
            canvas.fillRect(centerX - eyeSpacing + 2 + lookX, centerY - 42, 12, 6, eyeColor);
            canvas.fillRect(centerX + eyeSpacing - 10 + lookX, centerY - 35, 25, 6, eyeColor);
            canvas.fillRect(centerX - 15, centerY + 35, 30, 8, mouthColor);
            int p = 8;
            int hX = centerX - 40;
            int hY = centerY + 55;
            canvas.fillRect(hX, hY - (2 * p), p, 2 * p, handColor);
            canvas.fillRect(hX, hY, 4 * p, 4 * p, handColor);
            canvas.fillRect(hX + (4 * p), hY, 3 * p, p, handColor);
            break;
        }

        case SPEAKING: {
            statusText = "Speaking";
            eyeColor = M5.Display.color565(50, 255, 100);
            canvas.fillRect(centerX - eyeSpacing - eyeSize/2, centerY - eyeSize/2, eyeSize, eyeSize, eyeColor);
            canvas.fillRect(centerX + eyeSpacing - eyeSize/2, centerY - eyeSize/2, eyeSize, eyeSize, eyeColor);
            static int mouthH = 5;
            if (M5.Speaker.isPlaying(0)) mouthH = 5 + (rand() % 25);
            else mouthH = 5;
            canvas.fillRect(centerX - 30, centerY + 45 - mouthH/2, 60, mouthH, mouthColor);
            break;
        }
    }

    // Render Status Text at the top (Subtle Gray, English)
    canvas.setTextDatum(top_center);
    canvas.setTextColor(M5.Display.color565(80, 80, 80)); // More subtle gray
    canvas.setFont(&fonts::FreeSansBold12pt7b);
    canvas.drawString(statusText, 160, 15);

    // Cancel Label (Minimalist, No arrow)
    if (state != IDLE) {
        canvas.setTextDatum(bottom_center);
        canvas.setFont(&fonts::FreeSansBold9pt7b);
        canvas.setTextColor(M5.Display.color565(80, 80, 80));
        canvas.drawString("CANCEL", 255, 235);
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
    M5.Display.fillScreen(TFT_BLACK);
    M5.Display.setTextColor(TFT_RED);
    M5.Display.setFont(&fonts::FreeSansBold12pt7b);
    M5.Display.setTextDatum(middle_center);
    M5.Display.drawString("ERROR", 160, 80);
    M5.Display.setTextColor(TFT_WHITE);
    M5.Display.drawString(msg, 160, 120);
}

bool speakerPowerOn() {
    for(int i = 0; i <= 128; i++) {
        dacWrite(25, i);
        delay(2);
    }
    if (!M5.Speaker.begin()) return false;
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
    for(int i = 128; i >= 0; i--) {
        dacWrite(25, i);
        delay(2);
    }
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
        drawError("NO PSRAM!");
        while(1) delay(100);
    }
    audio_buffer = (int16_t*)heap_caps_malloc(BUFFER_SIZE, MALLOC_CAP_SPIRAM);
    // Receive into separate storage so playback cannot delay serial consumption.
    receive_buffer = (uint8_t*)heap_caps_malloc(BUFFER_SIZE, MALLOC_CAP_SPIRAM);
    if (audio_buffer == nullptr || receive_buffer == nullptr) {
        drawError("MEM ERROR!");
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

    drawUI(IDLE);
}

void handleCancellation() {
    is_recording = false;
    timerAlarmDisable(timer);
    timerAlarmEnable(timer);
    
    M5.Speaker.stop();
    if (!dnd_mode) {
        speakerPowerOn();
        M5.Speaker.tone(600, 150);
        delay(150);
        speakerPowerOff();
    }
    
    Serial.println("CMD:CANCEL");
    
    current_state = IDLE;
    sample_index = 0;
    Serial.setTimeout(1000);
    drawUI(IDLE);
}

void finishConversation();

void handleProtocolError(const char* reason) {
    finishConversation();
    Serial.printf("CMD:ERROR:%s\n", reason);
}

void handleReceiveError() {
    finishConversation();
    Serial.printf("CMD:ERROR:%s received=%u expected=%u\n", receive_error, receive_count, receive_expected);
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
        while (Serial.available() > 0 && received < size) {
            uint8_t discarded[128];
            uint32_t remaining = size - received;
            size_t count = Serial.available();
            if (count > remaining) count = remaining;
            uint8_t* target = destination != nullptr && !cancelled ? destination + received : discarded;
            if (target == discarded && count > sizeof(discarded)) count = sizeof(discarded);
            size_t read = Serial.read(target, count);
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
    Serial.setTimeout(1000);
    timerAlarmEnable(timer);
    current_state = IDLE;
}

void rejectAudioFrame() {
    handleProtocolError("INVALID_FRAME");
    // An invalid header gives no usable length. Discard its payload until quiet.
    uint32_t started = millis();
    uint32_t last_data = started;
    while (millis() - last_data < 1000 && millis() - started < 16000) {
        while (Serial.available() > 0) {
            Serial.read();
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
            } else if (menu_index == 2) { // Exit
                current_state = IDLE;
            }
        }
        if (M5.BtnC.wasPressed()) { // Quick exit
            current_state = IDLE;
        }
        return; 
    }

    if (Serial.available() > 0) {
        String line = Serial.readStringUntil('\n');
        line.trim();
        
        if (line == "CMD:STREAM") {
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

                if (Serial.available() > 0) {
                    String chunk_line = Serial.readStringUntil('\n');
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
                            Serial.println("ACK");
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
            Serial.println("ACK");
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

    if (M5.BtnA.wasPressed() && current_state == IDLE) {
        current_state = LISTENING;
        drawUI(LISTENING);
        
        Serial.println("CMD:RECORD"); 
        
        portENTER_CRITICAL(&timerMux);
        sample_index = 0;
        is_recording = true;
        portEXIT_CRITICAL(&timerMux);

        last_voice_time = millis();
        voice_detected = false;
    }

    if (current_state == LISTENING && is_recording) {
        static uint32_t last_vad_check = 0;
        if (millis() - last_vad_check > 100) {
            last_vad_check = millis();
            
            uint32_t current_idx = sample_index;
            uint32_t window_size = 1600;
            uint32_t check_start = (current_idx > window_size) ? current_idx - window_size : 0;
            
            int32_t max_amplitude = 0;
            for (uint32_t i = check_start; i < current_idx; i++) {
                int32_t abs_val = abs((int32_t)audio_buffer[i]);
                if (abs_val > max_amplitude) max_amplitude = abs_val;
            }
            
            if (max_amplitude > VAD_THRESHOLD) {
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
        drawUI(THINKING);
        
        int bytes_to_send = sample_index * sizeof(int16_t);
        
        Serial.printf("AUDIO:%d\n", bytes_to_send);
        Serial.write((uint8_t*)audio_buffer, bytes_to_send);
        Serial.flush(); 
    }
}
