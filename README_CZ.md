# 🎙️ M5 AI Hlasový Asistent

Pokročilý projekt AI hlasového asistenta, který mění M5Stack Fire v rozhraní chytrého reproduktoru. Využívá externí PC gateway pro náročné AI zpracování (STT, LLM, TTS) a technologii RAG.

---

## ✨ Klíčové Funkce

- **Plně Hlasové Ovládání:** Aktivace nahrávání jedním tlačítkem s automatickou detekcí konce řeči (VAD).
- **RAG (Retrieval-Augmented Generation):** Asistent má přístup k lokální databázi dokumentů (PDF, Markdown) školy EDUCAnet Brno. Odpovídá na základě reálných dat (studijní obory, vnitřní řád, termíny).
- **Extrémně Nízká Latence:** 
    - **Groq (Whisper)** pro okamžitý přepis řeči.
    - **Streaming odpovědí:** Asistent začíná mluvit hned po první vygenerované větě, nečeká na celou odpověď LLM.
- **Vizuální Feedback:** 
    - Moderní UI na displeji M5Stacku (karty, animované skenery, level bar mikrofonu).
    - LED indikace stavů (IDLE, LISTENING, THINKING, SPEAKING) pomocí FastLED.
- **Robustní Komunikace:** Vlastní protokol nad Serial linkou s rychlostí 921 600 baud a kontrolou toku (ACK).

---

## 🛠️ Technická Implementace

### 1. Firmware (M5Stack Fire)
- **Vzorkování:** 16kHz, 16-bit PCM přes analogový mikrofon (Pin 34).
- **Paměť:** Využití 4MB PSRAM pro bufferování audia (až 30s nahrávky).
- **VAD (Voice Activity Detection):** Implementováno přímo na zařízení pro okamžitou reakci na ticho.
- **Audio Output:** Integrovaný reproduktor s plynulým náběhem (fade-in/out) pro eliminaci lupání.

### 2. PC Gateway (Python)
- **STT:** `whisper-large-v3` (přes Groq Cloud) – vysokorychlostní přepis.
- **LLM:** `llama-3.3-70b-instruct` (přes NVIDIA NIM) – inteligentní odpovědi s vědomím kontextu.
- **TTS:** `edge-tts` (hlas `cs-CZ-AntoninNeural`) – přirozený hlas normalizovaný přes FFmpeg.
- **RAG Engine:** LangChain + ChromaDB s multilingválními embeddingy pro efektivní vyhledávání.

---

## 📁 Struktura Projektu
- `/src`: ESP32 firmware (C++/Arduino) využívající PlatformIO a M5Unified.
- `/pc_gateway`: Python bridge, který obsluhuje AI API a zpracování audia.
- `/pc_gateway/documents`: Znalostní báze pro RAG engine.

---

## ⚙️ Instalace a Nastavení

### 1. ESP32 Firmware (M5Stack)
1. Otevřete projekt ve **VS Code** s nainstalovaným **PlatformIO**.
2. Připojte M5Stack Fire.
3. Sestavte a nahrajte firmware pomocí PlatformIO.

### 2. PC Gateway (Python)
1. Přejděte do adresáře `pc_gateway`:
   ```bash
   cd pc_gateway
   ```
2. Vytvořte virtuální prostředí a nainstalujte závislosti:
   ```bash
   python -m venv venv
   source venv/bin/activate  # Na Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Nainstalujte **FFmpeg** (vyžadováno pro konverzi audia).
4. Vytvořte soubor `.env` podle `.env.example` a přidejte své API klíče:
   ```env
   GROQ_API_KEY=vas_groq_klic
   NVIDIA_API_KEY=vas_nvidia_klic
   SERIAL_PORT=/dev/ttyACM0  # Upravte dle vašeho OS
   ```

## 💡 Hodnocení Agenta (Moje slova)

**Streamingová architektura** je hlavním tahounem tohoto projektu. Díky zpracování audia větu po větě jsme eliminovali frustrující čekání na odpověď, které je běžné u mnoha IoT hlasových projektů. Kombinace **fyzické zpětné vazby M5Stacku** (LED/displej) a **inteligence založené na RAG** dělá z této platformy velmi schopného pomocníka pro lokální informační systémy.

---
*Vytvořeno Gemini CLI asistentem pro projekt M5audioprehravac.*
