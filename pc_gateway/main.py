import serial
import wave
import io
import os
import errno
import hashlib
import tempfile
import unicodedata
from pathlib import Path
from contextlib import contextmanager, suppress

import asyncio
import edge_tts
import time
from groq import AsyncGroq
from openai import AsyncOpenAI
from ollama import AsyncClient as OllamaClient
from dotenv import load_dotenv

from rich.console import Console
from rich.panel import Panel
from rich.live import Live
from rich.table import Table
from rich.text import Text
from datetime import datetime

SERIAL_PORT = '/dev/ttyACM0'
BAUD_RATE = 921600
STT_MODEL = "whisper-large-v3"
LLM_MODEL_REMOTE = "nvidia/nemotron-3.5-lightning-30b-a3b"
LLM_MODEL_LOCAL = "qwen3:8b" # Upgraded to 8B for better Czech grammar
VOICE = "cs-CZ-AntoninNeural"
SYSTEM_PROMPT = """Jsi hlasový asistent v M5Stacku pro školu EDUCAnet Brno. Odpověď se čte nahlas.
Odpovídej česky, VELMI stručně: nejvýše 2–3 krátké věty, bez úvodních frází a bez opakování otázky.
Otázka pochází z automatického přepisu řeči a může obsahovat chybně rozpoznaná slova;
domysli nejpravděpodobnější význam (např. "plejtvat" = plejtvák) a odpověz na něj.
Pokud je poskytnut kontext z dokumentů školy a je relevantní, vycházej z něj.
Pokud odpověď v kontextu není, odpověz krátce podle svých znalostí."""
SAMPLE_RATE = 16000
MAX_AUDIO_BYTES = SAMPLE_RATE * 30 * 2
API_TIMEOUT = 60.0
SERIAL_TIMEOUT = 5.0
PING_INTERVAL = 3.0
ACK_TIMEOUT = 65.0
# A full 30-second PCM frame takes over ten seconds at this baud rate.
WRITE_TIMEOUT = MAX_AUDIO_BYTES * 10 / BAUD_RATE + SERIAL_TIMEOUT
serial_line_buffer = bytearray()


class DeviceError(RuntimeError):
    """An explicit firmware failure, distinct from a user button cancellation."""


def check_device_error(line):
    if line is not None and line.startswith('CMD:ERROR:'):
        reason = line.partition('CMD:ERROR:')[2] or 'unspecified device failure'
        raise DeviceError(f'Device error: {reason}')

# === LLM STRATEGY ===
# Cloud NVIDIA is the default; LLM_MODE=local optionally enables Ollama first.
USE_LOCAL_LLM = False
# LLM_MODE=claude uses the local Claude Code CLI; STT_MODE=mac uses Apple on-device STT.
USE_CLAUDE_LLM = False
LLM_MODEL_CLAUDE = "haiku"
STT_MODE = "groq"
# =====================

# === AUDIO EQUALIZER SETTINGS ===
# You can change these values to tune the sound quality.
EQ_BASS_GAIN = 4.0      # Boost bass (+dB)
EQ_MID_GAIN = -2.0      # Cut mids slightly to reduce "tinny" sound (-dB)
EQ_TREBLE_GAIN = 2.0    # Boost treble for clarity (+dB)

# FFmpeg audio filter chain with Equalizer
FFMPEG_AF = f'loudnorm=I=-16:TP=-1.5:LRA=11,bass=g={EQ_BASS_GAIN},equalizer=f=1000:width_type=h:width=200:g={EQ_MID_GAIN},treble=g={EQ_TREBLE_GAIN}'
# ================================

rag_retriever = None
groq_client = None
nvidia_client = None
ollama_client = None


def mac_backends():
    """Lazy import of the key-less macOS backends (STT_MODE=mac / LLM_MODE=claude)."""
    if __package__:
        from . import mac_backends as module
    else:
        import mac_backends as module
    return module


def configured_key(name):
    value = os.getenv(name, '').strip()
    if not value or value.lower().startswith(('your_', 'vas_', 'replace_', '<')):
        return None
    return value


def configure():
    """Load gateway-local settings without constructing clients or opening hardware."""
    global SERIAL_PORT, USE_LOCAL_LLM, LLM_MODEL_LOCAL, LLM_MODEL_REMOTE
    global USE_CLAUDE_LLM, LLM_MODEL_CLAUDE, STT_MODE
    load_dotenv(Path(__file__).resolve().parent / '.env')
    mode = os.getenv('LLM_MODE', 'cloud').strip().lower()
    if mode not in {'local', 'cloud', 'claude'}:
        raise ValueError('LLM_MODE must be local, cloud or claude.')
    USE_LOCAL_LLM = mode == 'local'
    USE_CLAUDE_LLM = mode == 'claude'
    STT_MODE = os.getenv('STT_MODE', 'groq').strip().lower()
    if STT_MODE not in {'groq', 'mac'}:
        raise ValueError('STT_MODE must be groq or mac.')
    SERIAL_PORT = os.getenv('SERIAL_PORT', '/dev/ttyACM0').strip()
    if not SERIAL_PORT:
        raise ValueError('SERIAL_PORT must not be empty.')
    if STT_MODE == 'groq' and not configured_key('GROQ_API_KEY'):
        raise ValueError('GROQ_API_KEY is required for speech transcription.')
    if mode == 'cloud' and not configured_key('NVIDIA_API_KEY'):
        raise ValueError('NVIDIA_API_KEY is required when LLM_MODE=cloud.')
    LLM_MODEL_LOCAL = os.getenv('LLM_LOCAL_MODEL', 'qwen3:8b')
    LLM_MODEL_REMOTE = os.getenv('LLM_CLOUD_MODEL', 'nvidia/nemotron-3.5-lightning-30b-a3b')
    LLM_MODEL_CLAUDE = os.getenv('LLM_CLAUDE_MODEL', 'haiku').strip() or 'haiku'


@contextmanager
def serial_port_lock(port):
    """Hold a per-user POSIX process lock before loading models or creating clients."""
    if os.name != 'posix':
        yield
        return
    import fcntl
    canonical_port = port if is_network_port(port) else os.path.realpath(port)
    key = hashlib.sha256(os.fsencode(canonical_port)).hexdigest()
    lock_path = Path(tempfile.gettempdir()) / f'm5stack-voice-gateway-{os.getuid()}-{key}.lock'
    # Keep the file after releasing: deleting it could let contenders lock different inodes.
    with lock_path.open('a+b') as lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EACCES):
                raise RuntimeError(
                    f'Serial port {port} is already used by another gateway. '
                    'Stop that gateway before starting a second instance.') from exc
            raise
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def exclusive_port_conflict(exc):
    return (getattr(exc, 'errno', None) in (errno.EAGAIN, errno.EACCES)
            and 'exclusively lock port' in str(exc))


def is_network_port(port):
    """socket://host:port (M5 over WiFi) instead of a local serial device."""
    return '://' in port


def open_serial_port():
    options = {'timeout': 0, 'write_timeout': WRITE_TIMEOUT}
    if is_network_port(SERIAL_PORT):
        return serial.serial_for_url(SERIAL_PORT, **options)
    if os.name == 'posix':
        options['exclusive'] = True
    return serial.Serial(SERIAL_PORT, BAUD_RATE, **options)


def initialize_services(load_config=True):
    """Explicit startup; importing this module performs no RAG/API initialization."""
    global rag_retriever, groq_client, nvidia_client, ollama_client
    if load_config:
        configure()
    if configured_key('GROQ_API_KEY'):
        groq_client = AsyncGroq(api_key=configured_key('GROQ_API_KEY'))
    if configured_key('NVIDIA_API_KEY'):
        nvidia_client = AsyncOpenAI(
            base_url='https://integrate.api.nvidia.com/v1',
            api_key=configured_key('NVIDIA_API_KEY'),
        )
    if USE_LOCAL_LLM:
        ollama_client = OllamaClient(host=os.getenv('OLLAMA_HOST', 'http://localhost:11434'))
    if __package__:
        from .rag_engine import initialize_rag
    else:
        from rag_engine import initialize_rag
    rag_retriever = initialize_rag()

console = Console()
live_ui = None

class UIState:
    def __init__(self):
        self.state = "IDLE"
        self.stt_text = "..."
        self.llm_response = "..."
        self.llm_source = "N/A"
        self.sources = []
        self.last_sync = "Never"

ui_state = UIState()

def get_status_renderable():
    state_colors = {
        "IDLE": "white",
        "LISTENING": "bold red",
        "THINKING (STT)": "bold cyan",
        "THINKING (LLM)": "bold cyan",
        "SPEAKING (CONVERTING)": "bold magenta",
        "SPEAKING (TTS)": "bold green",
        "SPEAKING (UPLOAD)": "bold green",
        "SPEAKING": "bold green",
        "ERROR": "bold red"
    }
    color = state_colors.get(ui_state.state, "white")
    
    table = Table.grid(expand=True)
    table.add_column()
    table.add_row(Panel(Text(ui_state.state, justify="center", style=color), title="System Status", border_style=color))
    
    report_table = Table.grid(expand=True)
    report_table.add_column(style="dim", width=12)
    report_table.add_column()
    report_table.add_row("User Said:", f"[bold blue]{ui_state.stt_text}[/]")
    report_table.add_row("AI Response:", f"[bold green]{ui_state.llm_response}[/]")
    report_table.add_row("LLM Source:", f"[bold yellow]{ui_state.llm_source}[/]")
    
    if ui_state.sources:
        source_text = ", ".join([os.path.basename(s) for s in list(set(ui_state.sources))])
        report_table.add_row("Context Sources:", f"[dim italic yellow]{source_text}[/]")

    table.add_row(Panel(report_table, title="Current Operation", border_style="yellow"))
    table.add_row(f"[bold cyan]Port:[/][white] {SERIAL_PORT} [dim]({'WiFi' if is_network_port(SERIAL_PORT) else BAUD_RATE})[/]  •  [bold cyan]Last Sync:[/] {ui_state.last_sync}")
        
    return table

def update_ui():
    if live_ui:
        live_ui.update(get_status_renderable())
        live_ui.refresh()

def print_message(source, text, style="white"):
    now = datetime.now().strftime("%H:%M:%S")
    ui_state.last_sync = now
    title = f"[{style}]{source}[/] - [dim]{now}[/]"
    console.print(Panel(text, title=title, border_style=style, expand=False))
    update_ui()

def print_error(error_msg):
    now = datetime.now().strftime("%H:%M:%S")
    ui_state.last_sync = now
    console.print(Panel(error_msg, title=f"[bold red]ERROR[/] - [dim]{now}[/]", border_style="red", expand=False))
    update_ui()

def read_protocol_line(ser):
    """Consume only a complete control line; preserve fragmented serial input."""
    while ser.in_waiting:
        byte = ser.read(1)
        if not byte:
            return None
        if byte == b'\n':
            line = serial_line_buffer.decode('utf-8', errors='replace').strip()
            serial_line_buffer.clear()
            return line
        serial_line_buffer.extend(byte)
        if len(serial_line_buffer) > 128:
            serial_line_buffer.clear()
            raise ValueError('Serial control line exceeds 128 bytes.')
    return None


def is_cancelled(ser):
    line = read_protocol_line(ser) if ser is not None else None
    check_device_error(line)
    if line == 'CMD:CANCEL':
        ui_state.state = 'IDLE'
        ui_state.stt_text = 'CANCELLED'
        update_ui()
        return True
    return False


async def cancellable(awaitable, ser=None, timeout=None):
    """Bound each remote operation and keep cancellation responsive while waiting."""
    task = asyncio.ensure_future(awaitable)
    deadline = time.monotonic() + (API_TIMEOUT if timeout is None else timeout)
    try:
        while not task.done():
            if is_cancelled(ser):
                raise asyncio.CancelledError()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError()
            await asyncio.wait({task}, timeout=min(0.05, remaining))
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


def write_all(ser, data):
    offset = 0
    while offset < len(data):
        written = ser.write(data[offset:])
        if not written:
            raise serial.SerialTimeoutException('Serial write made no progress.')
        offset += written


async def read_audio(ser, size):
    if size <= 0 or size > MAX_AUDIO_BYTES or size % 2:
        raise serial.SerialException(f'Invalid AUDIO length: {size}; expected even size 2..{MAX_AUDIO_BYTES}.')
    data = bytearray()
    idle_timeout = 15.0 if is_network_port(SERIAL_PORT) else SERIAL_TIMEOUT
    deadline = time.monotonic() + idle_timeout
    while len(data) < size:
        chunk = ser.read(min(size - len(data), 4096))
        if chunk:
            data.extend(chunk)
            deadline = time.monotonic() + idle_timeout
        elif time.monotonic() >= deadline:
            raise serial.SerialTimeoutException(
                f'Incomplete AUDIO frame on {SERIAL_PORT}: received {len(data)}/{size} bytes; '
                f'no data for {idle_timeout:g}s. Check the connection and stop other readers; '
                'reconnect to restore framing.')
        else:
            await asyncio.sleep(0.01)
    return bytes(data)


async def process_audio_stt(raw_pcm_data, ser=None):
    ui_state.state = "THINKING (STT)"
    ui_state.stt_text = "Transcribing..."
    ui_state.llm_response = "..."
    update_ui()
    
    wav_io = io.BytesIO()
    with wave.open(wav_io, 'wb') as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(SAMPLE_RATE)
        wav_file.writeframes(raw_pcm_data)
    
    wav_io.seek(0)
    wav_io.name = "audio.wav"

    try:
        if STT_MODE == 'mac':
            text = await cancellable(mac_backends().mac_transcribe(raw_pcm_data, SAMPLE_RATE), ser, timeout=API_TIMEOUT)
        else:
            transcription = await cancellable(
                groq_client.audio.transcriptions.create(
                    file=(wav_io.name, wav_io.read()),
                    model=STT_MODEL,
                    language="cs"
                ),
                ser, timeout=API_TIMEOUT
            )
            text = transcription.text
        ui_state.stt_text = text
        print_message("USER", text, style="bold blue")
        update_ui()
        return text
    except asyncio.TimeoutError:
        ui_state.state = "ERROR"
        print_error("STT Error: API Timeout (Took more than 60s)")
        return None
    except (serial.SerialException, DeviceError):
        raise
    except Exception as e:
        ui_state.state = "ERROR"
        print_error(f"STT Error: {str(e)}")
        return None

async def get_llm_responses(text, ser):
    ui_state.state = "THINKING (LLM)"
    ui_state.llm_response = ""
    ui_state.llm_source = "SEARCHING..."
    ui_state.sources = []
    update_ui()
    context_docs = await cancellable(rag_retriever.ainvoke(text), ser)
    ui_state.sources = [doc.metadata['source'] for doc in context_docs if doc.metadata.get('source')]
    context_text = "\n\n".join(doc.page_content for doc in context_docs)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Kontext z dokumentů školy:\n{context_text}\n\nOtázka uživatele: {text}"},
    ]
    providers = ['claude'] if USE_CLAUDE_LLM else (['local', 'cloud'] if USE_LOCAL_LLM else ['cloud'])
    for provider in providers:
        response = None
        emitted = False
        sentence_buffer = ""
        full_response = ""
        try:
            if provider == 'claude':
                ui_state.llm_source = f"CLAUDE CLI ({LLM_MODEL_CLAUDE})"
                update_ui()
                response = mac_backends().claude_tokens(
                    SYSTEM_PROMPT + "\nOdpověď se čte nahlas: nepoužívej Markdown, odrážky, emoji ani URL.",
                    messages[1]["content"], LLM_MODEL_CLAUDE)
            elif provider == 'local':
                ui_state.llm_source = f"LOCAL ({LLM_MODEL_LOCAL})"
                update_ui()
                response = await cancellable(ollama_client.chat(
                    model=LLM_MODEL_LOCAL, messages=messages, stream=True), ser)
            else:
                if nvidia_client is None:
                    raise RuntimeError('Cloud fallback unavailable: configure NVIDIA_API_KEY or start local Ollama.')
                ui_state.llm_source = f"REMOTE ({LLM_MODEL_REMOTE})"
                update_ui()
                model_options = {}
                if LLM_MODEL_REMOTE == 'nvidia/nemotron-3.5-lightning-30b-a3b':
                    model_options['extra_body'] = {'chat_template_kwargs': {'enable_thinking': False}}
                response = await cancellable(nvidia_client.chat.completions.create(
                    model=LLM_MODEL_REMOTE, messages=messages,
                    temperature=0.7, max_tokens=250, stream=True, **model_options), ser)
            update_ui()
            iterator = response.__aiter__()
            while True:
                try:
                    chunk = await cancellable(anext(iterator), ser)
                except StopAsyncIteration:
                    break
                if provider == 'claude':
                    token = chunk
                elif provider == 'local':
                    token = chunk['message']['content']
                else:
                    token = chunk.choices[0].delta.content if chunk.choices else None
                if not token:
                    continue
                sentence_buffer += token
                full_response += token
                ui_state.llm_response = full_response
                update_ui()
                if any(punct in token for punct in ['.', '!', '?', '\n']):
                    sentence = sentence_buffer.strip()
                    if sentence:
                        emitted = True
                        yield sentence
                    sentence_buffer = ""
            if sentence_buffer.strip():
                emitted = True
                yield sentence_buffer.strip()
            print_message(f"AI ({provider.upper()})", full_response, style="bold green")
            return
        except DeviceError:
            raise
        except Exception:
            # Restarting after spoken output would repeat or contradict the answer.
            if provider != 'local' or emitted:
                raise
            console.print('[dim yellow]Local LLM unavailable; trying cloud fallback.[/]')
        finally:
            if response is not None:
                close = getattr(response, 'aclose', None) or getattr(response, 'close', None)
                if close is not None:
                    await close()


async def stream_tts_to_m5(ser, text):
    if ui_state.state == "IDLE": return False # Don't start TTS if cancelled
    ui_state.state = "SPEAKING (TTS)"
    update_ui()
    
    try:
        communicate = edge_tts.Communicate(text, VOICE)
        audio_data = b""
        audio_stream = communicate.stream()
        try:
            while True:
                try:
                    chunk = await cancellable(anext(audio_stream), ser)
                except StopAsyncIteration:
                    break
                if chunk['type'] == 'audio':
                    audio_data += chunk['data']
        finally:
            await audio_stream.aclose()
        
        if not audio_data:
            raise RuntimeError('TTS returned no audio.')

        ui_state.state = "SPEAKING (CONVERTING)"
        update_ui()

        process = await asyncio.create_subprocess_exec(
            'ffmpeg', '-y', '-i', 'pipe:0',
            '-af', FFMPEG_AF,
            '-f', 's16le', '-acodec', 'pcm_s16le',
            '-ar', str(SAMPLE_RATE), '-ac', '1', 'pipe:1',
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        
        try:
            stdout, stderr = await cancellable(process.communicate(input=audio_data), ser)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        
        if process.returncode != 0:
            raise RuntimeError(f"FFmpeg Error: {stderr.decode('utf-8', errors='ignore')}")
            
        ui_state.state = "SPEAKING (UPLOAD)"
        update_ui()

        total_size = len(stdout)
        if total_size <= 0 or total_size > MAX_AUDIO_BYTES or total_size % 2:
            raise ValueError('TTS audio exceeds the 30-second firmware buffer or has invalid PCM length.')
        if is_cancelled(ser):
            raise asyncio.CancelledError()
        write_all(ser, f"CMD:PLAY:{total_size}\n".encode('utf-8'))
        write_all(ser, stdout)
        ser.flush()
        
        ui_state.state = "SPEAKING"
        update_ui()

        start_wait = time.monotonic()
        while time.monotonic() - start_wait < ACK_TIMEOUT:
            if ser.in_waiting > 0:
                line = read_protocol_line(ser)
                check_device_error(line)
                if line == "ACK":
                    return True
                elif line == "CMD:CANCEL":
                    ui_state.state = "IDLE"
                    ui_state.stt_text = "CANCELLED"
                    update_ui()
                    raise asyncio.CancelledError()
            await asyncio.sleep(0.01)
            
        print_error("Timeout waiting for ACK from M5Stack")
        return False
            
    except (serial.SerialException, DeviceError):
        raise
    except Exception as e:
        ui_state.state = "ERROR"
        print_error(f"TTS Error: {str(e)}")
        return False

def ev3_voice_command(text):
    """Only accept explicit, complete commands; unknown speech never moves the robot."""
    normalized = unicodedata.normalize('NFKD', text.casefold())
    normalized = ''.join(c for c in normalized if not unicodedata.combining(c))
    normalized = ' '.join(''.join(c if c.isalnum() else ' ' for c in normalized).split())
    commands = {
        'FORWARD': {'dopredu', 'do predu', 'jed dopredu', 'jed do predu', 'jed vpred', 'vpred', 'jed rovne'},
        'BACK': {'dozadu', 'jed dozadu', 'couvej', 'couvni'},
        'LEFT': {'doleva', 'otoc se doleva', 'zatoc doleva'},
        'RIGHT': {'doprava', 'otoc se doprava', 'zatoc doprava'},
        'STOP': {'stop', 'stuj', 'zastav', 'zastav se'},
    }
    return next((command for command, phrases in commands.items() if normalized in phrases), None)


async def handle_audio(ser, size, ev3_mode=False):
    """Finish every conversation, including early failures and user cancellation."""
    frame_intact = True
    try:
        raw_audio = await read_audio(ser, size)
        text = await process_audio_stt(raw_audio, ser)
        if not text:
            # Tell the device why nothing will be spoken (shown as an on-screen notice).
            write_all(ser, b'CMD:MSG:NO_SPEECH\n' if text == '' else b'CMD:MSG:STT_FAILED\n')
            return
        if ev3_mode:
            command = ev3_voice_command(text)
            write_all(ser, f'CMD:EV3:{command}\n'.encode() if command else b'CMD:EV3_UNKNOWN\n')
            return
        sentences = get_llm_responses(text, ser)
        try:
            async for sentence in sentences:
                if is_cancelled(ser):
                    raise asyncio.CancelledError()
                if not await stream_tts_to_m5(ser, sentence):
                    break
        finally:
            await sentences.aclose()
    except asyncio.CancelledError:
        if ui_state.stt_text != 'CANCELLED':
            raise
        print_message('SYSTEM', 'Conversation cancelled by user.', style='bold yellow')
    except serial.SerialException:
        frame_intact = False
        raise
    except Exception as exc:
        ui_state.state = 'ERROR'
        print_error(f'Processing Error: {exc}')
        if not isinstance(exc, DeviceError):  # device-reported errors are already known there
            with suppress(serial.SerialException):
                write_all(ser, b'CMD:MSG:FAILED\n')
    finally:
        try:
            if frame_intact:
                write_all(ser, b'CMD:DONE\n')
                ser.flush()
        finally:
            ui_state.state = 'IDLE'
            update_ui()


async def main_loop():
    global live_ui
    console.print(Panel(Text('M5STACK AI VOICE ASSISTANT GATEWAY v2.0',
                            justify='center', style='bold yellow'), border_style='yellow'))
    ser = None
    try:
        with Live(get_status_renderable(), console=console, auto_refresh=False) as live:
            live_ui = live
            try:
                ser = open_serial_port()
                serial_line_buffer.clear()
                ser.reset_input_buffer()
                ser.reset_output_buffer()
                write_all(ser, b'CMD:DONE\n')
                ser.flush()
            except serial.SerialException as exc:
                if exclusive_port_conflict(exc):
                    raise RuntimeError(f'Serial port {SERIAL_PORT} is already exclusively used by another process.') from exc
                print_error(f'Could not open serial port {SERIAL_PORT}: {exc}')
                return False
            last_ping = 0.0
            while True:
                try:
                    # Idle keep-alive: lets the device show "server unavailable" when we are
                    # gone, and makes a dead TCP link fail fast (write error -> reconnect).
                    if time.monotonic() - last_ping > PING_INTERVAL:
                        last_ping = time.monotonic()
                        write_all(ser, b'PING\n')
                    line = read_protocol_line(ser)
                    if line == 'CMD:RECORD':
                        ui_state.state = 'LISTENING'
                        ui_state.stt_text = '...'
                        ui_state.llm_response = '...'
                        update_ui()
                    elif line == 'CMD:CANCEL':
                        ui_state.state = 'IDLE'
                        ui_state.stt_text = 'CANCELLED'
                        update_ui()
                    elif line is not None and line.startswith('AUDIO:'):
                        try:
                            audio_header = line.split(':')
                            ev3_mode = len(audio_header) == 3 and audio_header[1] == 'EV3'
                            if len(audio_header) != (3 if ev3_mode else 2):
                                raise ValueError('Invalid AUDIO header')
                            size = int(audio_header[-1])
                        except ValueError as exc:
                            raise serial.SerialException('Invalid AUDIO header; resetting connection.') from exc
                        await handle_audio(ser, size, ev3_mode)
                    elif line is not None and line.startswith('CMD:ERROR:'):
                        try:
                            check_device_error(line)
                        except DeviceError as device_exc:
                            ui_state.state = 'ERROR'
                            print_error(str(device_exc))
                    await asyncio.sleep(0.01)
                except (serial.SerialException, ValueError) as exc:
                    ui_state.state = 'ERROR'
                    print_error(f'Serial connection/framing error: {exc}')
                    ser.close()
                    serial_line_buffer.clear()
                    while not ser.is_open:
                        await asyncio.sleep(2)
                        try:
                            ser.open()
                            ser.reset_input_buffer()
                            ser.reset_output_buffer()
                            # Recover THINKING after a host-side interruption.
                            write_all(ser, b'CMD:DONE\n')
                            ser.flush()
                            ui_state.state = 'IDLE'
                            print_message('SYSTEM', 'Connection restored.', style='bold green')
                        except serial.SerialException as reconnect_exc:
                            ser.close()
                            if exclusive_port_conflict(reconnect_exc):
                                raise RuntimeError(
                                    f'Serial port {SERIAL_PORT} is now exclusively used by another process; '
                                    'automatic reconnect stopped.') from reconnect_exc
    finally:
        if ser is not None and ser.is_open:
            ser.close()
        live_ui = None


async def close_services():
    for client in (groq_client, nvidia_client, ollama_client):
        close = getattr(client, 'close', None)
        if close is not None:
            await close()


def main():
    async def run():
        configure()
        with serial_port_lock(SERIAL_PORT):
            try:
                initialize_services(load_config=False)
                return await main_loop()
            finally:
                await close_services()
    try:
        return 0 if asyncio.run(run()) is not False else 1
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print_error(f'Startup failed: {exc}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
