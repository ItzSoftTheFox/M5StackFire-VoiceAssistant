#include <M5Unified.h>
#include <driver/adc.h>
#include <FastLED.h>

// --- State Machine Definitions ---
enum State { IDLE, LISTENING, THINKING, SPEAKING };
State current_state = IDLE;

// --- LED & Animation Settings ---
#define LED_PIN 15
#define NUM_LEDS 10
CRGB leds[NUM_LEDS];

void updateLEDs() {
    static uint8_t wave_offset = 0;
    static uint32_t last_update = 0;
    
    // Slow down the update rate of the animation frame
    if (millis() - last_update < 20) return; 
    last_update = millis();
    
    wave_offset += 1; // Much slower increment (was 4)

    switch (current_state) {
        case IDLE:
            // Soft White for Ready
            fill_solid(leds, NUM_LEDS, CRGB(50, 50, 50));
            break;

        case LISTENING:
            // High-contrast Red Wave
            for (int i = 0; i < NUM_LEDS; i++) {
                // (i * 30) makes the wave more 'compressed' so you see more color variation
                // wave_offset * 2 makes it slightly faster than the idle pulse
                uint8_t wave = sin8((i * 30) + (wave_offset * 2)); 
                
                // Map from Dark Red to Bright Red
                uint8_t r = map(wave, 0, 255, 30, 255); 
                leds[i] = CRGB(r, 0, 0);
            }
            break;

        case THINKING:
            // Full Breathing Cyan (Color to OFF)
            {
                // sin8 goes 0-255. We use it to drive the brightness directly.
                uint8_t pulse = sin8(wave_offset * 2); 
                uint8_t g = map(pulse, 0, 255, 0, 150);
                uint8_t b = map(pulse, 0, 255, 0, 255);
                fill_solid(leds, NUM_LEDS, CRGB(0, g, b));
            }
            break;

        case SPEAKING:
            // Solid Green
            fill_solid(leds, NUM_LEDS, CRGB(0, 100, 0));
            break;
    }
    FastLED.show();
}

// --- Audio & Timer Settings ---
const uint32_t SAMPLE_RATE = 16000;
const uint32_t RECORD_TIME = 30;
const uint32_t MAX_SAMPLES = SAMPLE_RATE * RECORD_TIME;
const uint32_t BUFFER_SIZE = MAX_SAMPLES * sizeof(int16_t);

int16_t* audio_buffer = nullptr;
volatile uint32_t sample_index = 0;
volatile bool is_recording = false;

uint32_t last_voice_time = 0;
bool voice_detected = false;
const int VAD_THRESHOLD = 5000; // Adjust based on environment noise
const uint32_t SILENCE_TIMEOUT = 1500; // 1.5 seconds of silence to stop

hw_timer_t * timer = NULL;
portMUX_TYPE timerMux = portMUX_INITIALIZER_UNLOCKED;

// Timer ISR: Reads analog mic 16000 times per second
void IRAM_ATTR onTimer() {
    portENTER_CRITICAL_ISR(&timerMux);
    if (is_recording && sample_index < MAX_SAMPLES) {
        int val = adc1_get_raw(ADC1_CHANNEL_6); // Pin 34
        audio_buffer[sample_index++] = (val - 2048) * 16; 
        if (sample_index >= MAX_SAMPLES) {
            is_recording = false;
        }
    }
    portEXIT_CRITICAL_ISR(&timerMux);
}

// UI Helper - Modern Card Design
void drawUI(State state) {
    M5.Display.startWrite();
    
    // Background - Dark mode
    uint16_t bgColor = M5.Display.color565(18, 18, 18);
    M5.Display.fillScreen(bgColor);

    // Header
    M5.Display.setTextColor(M5.Display.color565(100, 100, 100));
    M5.Display.setTextDatum(top_center);
    M5.Display.setFont(&fonts::FreeSansBold9pt7b);
    M5.Display.drawString("AI VOICE ASSISTANT", 160, 12);

    // Main Card
    uint16_t cardColor = M5.Display.color565(36, 36, 38);
    M5.Display.fillRoundRect(15, 45, 290, 150, 12, cardColor);
    
    uint16_t accentColor = TFT_WHITE;
    const char* statusText = "READY";
    const char* subText = "Tap Button A to talk";
    
    switch (state) {
        case IDLE:
            accentColor = M5.Display.color565(200, 200, 200);
            statusText = "READY";
            subText = "Tap Button A";
            break;
        case LISTENING:
            accentColor = M5.Display.color565(255, 59, 48); // iOS Red
            statusText = "LISTENING";
            subText = "Recording...";
            break;
        case THINKING:
            accentColor = M5.Display.color565(10, 132, 255); // iOS Blue
            statusText = "THINKING";
            subText = "Searching documents...";
            break;
        case SPEAKING:
            accentColor = M5.Display.color565(48, 209, 88); // iOS Green
            statusText = "SPEAKING";
            subText = "AI is replying...";
            break;
    }

    // Left Accent Bar
    M5.Display.fillRoundRect(15, 45, 6, 150, 6, accentColor);
    
    // Status Text
    M5.Display.setTextColor(accentColor);
    M5.Display.setFont(&fonts::FreeSansBold18pt7b);
    M5.Display.setTextDatum(middle_center);
    M5.Display.drawString(statusText, 160, 105);
    
    // Sub Text
    M5.Display.setTextColor(M5.Display.color565(180, 180, 180));
    M5.Display.setFont(&fonts::FreeSans9pt7b);
    M5.Display.drawString(subText, 160, 155);

    // Footer
    if (state == IDLE) {
        M5.Display.setTextColor(TFT_WHITE);
        M5.Display.setTextDatum(bottom_center);
        M5.Display.setFont(&fonts::FreeSansBold9pt7b);
        M5.Display.drawString("[A]", 65, 225);
    } else {
        M5.Display.setTextColor(M5.Display.color565(150, 150, 150));
        M5.Display.setTextDatum(bottom_center);
        M5.Display.setFont(&fonts::FreeSansBold9pt7b);
        M5.Display.drawString("[C] CANCEL", 255, 225);
    }

    M5.Display.endWrite();
}

// Add a separate function for continuous UI updates (like animations)
void updateDynamicUI() {
    if (current_state == THINKING) {
        static int scan_x = 30;
        static int direction = 2;
        static uint32_t last_anim = 0;

        if (millis() - last_anim > 30) {
            last_anim = millis();
            
            M5.Display.startWrite();
            // Erase old scan line area within the card
            M5.Display.fillRect(30, 125, 260, 4, M5.Display.color565(36, 36, 38));
            
            // Draw new scan line
            scan_x += direction;
            if (scan_x > 260 || scan_x < 30) direction *= -1;
            
            M5.Display.fillRoundRect(scan_x, 125, 30, 4, 2, M5.Display.color565(10, 132, 255));
            M5.Display.endWrite();
        }
    } else if (current_state == LISTENING && is_recording) {
        static uint32_t last_bar_update = 0;
        if (millis() - last_bar_update > 50) {
            last_bar_update = millis();

            // Calculate peak amplitude from last few samples
            uint32_t current_idx = sample_index;
            uint32_t window = 800; // 50ms
            uint32_t start = (current_idx > window) ? current_idx - window : 0;
            
            int32_t peak = 0;
            for (uint32_t i = start; i < current_idx; i++) {
                int16_t val = abs(audio_buffer[i]);
                if (val > peak) peak = val;
            }

            // Map peak to bar width (max amplitude is ~32768, but voice is usually lower)
            // Let's assume 15000 is a "loud" peak for mapping
            int bar_width = map(peak, 0, 15000, 0, 240);
            if (bar_width > 240) bar_width = 240;

            M5.Display.startWrite();
            // Background of the bar area
            M5.Display.fillRect(40, 135, 240, 12, M5.Display.color565(25, 25, 25));
            // Threshold marker (VAD_THRESHOLD mapped)
            int threshold_x = map(VAD_THRESHOLD, 0, 15000, 0, 240);
            M5.Display.drawFastVLine(40 + threshold_x, 135, 12, M5.Display.color565(80, 80, 80));
            // Actual Level Bar
            M5.Display.fillRoundRect(40, 135, bar_width, 12, 2, M5.Display.color565(255, 59, 48)); // iOS Red
            M5.Display.endWrite();
        }
    }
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

void setup() {
    auto cfg = M5.config();
    M5.begin(cfg);
    
    // Fast serial for PC communication
    Serial.setRxBufferSize(16384);
    Serial.begin(921600); 
    Serial.setTimeout(1000); 

    // Initial LED state
    FastLED.addLeds<SK6812, LED_PIN, GRB>(leds, NUM_LEDS);
    FastLED.setBrightness(40);
    fill_solid(leds, NUM_LEDS, CRGB::Black);
    FastLED.show();

    // M5Stack Fire LEDs are powered through the Speaker system.
    // We keep Speaker initialized but set volume to 0 when not in use.
    M5.Speaker.begin();
    M5.Speaker.end();
    dacWrite(25, 0); // Kill DAC hiss
    M5.Speaker.setChannelVolume(0, 255); // Channel 0 max volume

    // Allocate PSRAM buffer
    if (!psramFound()) {
        drawError("NO PSRAM!");
        while(1) delay(100);
    }
    audio_buffer = (int16_t*)heap_caps_malloc(BUFFER_SIZE, MALLOC_CAP_SPIRAM);
    if (audio_buffer == nullptr) {
        drawError("MEM ERROR!");
        while(1) delay(100);
    }
    
    // Setup ADC for Mic
    adc1_config_width(ADC_WIDTH_BIT_12);
    adc1_config_channel_atten(ADC1_CHANNEL_6, ADC_ATTEN_DB_12);
    
    // Setup Timer
    timer = timerBegin(0, 80, true);
    timerAttachInterrupt(timer, &onTimer, true);
    timerAlarmWrite(timer, 1000000 / SAMPLE_RATE, true);
    timerAlarmEnable(timer);

    drawUI(IDLE);
}

void loop() {
    M5.update();
    updateLEDs();
    updateDynamicUI();

    // GLOBAL CANCEL: Button C resets to IDLE from any active state
    if (M5.BtnC.wasPressed() && current_state != IDLE) {
        // Stop recording
        is_recording = false;
        timerAlarmDisable(timer);
        timerAlarmEnable(timer); // Re-enable alarm but not recording
        
        // Stop playback
        M5.Speaker.stop();
        M5.Speaker.end();
        
        // Notify PC
        Serial.println("CMD:CANCEL");
        
        // Reset state
        current_state = IDLE;
        drawUI(IDLE);
        return;
    }

    // Handle Serial Commands (Incoming audio response)
    if (Serial.available() > 0) {
        String line = Serial.readStringUntil('\n');
        line.trim();
        
        if (line.startsWith("CMD:STREAM")) {
            Serial.println("DEBUG: Entering STREAM mode");
            if (current_state != THINKING) {
                Serial.println("DEBUG: Not in THINKING state, ignoring");
                return;
            }

            timerAlarmDisable(timer);
            current_state = SPEAKING;
            drawUI(SPEAKING);
            
            // Smooth fade in
            M5.Speaker.begin();
            M5.Speaker.setVolume(0);
            for(int v = 0; v <= 255; v += 15) {
                M5.Speaker.setVolume(v);
                delay(2);
            }
            M5.Speaker.setVolume(255);

            uint32_t bytes_received = 0;
            Serial.setTimeout(5000); 

            while (true) {
                String chunk_line = Serial.readStringUntil('\n');
                chunk_line.trim();
                
                if (chunk_line.length() > 0) {
                    Serial.print("DEBUG: Received header: ");
                    Serial.println(chunk_line);
                }

                if (chunk_line.startsWith("CHUNK:")) {
                    int chunk_size = chunk_line.substring(6).toInt();
                    if (chunk_size == 0) {
                        Serial.println("DEBUG: End of stream (CHUNK:0)");
                        break; 
                    }
                    
                    if (bytes_received + chunk_size > BUFFER_SIZE) {
                        Serial.println("DEBUG: Buffer Overflow! Stopping stream.");
                        break;
                    }
                    
                    int read = Serial.readBytes((uint8_t*)audio_buffer + bytes_received, chunk_size);
                    if (read > 0) {
                        // Wait for space in speaker queue
                        while (M5.Speaker.isPlaying(0) >= 2) {
                            delay(5);
                            M5.update();
                            updateLEDs();
                        }
                        
                        M5.Speaker.playRaw(audio_buffer + (bytes_received / 2), read / 2, SAMPLE_RATE, false, 1, 0, false);
                        bytes_received += read;
                        
                        // ACK this chunk so PC can send next one
                        Serial.println("ACK");
                    } else {
                        Serial.println("DEBUG: Failed to read raw bytes after header");
                    }
                } else if (chunk_line == "CMD:CANCEL") {
                    Serial.println("DEBUG: Received CANCEL command");
                    M5.Speaker.stop(0);
                    break;
                } else if (chunk_line == "" && bytes_received > 0) {
                    Serial.println("DEBUG: Timeout waiting for next chunk header");
                    break;
                }

                M5.update();
                updateLEDs();
            }

            Serial.println("DEBUG: Stream loop finished, waiting for playback to end...");
            while (M5.Speaker.isPlaying(0)) {
                delay(10);
                M5.update();
                updateLEDs();
            }
            
            // Smooth fade out
            for(int v = 255; v >= 0; v -= 15) {
                M5.Speaker.setVolume(v);
                delay(2);
            }
            M5.Speaker.end();
            dacWrite(25, 0); 
            
            Serial.println("DEBUG: Playback finished, returning to IDLE");

            Serial.setTimeout(1000); 
            timerAlarmEnable(timer);
            current_state = IDLE;
            drawUI(IDLE);
        } else if (line.startsWith("CMD:PLAY:")) {
            // Only accept playback if we are actually waiting for it (THINKING or SPEAKING)
            if (current_state != THINKING && current_state != SPEAKING) {
                // Ignore audio if we were cancelled or are in another state
                int bytes_to_skip = line.substring(9).toInt();
                while (bytes_to_skip > 0) {
                    int read_now = Serial.read();
                    if (read_now != -1) bytes_to_skip--;
                }
                return;
            }

            // Transition to SPEAKING on first slice
            if (current_state == THINKING) {
                timerAlarmDisable(timer);
                current_state = SPEAKING;
                drawUI(SPEAKING);
                
                // Smooth fade in to prevent pop
                M5.Speaker.begin();
                M5.Speaker.setVolume(0);
                for(int v = 0; v <= 255; v += 15) {
                    M5.Speaker.setVolume(v);
                    delay(2);
                }
                M5.Speaker.setVolume(255);
                
                sample_index = 0; // Reset our buffer pointer for the new response
            }
            
            int bytes_to_receive = line.substring(9).toInt();
            
            // Safety check: ensure we don't exceed the 4MB buffer
            if (sample_index * sizeof(int16_t) + bytes_to_receive > BUFFER_SIZE) {
                Serial.println("DEBUG: Buffer full, resetting pointer");
                sample_index = 0;
            }

            // Read directly into PSRAM buffer at the current offset
            int received = Serial.readBytes((uint8_t*)(audio_buffer) + (sample_index * sizeof(int16_t)), bytes_to_receive);
            
            if (received > 0) {
                // Wait for space in speaker queue to prevent dropping chunks
                while (M5.Speaker.isPlaying(0) >= 2) {
                    delay(5);
                    M5.update();
                    updateLEDs();
                }

                // Play the new slice (add to speaker queue)
                M5.Speaker.playRaw(audio_buffer + sample_index, received / 2, SAMPLE_RATE, false, 1, 0, false);
                
                // Advance the pointer so the NEXT CMD:PLAY doesn't overwrite this one
                sample_index += (received / 2);

                // ACK this chunk so PC can send next one
                Serial.println("ACK");
            }
            
            // IMPORTANT: We do NOT wait here. We return to the loop to listen for more CMD:PLAY
        } else if (line == "CMD:DONE") {
            if (current_state == SPEAKING) {
                // Wait for the remaining audio to finish playing naturally
                while (M5.Speaker.isPlaying(0)) {
                    delay(10);
                    M5.update();
                    updateLEDs();
                }
                // Smooth fade out to prevent pop
                for(int v = 255; v >= 0; v -= 15) {
                    M5.Speaker.setVolume(v);
                    delay(2);
                }
                M5.Speaker.end(); // Completely power off the speaker hardware to block USB noise
                dacWrite(25, 0); 
                
                timerAlarmEnable(timer);
                current_state = IDLE;
                drawUI(IDLE);
                sample_index = 0;
            }
        }
    }

    // STATE TRANSITION: Timeout for SPEAKING if no data arrives and queue is empty for a long time
    static uint32_t speaking_idle_time = 0;
    if (current_state == SPEAKING) {
        if (!M5.Speaker.isPlaying(0)) {
            if (speaking_idle_time == 0) {
                speaking_idle_time = millis();
            } else if (millis() - speaking_idle_time > 10000) { // 10 seconds timeout fallback
                // Smooth fade out to prevent pop
                for(int v = 255; v >= 0; v -= 15) {
                    M5.Speaker.setVolume(v);
                    delay(2);
                }
                M5.Speaker.end(); // Completely power off the speaker hardware to block USB noise
                dacWrite(25, 0); 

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

    // STATE TRANSITION: IDLE -> LISTENING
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

    // VAD Logic: Check for silence to auto-cut
    if (current_state == LISTENING && is_recording) {
        static uint32_t last_vad_check = 0;
        if (millis() - last_vad_check > 100) {
            last_vad_check = millis();
            
            // Check last 100ms of samples
            uint32_t current_idx = sample_index;
            uint32_t window_size = 1600; // 100ms at 16kHz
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
            
            // Stop if silence for SILENCE_TIMEOUT after some voice was detected
            // Or if absolute silence for 5 seconds from start
            if (voice_detected) {
                if (millis() - last_voice_time > SILENCE_TIMEOUT) {
                    is_recording = false;
                }
            } else {
                if (millis() - last_voice_time > 5000) {
                    is_recording = false; // Never started talking
                }
            }
        }
    }

    // STATE TRANSITION: LISTENING -> THINKING
    if (current_state == LISTENING && !is_recording) {
        current_state = THINKING;
        drawUI(THINKING);
        
        int bytes_to_send = sample_index * sizeof(int16_t);
        
        // Protocol: Header then Raw Binary
        Serial.printf("AUDIO:%d\n", bytes_to_send);
        Serial.write((uint8_t*)audio_buffer, bytes_to_send);
        Serial.flush(); 
    }
}
