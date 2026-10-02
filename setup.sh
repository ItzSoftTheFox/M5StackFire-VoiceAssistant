#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_dir"

if ! command -v uv >/dev/null 2>&1; then
    echo 'Chybí uv. Instalace: https://docs.astral.sh/uv/getting-started/installation/' >&2
    exit 1
fi

# Keep the managed interpreter inside this project; leave system Python alone.
export UV_PYTHON_INSTALL_DIR="$project_dir/.tools/python"
if [[ ! -x pc_gateway/.venv/bin/python ]]; then
    uv venv --python 3.12 --seed pc_gateway/.venv
fi
uv pip install --python pc_gateway/.venv/bin/python --torch-backend cpu \
    -r pc_gateway/requirements.txt
if [[ ! -e pc_gateway/.env ]]; then
    cp pc_gateway/.env.example pc_gateway/.env
    echo 'Vytvořen pc_gateway/.env. Doplň GROQ_API_KEY, NVIDIA_API_KEY a nastav SERIAL_PORT.'
fi
echo 'Prostředí je připravené. Nastavení ověř příkazem ./start.sh --check.'
