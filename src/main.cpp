#include <M5Unified.h>
#include <driver/adc.h>

const uint32_t SAMPLE_RATE = 16000;
const uint32_t RECORD_TIME = 4; // seconds
const uint32_t MAX_SAMPLES = SAMPLE_RATE * RECORD_TIME;
const uint32_t BUFFER_SIZE = MAX_SAMPLES * sizeof(int16_t);

int16_t* audio_buffer = nullptr;
volatile uint32_t sample_index = 0;
volatile bool is_recording = false;

hw_timer_t * timer = NULL;
portMUX_TYPE timerMux = portMUX_INITIALIZER_UNLOCKED;

// Timer interrupt - runs 16000 times per second
void IRAM_ATTR onTimer() {
    portENTER_CRITICAL_ISR(&timerMux);
    
    // Only save data if we are in recording state and have space
    if (is_recording && sample_index < MAX_SAMPLES) {
        int val = adc1_get_raw(ADC1_CHANNEL_6); // Read Pin 34
        int16_t sample = (val - 2048) * 16;     // Convert to 16-bit PCM
        audio_buffer[sample_index++] = sample;
        
        // Auto-stop when buffer is full
        if (sample_index >= MAX_SAMPLES) {
            is_recording = false; 
        }
    }
    
    portEXIT_CRITICAL_ISR(&timerMux);
}

void updateDisplay(const char* text, uint16_t color = TFT_WHITE) {
    M5.Display.fillScreen(TFT_BLACK);
    M5.Display.setTextColor(color);
    M5.Display.setCursor(10, 100);
    M5.Display.print(text);
}

void setup() {
    auto cfg = M5.config();
    M5.begin(cfg);
    
    // Make sure I2S speaker is off during setup
    M5.Speaker.end(); 

    M5.Display.setTextSize(2);
    
    // 1. Allocate PSRAM
    if (!psramFound()) {
        updateDisplay("NO PSRAM!", TFT_RED);
        while(1) delay(100);
    }
    
    audio_buffer = (int16_t*)heap_caps_malloc(BUFFER_SIZE, MALLOC_CAP_SPIRAM);
    if (audio_buffer == nullptr) {
        updateDisplay("MALLOC FAIL!", TFT_RED);
        while(1) delay(100);
    }

    // 2. Setup ADC for Microphone (Pin 34)
    adc1_config_width(ADC_WIDTH_BIT_12);
    adc1_config_channel_atten(ADC1_CHANNEL_6, ADC_ATTEN_DB_11);

    // 3. Setup Timer for 16kHz sampling
    timer = timerBegin(0, 80, true);
    timerAttachInterrupt(timer, &onTimer, true);
    timerAlarmWrite(timer, 1000000 / SAMPLE_RATE, true);
    timerAlarmEnable(timer);

    updateDisplay("Ready: Press A", TFT_GREEN);
}

void loop() {
    M5.update();

    if (M5.BtnA.wasPressed()) {
        // --- 1. RECORDING ---
        updateDisplay("RECORDING...", TFT_RED);
        
        // Reset index and tell Timer to start saving data
        portENTER_CRITICAL(&timerMux);
        sample_index = 0;
        is_recording = true;
        portEXIT_CRITICAL(&timerMux);

        // Wait until Timer fills the buffer (is_recording turns false inside ISR)
        while (is_recording) {
            delay(10);
            M5.update();
        }

        // --- 2. PLAYBACK ---
        updateDisplay("PLAYING...", TFT_BLUE);
        
        // Wake up the speaker safely
        M5.Speaker.begin();
        M5.Speaker.setVolume(128);
        
        // Play the recorded buffer
        M5.Speaker.playRaw(audio_buffer, MAX_SAMPLES, SAMPLE_RATE, false, 1);
        
        while (M5.Speaker.isPlaying()) {
            delay(10);
            M5.update();
        }

        // Put speaker back to sleep so it doesn't cause noise/issues
        M5.Speaker.end();
        
        updateDisplay("Ready: Press A", TFT_GREEN);
    }
}