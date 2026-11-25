# M5Stack Fire Voice Assistant

A USB-connected M5Stack Fire records speech and plays responses. A Python PC gateway
runs **Groq STT → document retrieval → Ollama/NVIDIA LLM → edge-tts → PCM playback**.

**[Český návod: struktura projektu, nastavení a spuštění](README_CZ.md)**

## Project map

| Path | Purpose |
| --- | --- |
| `src/main.cpp`, `platformio.ini` | Arduino/ESP32 firmware and PlatformIO build |
| `pc_gateway/main.py` | Serial bridge, STT, LLM and TTS |
| `pc_gateway/rag_engine.py` | Multilingual Chroma + BM25 retrieval |
| `pc_gateway/documents/Educanet/` | School Markdown/PDF documents |
| `pc_gateway/.env.example` | API keys, serial port and LLM settings template |
| `setup.sh`, `start.sh`, `pc_gateway/doctor.py` | Environment setup, launch and preflight |
| `tests/` | Offline regression tests |

## Setup and run (Linux/macOS)

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), FFmpeg and
PlatformIO. Then, from the repository root:

```bash
./setup.sh
# Edit pc_gateway/.env: GROQ_API_KEY, SERIAL_PORT, LLM_MODE.
./start.sh --check
./start.sh --check --check-ollama  # optional Ollama server/model check
./start.sh
```

Setup creates a project-local Python 3.12 interpreter and `pc_gateway/.venv`,
installs CPU PyTorch and dependencies, and creates `.env` only if absent.
No changes are made to system Python. Existing environment variables override `.env`.

`LLM_MODE=cloud` (default) uses NVIDIA and requires `NVIDIA_API_KEY`; no local
LLM or Ollama server is needed. `GROQ_API_KEY` is always required for STT.
The default cloud model is `nvidia/nemotron-3.5-lightning-30b-a3b`, with
thinking disabled for spoken responses. The small RAG embedding model runs on the PC.
The optional `LLM_MODE=local` uses Ollama with `qwen3:8b`; prepare the server and
`ollama pull qwen3:8b`. An optional `NVIDIA_API_KEY` enables cloud fallback.
Local LLM mode still needs online Groq STT and edge-tts services.
Keys: [Groq Console](https://console.groq.com/), [NVIDIA Build](https://build.nvidia.com/).

If NVIDIA returns 410, select an available `LLM_CLOUD_MODEL` and restart.
`pc_gateway/.venv/bin/python -B pc_gateway/cloud_check.py` lists models;
adding `--model <id>` makes a small live text request to check account availability.
The former `meta/llama-3.3-70b-instruct` returned an end-of-life error during recovery.

Connect the M5Stack and set the actual port (`pio device list`), e.g. `/dev/ttyUSB0`.
Run one gateway per device and close serial monitors before starting it.
Stop it with Ctrl+C before uploading firmware or restarting with changed code.
On POSIX, the gateway locks the canonical port path before loading services and
opens serial in exclusive mode; a competing gateway exits with a clear error.
The preflight reports missing settings/devices without opening the port or calling AI APIs.
The optional Ollama check only reads its model list.

```bash
pio run -e m5stack-fire            # build without hardware
pio run -e m5stack-fire -t upload  # flash connected hardware
pc_gateway/.venv/bin/python -B -m unittest discover -s tests -v
pc_gateway/.venv/bin/python -B test_audio.py  # actual FFmpeg conversion, synthetic tone
python3 -B tests/firmware/test_audio_frames.py  # native C++ regression; needs g++
```

On this workstation PlatformIO is at `/home/Fox/.platformio/penv/bin/pio`.
The gateway can also be launched directly with
`pc_gateway/.venv/bin/python -B pc_gateway/main.py`; all data/settings paths are
relative to the gateway source files, independent of the current working directory.

The first RAG startup may download the multilingual MiniLM embedding model, parse
PDFs and build a local index. Changes to document content/settings select a new
consistent Chroma/BM25 snapshot; previous collections and legacy caches are preserved.
Explicit Hugging Face offline settings are respected, so a first startup needs a
cached model or internet access. Check the relevance of dated school documents.

Offline tests use fake hardware/AI integrations. Physical recording/playback and
live services require separate verification with the device and credentials.

## WiFi instead of USB

The firmware can also talk to the gateway over WiFi (TCP, same protocol as serial).

1. `cp include/wifi_config.example.h include/wifi_config.h` and fill in `WIFI_SSID` /
   `WIFI_PASSWORD` (2.4 GHz; the file is gitignored). Flash once over USB.
2. In `pc_gateway/.env` set `SERIAL_PORT=socket://m5voice.local:5555`
   (or the IP shown in the M5 menu: hold C for 5 s).
3. `./start.sh`. A small dot bottom-right on the idle face means the WiFi link is active.

Mac and M5 must be on the same network (guest/school WiFi often isolates clients; a phone
hotspot works). USB keeps working as a fallback whenever no WiFi gateway is connected.

## Key-less Mac mode

`STT_MODE=mac` (Apple on-device STT via `mac_demo/MacSTT.app`, build with
`mac_demo/build.sh`) and `LLM_MODE=claude` (local Claude Code CLI, `LLM_CLAUDE_MODEL=haiku`)
run the gateway without Groq/NVIDIA keys. See also [mac_demo/README.md](mac_demo/README.md).
