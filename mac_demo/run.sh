#!/usr/bin/env bash
# Mac demo: macOS STT -> school RAG -> local `claude -p` -> macOS `say`.
#   mac_demo/run.sh            voice mode
#   mac_demo/run.sh --text     type questions
#   mac_demo/run.sh --model sonnet --voice Zuzana --no-rag
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
[[ -x pc_gateway/.venv/bin/python ]] || { echo 'Run ./setup.sh first.' >&2; exit 1; }
[[ -d mac_demo/MacSTT.app ]] || mac_demo/build.sh
export PYTHONDONTWRITEBYTECODE=1 TOKENIZERS_PARALLELISM=false
exec pc_gateway/.venv/bin/python mac_demo/mac_demo.py "$@"
