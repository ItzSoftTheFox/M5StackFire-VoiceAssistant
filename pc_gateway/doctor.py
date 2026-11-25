"""Check local setup without opening the serial port or initializing AI services."""

import argparse
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import sys
import urllib.error
import urllib.request

BASE_PATH = Path(__file__).resolve().parent
DEPENDENCIES = (
    'pyserial', 'python-dotenv', 'openai', 'ollama', 'edge-tts', 'groq', 'rich',
    'langchain-community', 'langchain-classic', 'langchain-huggingface',
    'langchain-text-splitters', 'langchain-chroma', 'chromadb',
    'sentence-transformers', 'pypdf', 'rank-bm25',
)


def load_settings():
    settings = {}
    try:
        from dotenv import dotenv_values
    except ImportError:
        pass  # Dependency check below explains how to install missing packages.
    else:
        settings.update(dotenv_values(BASE_PATH / '.env'))
    settings.update(os.environ)
    return settings


def check_key(settings, name):
    value = (settings.get(name) or '').strip()
    return bool(value) and not value.lower().startswith(('your_', 'vas_', 'replace_', '<'))


def local_checks(settings):
    """Return errors and notes; never include credentials in either list."""
    errors, notes = [], []
    missing = []
    for package in DEPENDENCIES:
        try:
            metadata.version(package)
        except metadata.PackageNotFoundError:
            missing.append(package)
    if missing:
        errors.append('Chybí knihovny: ' + ', '.join(missing) + '. Spusť ./setup.sh.')
    if not shutil.which('ffmpeg'):
        errors.append('Chybí FFmpeg v PATH; nainstaluj jej pro svůj operační systém.')
    stt_mode = (settings.get('STT_MODE') or 'groq').strip().lower()
    if stt_mode not in {'groq', 'mac'}:
        errors.append('STT_MODE musí být groq nebo mac.')
    elif stt_mode == 'mac':
        if not (BASE_PATH.parent / 'mac_demo' / 'MacSTT.app').exists():
            errors.append('Pro STT_MODE=mac chybí mac_demo/MacSTT.app; spusť mac_demo/build.sh.')
        else:
            notes.append('STT: Apple on-device rozpoznávání (MacSTT.app).')
    elif not check_key(settings, 'GROQ_API_KEY'):
        errors.append('Doplň GROQ_API_KEY v pc_gateway/.env (přepis řeči).')
    mode = (settings.get('LLM_MODE') or 'cloud').strip().lower()
    if mode not in {'local', 'cloud', 'claude'}:
        errors.append('LLM_MODE musí být local, cloud nebo claude.')
    elif mode == 'claude':
        if shutil.which('claude'):
            notes.append(f"LLM: Claude Code CLI, model {settings.get('LLM_CLAUDE_MODEL') or 'haiku'}.")
        else:
            errors.append('Pro LLM_MODE=claude chybí příkaz claude v PATH.')
    elif mode == 'cloud' and not check_key(settings, 'NVIDIA_API_KEY'):
        errors.append('Pro LLM_MODE=cloud doplň NVIDIA_API_KEY v pc_gateway/.env.')
    elif mode == 'local':
        model = settings.get('LLM_LOCAL_MODEL') or 'qwen3:8b'
        notes.append(f'Lokální LLM: Ollama, model {model}. Dostupnost ověř --check-ollama.')
        if not check_key(settings, 'NVIDIA_API_KEY'):
            notes.append('NVIDIA fallback není nastaven; odpovědi vyžadují funkční Ollama.')
    port = (settings.get('SERIAL_PORT') or '').strip()
    if not port:
        errors.append('Nastav SERIAL_PORT v pc_gateway/.env.')
    elif '://' in port:
        notes.append(f'Síťové spojení s M5 ({port}); dostupnost se ověří až při startu gateway.')
    elif os.name != 'nt':
        path = Path(port)
        if not path.exists():
            errors.append(f'Sériový port {port} neexistuje. Připoj M5Stack a nastav SERIAL_PORT.')
        elif not os.access(path, os.R_OK | os.W_OK):
            errors.append(f'Chybí oprávnění pro {port}. Zkontroluj skupinu zařízení a členství uživatele.')
    documents = BASE_PATH / 'documents' / 'Educanet'
    counts = {suffix: sum(1 for _ in documents.rglob('*' + suffix)) for suffix in ('.md', '.pdf')}
    if not any(counts.values()):
        errors.append(f'Chybí znalostní dokumenty v {documents}.')
    else:
        notes.append(f"Znalostní báze: {counts['.md']} Markdown, {counts['.pdf']} PDF.")
    notes.append('První start RAG může stáhnout embedding model z Hugging Face a vytvořit lokální index.')
    return errors, notes


def check_ollama(settings):
    """Optional read-only request to the configured Ollama server, with no API keys."""
    host = (settings.get('OLLAMA_HOST') or 'http://localhost:11434').rstrip('/')
    model = settings.get('LLM_LOCAL_MODEL') or 'qwen3:8b'
    try:
        with urllib.request.urlopen(host + '/api/tags', timeout=3) as response:
            models = json.load(response)
        names = {item['name'] for item in models.get('models', [])}
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        return ['Ollama neodpovídá. Spusť ollama serve nebo nastav LLM_MODE=cloud.']
    if model not in names and model + ':latest' not in names:
        return [f'V Ollama chybí model {model}. Stáhni jej příkazem: ollama pull {model}']
    return []


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-ollama', action='store_true', help='Ověřit také server a model Ollama.')
    args = parser.parse_args(argv)
    settings = load_settings()
    errors, notes = local_checks(settings)
    if args.check_ollama and settings.get('LLM_MODE', 'cloud').strip().lower() == 'local':
        ollama_errors = check_ollama(settings)
        if check_key(settings, 'NVIDIA_API_KEY'):
            notes.extend(ollama_errors)  # Cloud fallback is configured.
        else:
            errors.extend(ollama_errors)
    print(f'Python {sys.version.split()[0]}: {sys.executable}')
    for note in notes:
        print('INFO:', note)
    for error in errors:
        print('CHYBÍ:', error)
    if not errors:
        print('Lokální kontroly prošly. Živé STT/LLM/TTS ani sériový přenos nebyly testovány.')
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
