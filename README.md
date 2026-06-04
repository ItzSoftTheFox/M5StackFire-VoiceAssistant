# 🎙️ M5 AI Voice Assistant

A sophisticated AI voice assistant project that turns an M5Stack Fire into a smart speaker interface, leveraging a PC-based gateway for powerful AI processing (STT, LLM, TTS) and RAG.

---

## ✨ Key Features

- **Full Voice Interaction:** Single-button recording with automatic Voice Activity Detection (VAD) to sense when you've finished speaking.
- **RAG (Retrieval-Augmented Generation):** The assistant has access to a local database of school documents (PDF, Markdown) for EDUCAnet Brno. It provides answers based on real data (study fields, regulations, schedules).
- **Ultra-Low Latency:** 
    - **Groq (Whisper)** for near-instant speech-to-text transcription.
    - **Sentence-level Streaming:** The assistant begins speaking as soon as the first sentence is generated, without waiting for the full LLM response.
- **Visual Feedback:** 
    - Modern UI on the M5Stack display (cards, animated scanners, real-time mic level bar).
    - LED state indication (IDLE, LISTENING, THINKING, SPEAKING) using FastLED.
- **Robust Communication:** Custom protocol over Serial at 921,600 baud with flow control (ACK).

---

## 🛠️ Technical Implementation

### 1. Firmware (M5Stack Fire)
- **Sampling:** 16kHz, 16-bit PCM via the analog microphone (Pin 34).
- **Memory:** Utilizes 4MB of PSRAM for audio buffering, allowing up to 30 seconds of recording.
- **VAD (Voice Activity Detection):** Implemented on-device for immediate response to silence.
- **Audio Output:** Integrated speaker with smooth volume fading (fade-in/out) to eliminate popping sounds.

### 2. PC Gateway (Python)
- **STT:** `whisper-large-v3` (via Groq Cloud) – high-speed transcription.
- **LLM:** `llama-3.3-70b-instruct` (via NVIDIA NIM) – intelligent context-aware responses.
- **TTS:** `edge-tts` (voice `cs-CZ-AntoninNeural`) – natural sounding voice normalized via FFmpeg.
- **RAG Engine:** LangChain + ChromaDB with multilingual embeddings for efficient retrieval.

---

## 📁 Project Structure
- `/src`: ESP32 firmware (C++/Arduino) using PlatformIO and M5Unified.
- `/pc_gateway`: Python bridge that handles the AI API calls and audio processing.
- `/pc_gateway/documents`: Knowledge base for the RAG engine.

---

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
   SERIAL_PORT=/dev/ttyACM0  # Adjust for your OS
   ```

## 💡 Agent's Feedback (My Words)

The **Streaming Architecture** is the highlight of this project. By processing audio sentence-by-sentence, we've eliminated the typical "wait for response" frustration found in many IoT voice projects. The combination of **M5Stack's physical feedback** (LEDs/Display) and **RAG-driven intelligence** makes this a very capable platform for localized information assistants.

---
*Created by Gemini CLI for the M5audioprehravac project.*
