#include <M5Unified.h>
#include <driver/adc.h>
#include <FastLED.h>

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

void speakerPowerOn() {
    for(int i = 0; i <= 128; i++) {
        dacWrite(25, i);
        delay(2);
    }
    M5.Speaker.begin();
    M5.Speaker.setVolume(0);
    for(int v = 0; v <= global_volume; v += 15) {
        M5.Speaker.setVolume(v);
        delay(2);
    }
    M5.Speaker.setVolume(global_volume);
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
    if (audio_buffer == nullptr) {
        drawError("MEM ERROR!");
        while(1) delay(100);
    }
    
    adc1_config_width(ADC_WIDTH_BIT_12);
    adc1_config_channel_atten(ADC1_CHANNEL_6, ADC_ATTEN_DB_12);
    
    timer = timerBegin(0, 80, true);
    timerAttachInterrupt(timer, &onTimer, true);
    timerAlarmWrite(timer, 1000000 / SAMPLE_RATE, true);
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
    speakerPowerOn();
    M5.Speaker.tone(600, 150);
    delay(150);
    speakerPowerOff();
    
    Serial.println("CMD:CANCEL");
    
    current_state = IDLE;
    drawUI(IDLE);
}

void loop() {
    M5.update();
    updateLEDs();
    updateDynamicUI();

    // Menu activation logic (Hold C for 5s)
    static uint32_t btnC_press_start = 0;
    if (M5.BtnC.isPressed()) {
        if (btnC_press_start == 0) btnC_press_start = millis();
        if (current_state != MENU && (millis() - btnC_press_start > 5000)) {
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
        
        if (line.startsWith("CHUNK:")) {
            // ... (keep chunk logic)
        }

        if (line.startsWith("CMD:STREAM")) {
            if (current_state != THINKING) return;

            timerAlarmDisable(timer);
            current_state = SPEAKING;
            
            if (!dnd_mode) speakerPowerOn();

            uint32_t bytes_received = 0;
            Serial.setTimeout(5000); 

            while (true) {
                M5.update();
                updateLEDs();
                // Check for quick cancel during streaming
                if (M5.BtnC.wasPressed()) {
                    handleCancellation();
                    return;
                }

                if (Serial.available() > 0) {
                    String chunk_line = Serial.readStringUntil('\n');
                    chunk_line.trim();

                    if (chunk_line.startsWith("CHUNK:")) {
                        int chunk_size = chunk_line.substring(6).toInt();
                        if (chunk_size == 0 || bytes_received + chunk_size > BUFFER_SIZE) break;
                        
                        int read = Serial.readBytes((uint8_t*)audio_buffer + bytes_received, chunk_size);
                        if (read > 0) {
                            if (!dnd_mode) {
                                while (M5.Speaker.isPlaying(0) >= 2) {
                                    delay(5);
                                    M5.update();
                                    updateLEDs();
                                }
                                M5.Speaker.playRaw(audio_buffer + (bytes_received / 2), read / 2, SAMPLE_RATE, false, 1, 0, false);
                            }
                            bytes_received += read;
                            Serial.println("ACK");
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
                while (M5.Speaker.isPlaying(0)) {
                    delay(10);
                    M5.update();
                    updateLEDs();
                }
                speakerPowerOff();
            }
            
            Serial.setTimeout(1000); 
            timerAlarmEnable(timer);
            current_state = IDLE;
        } else if (line.startsWith("CMD:PLAY:")) {
            if (current_state != THINKING && current_state != SPEAKING) {
                int bytes_to_skip = line.substring(9).toInt();
                uint32_t start_skip = millis();
                while (bytes_to_skip > 0 && millis() - start_skip < 5000) {
                    if (Serial.available()) {
                        Serial.read();
                        bytes_to_skip--;
                    }
                    M5.update();
                    if (M5.BtnA.wasPressed()) break;
                    delay(1);
                }
                return;
            }

            if (current_state == THINKING) {
                timerAlarmDisable(timer);
                current_state = SPEAKING;
                if (!dnd_mode) speakerPowerOn();
                sample_index = 0;
            }
            
            int bytes_to_receive = line.substring(9).toInt();
            if (sample_index * sizeof(int16_t) + bytes_to_receive > BUFFER_SIZE) sample_index = 0;

            int received = Serial.readBytes((uint8_t*)(audio_buffer) + (sample_index * sizeof(int16_t)), bytes_to_receive);
            
            if (received > 0) {
                if (!dnd_mode) {
                    while (M5.Speaker.isPlaying(0) >= 2) {
                        delay(5);
                        M5.update();
                        updateLEDs();
                        if (M5.BtnC.wasPressed()) {
                            handleCancellation();
                            return;
                        }
                    }
                    M5.Speaker.playRaw(audio_buffer + sample_index, received / 2, SAMPLE_RATE, false, 1, 0, false);
                }
                sample_index += (received / 2);
                Serial.println("ACK");
            }
        } else if (line == "CMD:DONE") {
            if (current_state == SPEAKING) {
                if (!dnd_mode) {
                    while (M5.Speaker.isPlaying(0)) {
                        delay(10);
                        M5.update();
                        updateLEDs();
                        if (M5.BtnC.wasPressed()) {
                            handleCancellation();
                            return;
                        }
                    }
                    speakerPowerOff();
                }
                timerAlarmEnable(timer);
                current_state = IDLE;
                sample_index = 0;
            }
        }
    }

    static uint32_t speaking_idle_time = 0;
    if (current_state == SPEAKING) {
        if (!M5.Speaker.isPlaying(0)) {
            if (speaking_idle_time == 0) {
                speaking_idle_time = millis();
            } else if (millis() - speaking_idle_time > 10000) {
                speakerPowerOff();

                timerAlarmEnable(timer);
                current_state = IDLE;
                drawUI(IDLE);
                sample_index = 0;
                speaking_idle_time = 0;
            }
        } else {
            speaking_idle_time = 0;
        }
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
                int16_t abs_val = abs(audio_buffer[i]);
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