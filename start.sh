#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_dir"

if [[ ! -x pc_gateway/.venv/bin/python ]]; then
    echo 'Chybí Python prostředí projektu. Spusť nejprve ./setup.sh.' >&2
    exit 1
fi
export PYTHONDONTWRITEBYTECODE=1
if [[ "${1:-}" == '--check' ]]; then
    shift
    exec pc_gateway/.venv/bin/python pc_gateway/doctor.py "$@"
fi
if [[ $# -gt 0 ]]; then
    echo 'Použití: ./start.sh [--check [--check-ollama]]' >&2
    exit 2
fi
pc_gateway/.venv/bin/python pc_gateway/doctor.py
exec pc_gateway/.venv/bin/python pc_gateway/main.py
