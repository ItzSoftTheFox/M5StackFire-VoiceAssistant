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
            // High-contrast Ocean Wave
            for (int i = 0; i < NUM_LEDS; i++) {
                // (i * 30) makes the wave more 'compressed' so you see more color variation
                // wave_offset * 2 makes it slightly faster than the idle pulse
                uint8_t wave = sin8((i * 30) + (wave_offset * 2)); 
                
                // Map from Deep Blue/Black to Bright Cyan
                uint8_t g = map(wave, 0, 255, 0, 180); 
                uint8_t b = map(wave, 0, 255, 30, 255);
                leds[i] = CRGB(0, g, b);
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
const uint32_t RECORD_TIME = 4;
const uint32_t MAX_SAMPLES = SAMPLE_RATE * RECORD_TIME;
const uint32_t BUFFER_SIZE = MAX_SAMPLES * sizeof(int16_t);

int16_t* audio_buffer = nullptr;
volatile uint32_t sample_index = 0;
volatile bool is_recording = false;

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
    M5.Speaker.setVolume(0);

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
        M5.Speaker.setVolume(0);
        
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
        
        if (line.startsWith("CMD:PLAY:")) {
            // Only accept playback if we are actually waiting for it (THINKING)
            if (current_state != THINKING) {
                // Ignore audio if we were cancelled or are in another state
                int bytes_to_skip = line.substring(9).toInt();
                while (bytes_to_skip > 0) {
                    int read_now = Serial.read();
                    if (read_now != -1) bytes_to_skip--;
                }
                return;
            }

            // Disable mic timer during playback
            timerAlarmDisable(timer);
            
            int bytes_to_receive = line.substring(9).toInt();
            current_state = SPEAKING;
            drawUI(SPEAKING);
            
            uint8_t* play_buffer = (uint8_t*)malloc(bytes_to_receive);
            if (play_buffer) {
                int received = Serial.readBytes(play_buffer, bytes_to_receive);
                
                if (received > 0) {
                    M5.Speaker.setVolume(200);
                    
                    M5.Speaker.playRaw((int16_t*)play_buffer, received / 2, SAMPLE_RATE, false, 1, 0, true);
                    
                    while (M5.Speaker.isPlaying()) {
                        delay(10);
                        M5.update();
                        updateLEDs(); // Keep LEDs animating during playback
                    }
                    
                    // SILENCE SPEAKER (But keep it "begun" for LEDs)
                    M5.Speaker.setVolume(0);
                }
                free(play_buffer);
            }
            
            // Re-enable timer
            timerAlarmEnable(timer);
            current_state = IDLE;
            drawUI(IDLE);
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

