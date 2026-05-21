#include <M5Unified.h>
#include <driver/adc.h>

// --- State Machine Definitions ---
enum State { IDLE, LISTENING, THINKING, SPEAKING };
State current_state = IDLE;

// --- Audio & Timer Settings ---
const uint32_t SAMPLE_RATE = 16000;
const uint32_t RECORD_TIME = 4; // Hardcoded 4 seconds for now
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

// UI Helper
void updateDisplay(const char* text, uint16_t color) {
    M5.Display.fillScreen(TFT_BLACK);
    M5.Display.setTextColor(color);
    M5.Display.setCursor(10, 100);
    M5.Display.print(text);
}

void setup() {
    auto cfg = M5.config();
    M5.begin(cfg);
    
    // Fast serial for PC communication
    Serial.begin(921600); 
    Serial.setTimeout(1000); 

    // IMPORTANT: Make sure speaker is OFF during startup to avoid conflicts
    M5.Speaker.end();

    M5.Display.setTextSize(2);
    
    // Allocate PSRAM buffer
    if (!psramFound()) {
        updateDisplay("NO PSRAM!", TFT_ORANGE);
        while(1) delay(100);
    }
    audio_buffer = (int16_t*)heap_caps_malloc(BUFFER_SIZE, MALLOC_CAP_SPIRAM);
    if (audio_buffer == nullptr) {
        updateDisplay("MEM ERROR!", TFT_ORANGE);
        while(1) delay(100);
    }
    
    // Setup ADC for Mic
    adc1_config_width(ADC_WIDTH_BIT_12);
    adc1_config_channel_atten(ADC1_CHANNEL_6, ADC_ATTEN_DB_11);
    
    // Setup Timer
    timer = timerBegin(0, 80, true);
    timerAttachInterrupt(timer, &onTimer, true);
    timerAlarmWrite(timer, 1000000 / SAMPLE_RATE, true);
    timerAlarmEnable(timer);

    updateDisplay("Ready: Press A", TFT_WHITE);
}

void loop() {
    M5.update();

    // Handle Serial Commands (Incoming audio response)
    if (Serial.available() > 0) {
        String line = Serial.readStringUntil('\n');
        line.trim();
        
        if (line.startsWith("CMD:PLAY:")) {
            // Disable mic timer during playback
            timerAlarmDisable(timer);
            
            int bytes_to_receive = line.substring(9).toInt();
            current_state = SPEAKING;
            updateDisplay("SPEAKING...", TFT_GREEN);
            
            uint8_t* play_buffer = (uint8_t*)malloc(bytes_to_receive);
            if (play_buffer) {
                int received = Serial.readBytes(play_buffer, bytes_to_receive);
                
                if (received > 0) {
                    // WAKE UP SPEAKER (The pattern that works on Fire)
                    M5.Speaker.begin();
                    M5.Speaker.setVolume(200);
                    
                    M5.Speaker.playRaw((int16_t*)play_buffer, received / 2, SAMPLE_RATE, false, 1, 0, true);
                    
                    while (M5.Speaker.isPlaying()) {
                        delay(10);
                        M5.update();
                    }
                    
                    // PUT SPEAKER BACK TO SLEEP
                    M5.Speaker.end();
                }
                free(play_buffer);
            }
            
            // Re-enable timer
            timerAlarmEnable(timer);
            current_state = IDLE;
            updateDisplay("Ready: Press A", TFT_WHITE);
        }
    }

    // STATE TRANSITION: IDLE -> LISTENING
    if (M5.BtnA.wasPressed() && current_state == IDLE) {
        current_state = LISTENING;
        updateDisplay("LISTENING...", TFT_RED);
        
        Serial.println("CMD:RECORD"); 
        
        portENTER_CRITICAL(&timerMux);
        sample_index = 0;
        is_recording = true;
        portEXIT_CRITICAL(&timerMux);
    }

    // STATE TRANSITION: LISTENING -> THINKING
    if (current_state == LISTENING && !is_recording) {
        current_state = THINKING;
        updateDisplay("THINKING...", TFT_CYAN);
        
        int bytes_to_send = sample_index * sizeof(int16_t);
        
        // Protocol: Header then Raw Binary
        Serial.printf("AUDIO:%d\n", bytes_to_send);
        Serial.write((uint8_t*)audio_buffer, bytes_to_send);
        Serial.flush(); 
    }
}
