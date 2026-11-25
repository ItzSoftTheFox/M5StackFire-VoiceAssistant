# Mac demo (no M5Stack, no API keys)

Runs the assistant entirely on a Mac:

| Stage | Here | Real gateway |
| --- | --- | --- |
| Microphone + STT | `MacSTT.app` – Apple `SFSpeechRecognizer`, on-device `cs-CZ` | M5Stack mic → Groq Whisper |
| Retrieval | same hybrid RAG (`pc_gateway/rag_engine.py`) | same |
| LLM | local `claude -p` CLI (default `--model haiku`) | NVIDIA / Ollama |
| TTS | macOS `say -v Zuzana`, sentence by sentence | edge-tts → M5Stack speaker |

```bash
./setup.sh                 # once: Python env (shared with the gateway)
mac_demo/run.sh            # voice: Enter → speak → pause ~2 s (or Enter) → spoken answer
mac_demo/run.sh --text     # type questions instead
mac_demo/run.sh --model sonnet --no-rag --voice Zuzana --locale cs-CZ
```

The first run builds `MacSTT.app` and the RAG index (~1–2 min). macOS asks once
for **Microphone** and **Speech Recognition** permission for "MacSTT". The helper
is a separate `.app` launched with `open`, because macOS attributes those
permissions to the parent app (Terminal/VS Code), which would crash a bare CLI.
`build.sh` pins the deployment target to macOS 13, since a newer SDK otherwise
produces a binary that won't launch on the current OS.

Requirements: the Claude Code CLI (`claude`), logged in; Xcode command-line tools (`swiftc`).
