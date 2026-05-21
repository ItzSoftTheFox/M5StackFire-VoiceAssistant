# M5 Voice Assistant (M5audioprehravac)

A voice assistant project that turns an M5Stack Fire into a smart speaker interface, leveraging a PC-based gateway for powerful AI processing (STT, LLM, TTS).

## 🚀 Features
- **Voice Interaction:** Press a button to talk to your M5Stack.
- **AI Brain:** Powered by Groq (Whisper) for speech recognition and NVIDIA NIM (Llama 3) for logic.
- **Natural Voice:** High-quality Czech/English speech synthesis via Edge-TTS.
- **Fast Communication:** 921,600 baud serial connection for low-latency audio transfer.

## 🛠 Hardware Requirements
- **M5Stack Fire** (specifically chosen for its PSRAM and analog microphone).
- **USB-C Cable** for PC connection.
- **Analog Microphone** on Pin 34 (built-in on M5Stack Fire).

## 📁 Project Structure
- `/src`: ESP32 firmware (C++/Arduino) using PlatformIO and M5Unified.
- `/pc_gateway`: Python bridge that handles the AI API calls and audio processing.

## ⚙️ Installation & Setup

### 1. ESP32 Firmware (M5Stack)
1. Open the project in **VS Code** with **PlatformIO** installed.
2. Connect your M5Stack Fire.
3. Build and Upload the firmware using PlatformIO.

### 2. PC Gateway (Python)
1. Navigate to the `pc_gateway` directory:
   ```bash
   cd pc_gateway
   ```
2. Create a virtual environment and install dependencies:
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Install **FFmpeg** on your system (required for audio conversion).
4. Create a `.env` file based on `.env.example` and add your API keys:
   ```env
   GROQ_API_KEY=your_groq_key_here
   NVIDIA_API_KEY=your_nvidia_key_here
   SERIAL_PORT=/dev/ttyACM0  # Adjust for your OS (e.g., COM3 on Windows)
   ```

## 🎮 How to Use
1. Ensure the M5Stack is connected and the firmware is running.
2. Start the PC Gateway:
   ```bash
   python main.py
   ```
3. Wait for "Gateway běží" message in the terminal.
4. **Press Button A** on the M5Stack to start recording.
5. Speak (default language is Czech).
6. Wait for the "THINKING..." state to finish.
7. The M5Stack will play the AI's response.

## 🔧 Technical Details
- **Audio Format:** 16kHz, 16-bit Mono PCM.
- **Memory:** Uses PSRAM on the ESP32 to buffer audio before sending.
- **STT:** `whisper-large-v3` (via Groq).
- **LLM:** `llama-3.3-70b-instruct` (via NVIDIA NIM).
- **TTS:** `edge-tts` (AntoninNeural) with FFmpeg normalization.

## 📝 Note
This project was developed for the **M5Stack Fire**. Other M5Stack models might require adjustments in `main.cpp` for microphone pin mapping or speaker initialization.
