import serial
import wave
import io
import os

# Disable Hugging Face online checks to speed up startup
os.environ['TRANSFORMERS_OFFLINE'] = '1'
os.environ['HF_HUB_OFFLINE'] = '1'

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

from rag_engine import initialize_rag

load_dotenv()

SERIAL_PORT = os.getenv('SERIAL_PORT', '/dev/ttyACM0')
BAUD_RATE = 921600
STT_MODEL = "whisper-large-v3"
LLM_MODEL_REMOTE = "meta/llama-3.3-70b-instruct"
LLM_MODEL_LOCAL = "qwen3:8b" # Upgraded to 8B for better Czech grammar
VOICE = "cs-CZ-AntoninNeural"
SYSTEM_PROMPT = """Jsi přátelský hlasový asistent v M5Stacku pro školu EDUCAnet Brno. 
Odpovídej stručně a jasně česky. 
Pokud ti je poskytnut kontext z dokumentů, použij ho k přesné odpovědi. 
Pokud neznáš odpověď z kontextu, odpověz podle svých znalostí, ale upozorni na to."""
SAMPLE_RATE = 16000

# === LLM STRATEGY ===
# True = Try local Ollama first, fallback to NVIDIA if it fails or is slow
# False = Always use NVIDIA
USE_LOCAL_LLM = True
# =====================

# === AUDIO EQUALIZER SETTINGS ===
# You can change these values to tune the sound quality.
EQ_BASS_GAIN = 4.0      # Boost bass (+dB)
EQ_MID_GAIN = -2.0      # Cut mids slightly to reduce "tinny" sound (-dB)
EQ_TREBLE_GAIN = 2.0    # Boost treble for clarity (+dB)

# FFmpeg audio filter chain with Equalizer
FFMPEG_AF = f'loudnorm=I=-16:TP=-1.5:LRA=11,bass=g={EQ_BASS_GAIN},equalizer=f=1000:width_type=h:width=200:g={EQ_MID_GAIN},treble=g={EQ_TREBLE_GAIN}'
# ================================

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
    table.add_row(f"[bold cyan]Port:[/][white] {SERIAL_PORT} [dim]({BAUD_RATE})[/]  •  [bold cyan]Last Sync:[/] {ui_state.last_sync}")
        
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

groq_client = AsyncGroq(api_key=os.getenv("GROQ_API_KEY"))
nvidia_client = AsyncOpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=os.getenv("NVIDIA_API_KEY")
)
ollama_client = OllamaClient()

def is_cancelled(ser):
    if ser.in_waiting > 0:
        line = ser.readline().decode('utf-8', errors='ignore').strip()
        if line == "CMD:CANCEL":
            ui_state.state = "IDLE"
            ui_state.stt_text = "CANCELLED"
            update_ui()
            return True
    return False

async def process_audio_stt(raw_pcm_data):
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
        transcription = await asyncio.wait_for(
            groq_client.audio.transcriptions.create(
                file=(wav_io.name, wav_io.read()),
                model=STT_MODEL,
                language="cs"
            ),
            timeout=60.0
        )
        ui_state.stt_text = transcription.text
        print_message("USER", transcription.text, style="bold blue")
        update_ui()
        return transcription.text
    except asyncio.TimeoutError:
        ui_state.state = "ERROR"
        print_error("STT Error: API Timeout (Took more than 60s)")
        return None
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
    
    context_docs = await rag_retriever.ainvoke(text)
    if ui_state.state == "IDLE": return # Check if cancelled during RAG search
    
    ui_state.sources = [doc.metadata.get('source') for doc in context_docs if doc.metadata.get('source')]
    context_text = "\n\n".join([doc.page_content for doc in context_docs])
    update_ui()
    
    prompt = f"Kontext z dokumentů školy:\n{context_text}\n\nOtázka uživatele: {text}"
    sentence_buffer = ""
    full_response = ""
    
    # Dual LLM Logic
    using_fallback = False
    
    if USE_LOCAL_LLM:
        try:
            ui_state.llm_source = f"LOCAL ({LLM_MODEL_LOCAL})"
            update_ui()
            
            response = await asyncio.wait_for(
                ollama_client.chat(
                    model=LLM_MODEL_LOCAL,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ],
                    stream=True
                ),
                timeout=60.0 # Increased timeout for local model
            )

            async for chunk in response:
                if is_cancelled(ser) or ui_state.state == "IDLE": raise asyncio.CancelledError()
                token = chunk['message']['content']
                if token:
                    sentence_buffer += token
                    full_response += token
                    ui_state.llm_response = full_response
                    update_ui()
                    
                    if any(punct in token for punct in [".", "!", "?", "\n"]):
                        sentence = sentence_buffer.strip()
                        if sentence:
                            yield sentence
                            sentence_buffer = ""
            
            if sentence_buffer.strip(): yield sentence_buffer.strip()
            print_message("AI (LOCAL)", full_response, style="bold green")
            return # Local was successful
            
        except (Exception, asyncio.TimeoutError) as e:
            console.print(f"[dim yellow]Local LLM failed or timed out, falling back to Remote... ({e})[/]")
            using_fallback = True

    # Remote Fallback (NVIDIA)
    if not USE_LOCAL_LLM or using_fallback:
        ui_state.llm_source = f"REMOTE ({LLM_MODEL_REMOTE})"
        update_ui()
        
        try:
            response = await asyncio.wait_for(
                nvidia_client.chat.completions.create(
                    model=LLM_MODEL_REMOTE,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt}
                    ],
                    temperature=0.7,
                    max_tokens=250,
                    stream=True
                ),
                timeout=60.0
            )

            async for chunk in response:
                if is_cancelled(ser) or ui_state.state == "IDLE": raise asyncio.CancelledError()
                if chunk.choices[0].delta.content:
                    token = chunk.choices[0].delta.content
                    sentence_buffer += token
                    full_response += token
                    ui_state.llm_response = full_response
                    update_ui()
                    
                    if any(punct in token for punct in [".", "!", "?", "\n"]):
                        sentence = sentence_buffer.strip()
                        if sentence:
                            yield sentence
                            sentence_buffer = ""
            
            if sentence_buffer.strip(): yield sentence_buffer.strip()
            print_message("AI (REMOTE)", full_response, style="bold green")
            
        except asyncio.TimeoutError:
            ui_state.state = "ERROR"
            print_error("LLM Error: API Timeout (Took more than 60s)")
            yield "Omlouvám se, ale spojení se serverem vypršelo."
        except asyncio.CancelledError: pass
        except Exception as e:
            ui_state.state = "ERROR"
            print_error(f"LLM Error: {str(e)}")
            yield "Omlouvám se, došlo k chybě."

async def stream_tts_to_m5(ser, text):
    if ui_state.state == "IDLE": return False # Don't start TTS if cancelled
    ui_state.state = "SPEAKING (TTS)"
    update_ui()
    
    try:
        communicate = edge_tts.Communicate(text, VOICE)
        audio_data = b""
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                audio_data += chunk["data"]
        
        if not audio_data:
            return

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
        
        stdout, stderr = await process.communicate(input=audio_data)
        
        if process.returncode != 0:
            print_error(f"FFmpeg Error: {stderr.decode('utf-8', errors='ignore')}")
            return
            
        ui_state.state = "SPEAKING (UPLOAD)"
        update_ui()

        total_size = len(stdout)
        ser.write(f"CMD:PLAY:{total_size}\n".encode('utf-8'))
        ser.write(stdout)
        ser.flush()
        
        ui_state.state = "SPEAKING"
        update_ui()

        start_wait = time.time()
        while time.time() - start_wait < 30:
            if ser.in_waiting > 0:
                line = ser.readline().decode('utf-8', errors='ignore').strip()
                if line == "ACK":
                    return True
                elif line == "CMD:CANCEL":
                    ui_state.state = "IDLE"
                    ui_state.stt_text = "CANCELLED"
                    update_ui()
                    print_message("SYSTEM", "Conversation cancelled by user.", style="bold yellow")
                    return False
            await asyncio.sleep(0.01)
            
        print_error("Timeout waiting for ACK from M5Stack")
        return False
            
    except Exception as e:
        ui_state.state = "ERROR"
        print_error(f"TTS Error: {str(e)}")
        return False

async def main_loop():
    global live_ui
    
    console.print(Panel(Text("M5STACK AI VOICE ASSISTANT GATEWAY v2.0", justify="center", style="bold yellow"), border_style="yellow"))
    console.print(Text("Starting...", style="dim"))
    
    with Live(get_status_renderable(), console=console, auto_refresh=False) as live:
        live_ui = live
        try:
            ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=2)
            ser.reset_input_buffer()
            ser.reset_output_buffer()
            update_ui()
        except Exception as e:
            ui_state.state = "ERROR"
            print_error(f"Could not open port: {e}")
            return

        while True:
            try:
                if ser.in_waiting > 0:
                    line = ser.readline().decode('utf-8', errors='ignore').strip()
                    
                    if line == "CMD:RECORD":
                        ui_state.state = "LISTENING"
                        ui_state.stt_text = "..."
                        ui_state.llm_response = "..."
                        update_ui()
                    elif line == "CMD:CANCEL":
                        ui_state.state = "IDLE"
                        ui_state.stt_text = "CANCELLED"
                        ui_state.llm_response = "..."
                        update_ui()
                        print_message("SYSTEM", "Conversation cancelled by user.", style="bold yellow")
                    elif line.startswith("AUDIO:"):
                        try:
                            bytes_to_read = int(line.split(":")[1])
                            raw_audio = b''
                            last_chunk_time = time.time()
                            while len(raw_audio) < bytes_to_read:
                                chunk = ser.read(min(bytes_to_read - len(raw_audio), 4096))
                                if not chunk:
                                    if time.time() - last_chunk_time > 5:
                                        ui_state.state = "ERROR"
                                        print_error("Audio Read Timeout")
                                        break
                                    continue
                                raw_audio += chunk
                                last_chunk_time = time.time()
                            
                            if len(raw_audio) < bytes_to_read:
                                continue

                            text = await process_audio_stt(raw_audio)
                            if not text or is_cancelled(ser): 
                                ui_state.state = "IDLE"
                                update_ui()
                                continue
                            
                            async for sentence in get_llm_responses(text, ser):
                                if is_cancelled(ser): break
                                success = await stream_tts_to_m5(ser, sentence)
                                if success is False:
                                    break
                            
                            if not is_cancelled(ser):
                                ser.write("CMD:DONE\n".encode('utf-8'))
                                ser.flush()
                            
                            if ui_state.state != "IDLE":
                                ui_state.state = "IDLE"
                                update_ui()

                        except Exception as e:
                            ui_state.state = "ERROR"
                            print_error(f"Processing Error: {e}")
                
                await asyncio.sleep(0.01)
            except serial.SerialException as e:
                ui_state.state = "ERROR"
                print_error(f"Connection Lost: {e}")
                await asyncio.sleep(2)
                try:
                    ser.close()
                    ser.open()
                    ui_state.state = "IDLE"
                    print_message("SYSTEM", "Connection Restored", style="bold green")
                except:
                    pass

if __name__ == "__main__":
    asyncio.run(main_loop())
