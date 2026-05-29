import serial
import wave
import io
import os
import asyncio
import edge_tts
import subprocess
import time
from groq import Groq
from openai import OpenAI
from dotenv import load_dotenv

from rich.console import Console
from rich.panel import Panel
from rich.live import Live
from rich.layout import Layout
from rich.table import Table
from rich.text import Text
from rich.status import Status
from rich.columns import Columns
from datetime import datetime

from rag_engine import initialize_rag

load_dotenv()

# === CUSTOMIZABLE SETTINGS ===
SERIAL_PORT = os.getenv('SERIAL_PORT', '/dev/ttyACM0')
BAUD_RATE = 921600
STT_MODEL = "whisper-large-v3"
LLM_MODEL = "meta/llama-3.3-70b-instruct"
VOICE = "cs-CZ-AntoninNeural"
SYSTEM_PROMPT = """Jsi přátelský hlasový asistent v M5Stacku pro školu EDUCAnet Brno. 
Odpovídej stručně a jasně česky. 
Pokud ti je poskytnut kontext z dokumentů, použij ho k přesné odpovědi. 
Pokud neznáš odpověď z kontextu, odpověz podle svých znalostí, ale upozorni na to."""
SAMPLE_RATE = 16000
# ========================================================

# Initialize RAG
rag_retriever = initialize_rag()

# UI Setup
console = Console()
history = []
live_ui = None  # Global reference for real-time updates

def create_layout() -> Layout:
    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="main"),
        Layout(name="footer", size=3)
    )
    layout["main"].split_row(
        Layout(name="status_panel", ratio=1),
        Layout(name="history_panel", ratio=2)
    )
    return layout

class UIState:
    def __init__(self):
        self.state = "IDLE"
        self.stt_text = "..."
        self.llm_response = "..."
        self.sources = []
        self.last_sync = "Never"
        self.error = None

ui_state = UIState()

def get_status_renderable():
    state_colors = {
        "IDLE": "white",
        "LISTENING": "bold red",
        "THINKING (STT)": "bold cyan",
        "THINKING (LLM)": "bold cyan",
        "SPEAKING (TTS)": "bold green",
        "SPEAKING (UPLOAD)": "bold green",
        "ERROR": "bold red"
    }
    color = state_colors.get(ui_state.state, "white")
    
    table = Table.grid(expand=True)
    table.add_column()
    
    # State & Connection
    table.add_row(Panel(Text(ui_state.state, justify="center", style=color), title="System Status", border_style=color))
    
    # Live Report Panel
    report_table = Table.grid(expand=True)
    report_table.add_column(style="dim", width=12)
    report_table.add_column()
    report_table.add_row("User Said:", f"[bold blue]{ui_state.stt_text}[/]")
    report_table.add_row("AI Response:", f"[bold green]{ui_state.llm_response}[/]")
    
    if ui_state.sources:
        source_text = ", ".join([os.path.basename(s) for s in list(set(ui_state.sources))])
        report_table.add_row("Sources:", f"[dim italic yellow]{source_text}[/]")

    table.add_row(Panel(report_table, title="Real-time Report", border_style="yellow"))

    table.add_row(Panel(f"[bold cyan]Port:[/][white] {SERIAL_PORT} [dim]({BAUD_RATE})[/]\n[bold cyan]Last Sync:[/] {ui_state.last_sync}", title="Telemetry"))
    
    if ui_state.error:
        table.add_row(Panel(f"[bold red]{ui_state.error}", title="System Error", border_style="red"))
        
    return table

def get_history_renderable():
    table = Table(show_header=True, header_style="bold magenta", expand=True, box=None)
    table.add_column("Time", style="dim", width=10)
    table.add_column("Source", width=10)
    table.add_column("Message")
    
    # Show last 8 messages
    for msg in history[-8:]:
        table.add_row(msg['time'], msg['source'], msg['text'])
    
    return Panel(table, title="Conversation Logs", border_style="magenta")

def update_ui():
    if live_ui:
        layout = create_layout()
        layout["header"].update(Panel(Text("M5STACK AI VOICE ASSISTANT GATEWAY v2.0", justify="center", style="bold yellow"), border_style="yellow"))
        layout["footer"].update(Panel(Text("Active Connection established • Monitoring Serial Data", justify="center", style="dim"), border_style="dim"))
        layout["status_panel"].update(get_status_renderable())
        layout["history_panel"].update(get_history_renderable())
        live_ui.update(layout)
        live_ui.refresh()

def add_to_history(source, text):
    now = datetime.now().strftime("%H:%M:%S")
    history.append({"time": now, "source": source, "text": text})
    ui_state.last_sync = now
    update_ui()

# Clients
groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
nvidia_client = OpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=os.getenv("NVIDIA_API_KEY")
)

def is_cancelled(ser):
    """Checks if a CANCEL command is waiting in the serial buffer."""
    if ser.in_waiting > 0:
        line = ser.readline().decode('utf-8', errors='ignore').strip()
        if line == "CMD:CANCEL":
            ui_state.state = "IDLE"
            ui_state.stt_text = "CANCELLED"
            update_ui()
            return True
    return False

def process_audio_stt(raw_pcm_data):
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
        transcription = groq_client.audio.transcriptions.create(
            file=(wav_io.name, wav_io.read()),
            model=STT_MODEL,
            language="cs"
        )
        ui_state.stt_text = transcription.text
        add_to_history("[bold blue]USER[/]", transcription.text)
        update_ui()
        return transcription.text
    except Exception as e:
        ui_state.error = f"STT Error: {str(e)}"
        update_ui()
        return None

async def get_llm_responses(text):
    """Streams tokens and yields sentences. One-by-one flow."""
    ui_state.state = "THINKING (LLM)"
    ui_state.llm_response = ""
    ui_state.sources = []
    update_ui()
    
    context_docs = rag_retriever.invoke(text)
    ui_state.sources = [doc.metadata.get('source') for doc in context_docs if doc.metadata.get('source')]
    context_text = "\n\n".join([doc.page_content for doc in context_docs])
    update_ui()
    
    prompt = f"Kontext z dokumentů školy:\n{context_text}\n\nOtázka uživatele: {text}"
    
    sentence_buffer = ""
    full_response = ""
    
    try:
        response = nvidia_client.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt}
            ],
            temperature=0.7,
            max_tokens=250,
            stream=True
        )

        for chunk in response:
            if chunk.choices[0].delta.content:
                token = chunk.choices[0].delta.content
                sentence_buffer += token
                full_response += token
                ui_state.llm_response = full_response
                update_ui()
                
                # Check for sentence enders
                if any(punct in token for punct in [".", "!", "?", "\n"]):
                    sentence = sentence_buffer.strip()
                    if sentence:
                        yield sentence
                        sentence_buffer = ""
        
        if sentence_buffer.strip():
            yield sentence_buffer.strip()
            
        add_to_history("[bold green]AI[/]", full_response)
    except Exception as e:
        ui_state.error = f"LLM Error: {str(e)}"
        update_ui()
        yield "Omlouvám se, došlo k chybě."

async def stream_tts_to_m5(ser, text):
    """Generates audio for a single sentence and uploads it to M5."""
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
            '-af', 'loudnorm=I=-16:TP=-1.5:LRA=11',
            '-f', 's16le', '-acodec', 'pcm_s16le',
            '-ar', str(SAMPLE_RATE), '-ac', '1', 'pipe:1',
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        
        stdout, stderr = await process.communicate(input=audio_data)
        
        if process.returncode != 0:
            return
            
        ui_state.state = "SPEAKING (UPLOAD)"
        update_ui()

        # Send to M5
        total_size = len(stdout)
        ser.write(f"CMD:PLAY:{total_size}\n".encode('utf-8'))
        ser.write(stdout)
        ser.flush()
        
        ui_state.state = "SPEAKING"
        update_ui()
            
    except Exception as e:
        ui_state.error = f"TTS Error: {str(e)}"
        update_ui()

async def main_loop():
    global live_ui
    with Live(auto_refresh=False) as live:
        live_ui = live
        try:
            ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=2)
            ser.reset_input_buffer()
            ser.reset_output_buffer()
            ui_state.error = None
            update_ui()
        except Exception as e:
            ui_state.state = "ERROR"
            ui_state.error = f"Could not open port: {e}"
            update_ui()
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
                    
                    elif line.startswith("AUDIO:"):
                        try:
                            bytes_to_read = int(line.split(":")[1])
                            
                            raw_audio = b''
                            last_chunk_time = time.time()
                            while len(raw_audio) < bytes_to_read:
                                chunk = ser.read(min(bytes_to_read - len(raw_audio), 4096))
                                if not chunk:
                                    if time.time() - last_chunk_time > 5:
                                        ui_state.error = "Audio Read Timeout"
                                        update_ui()
                                        break
                                    continue
                                raw_audio += chunk
                                last_chunk_time = time.time()
                            
                            if len(raw_audio) < bytes_to_read:
                                continue

                            # Step 1: Transcription
                            text = process_audio_stt(raw_audio)
                            if not text or is_cancelled(ser): 
                                ui_state.state = "IDLE"
                                update_ui()
                                continue
                            
                            # Step 2 & 3: Stable Sequential Sentence Processing
                            async for sentence in get_llm_responses(text):
                                if is_cancelled(ser): break
                                await stream_tts_to_m5(ser, sentence)
                            
                            ui_state.state = "IDLE"
                            update_ui()

                        except Exception as e:
                            ui_state.error = f"Processing Error: {e}"
                            update_ui()
                
                await asyncio.sleep(0.01)
            except serial.SerialException as e:
                ui_state.state = "ERROR"
                ui_state.error = f"Connection Lost: {e}"
                update_ui()
                await asyncio.sleep(2)
                try:
                    ser.close()
                    ser.open()
                    ui_state.error = None
                    update_ui()
                except:
                    pass

if __name__ == "__main__":
    asyncio.run(main_loop())
