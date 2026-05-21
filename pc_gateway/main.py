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

load_dotenv()

# === CUSTOMIZABLE SETTINGS ===

SERIAL_PORT = os.getenv('SERIAL_PORT', '/dev/ttyACM0') # Use the SERIAL_PORT as a main, the '/dev/ttyACM0' is used as a default
BAUD_RATE = 921600

STT_MODEL = "whisper-large-v3" # This doesn't need a change, if you will use Groq(Whisper)
LLM_MODEL = "meta/llama-3.3-70b-instruct" # U can choose any llm that NVIDIA has
VOICE = "cs-CZ-AntoninNeural" # Lanquage of STT
SYSTEM_PROMPT = "Jsi přátelský hlasový asistent v M5Stacku. Odpovídej stručně a jasně česky." # There you can change the Behavior of the LLM model
SAMPLE_RATE = 16000 # A 16,000 Hz sample rate is the industry standard for VoIP (Voice over IP) and voice AI applications like Whisper

# ========================================================

# Clients
groq_client = Groq(api_key=os.getenv("GROQ_API_KEY"))
nvidia_client = OpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=os.getenv("NVIDIA_API_KEY")
)

def process_audio_stt(raw_pcm_data):
    """Transcribes audio using Groq Whisper."""
    print("--- STT START ---")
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
        print(f"[VY]: {transcription.text}")
        return transcription.text
    except Exception as e:
        print(f"Chyba při přepisu (Groq): {e}")
        return None

def get_llm_response(text):
    """Gets response from NVIDIA NIM."""
    print(f"--- LLM START ({LLM_MODEL}) ---")
    try:
        response = nvidia_client.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": text}
            ],
            temperature=0.7,
            max_tokens=150
        )
        answer = response.choices[0].message.content
        print(f"[AI]: {answer}")
        return answer
    except Exception as e:
        print(f"Chyba LLM: {e}")
        return "Omlouvám se, došlo k chybě při komunikaci s mozkem."

async def generate_tts_pcm(text):
    """Generates TTS using edge-tts and converts to raw PCM using FFmpeg with MASSIVE normalization and boost."""
    print(f"--- TTS START ({VOICE}) ---")
    try:
        communicate = edge_tts.Communicate(text, VOICE)
        mp3_data = io.BytesIO()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                mp3_data.write(chunk["data"])
        
        mp3_bytes = mp3_data.getvalue()
        if not mp3_bytes:
            print("Chyba: Žádná data z TTS.")
            return None

        command = [
            'ffmpeg', '-y', '-i', 'pipe:0', 
            '-af', 'volume=20dB,loudnorm=I=-16:TP=-1.5:LRA=11', 
            '-f', 's16le', '-acodec', 'pcm_s16le',
            '-ar', str(SAMPLE_RATE), '-ac', '1', 'pipe:1'
        ]
        
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        pcm_data, err = process.communicate(input=mp3_bytes)
        
        if process.returncode != 0:
            print(f"Chyba FFmpeg: {err.decode()}")
            return None
            
        print(f"TTS Hotovo: {len(pcm_data)} bytů PCM (zesíleno).")
        return pcm_data
    except Exception as e:
        print(f"Chyba při TTS: {e}")
        return None

def send_to_m5(ser, pcm_data):
    """Sends audio data back to M5Stack in chunks."""
    if not pcm_data:
        return
    
    print(f"--- ODESÍLÁNÍ DO M5 ({len(pcm_data)} bytů) ---")
    header = f"CMD:PLAY:{len(pcm_data)}\n".encode('utf-8')
    ser.write(header)
    
    # Send in chunks to avoid overwhelming the serial buffer
    chunk_size = 1024
    for i in range(0, len(pcm_data), chunk_size):
        ser.write(pcm_data[i:i+chunk_size])
        time.sleep(0.001) # Tiny delay for stability
    
    ser.flush()
    print("Odesláno.")

async def main_loop():
    print(f"Otevírám port {SERIAL_PORT}...")
    try:
        ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=2)
        ser.reset_input_buffer()
        ser.reset_output_buffer()
    except Exception as e:
        print(f"Nelze otevřít port! Detail: {e}")
        return

    print("Gateway běží. Zmáčkni 'A' na M5Stacku...")
    
    while True:
        try:
            if ser.in_waiting > 0:
                line = ser.readline().decode('utf-8', errors='ignore').strip()
                
                if line == "CMD:RECORD":
                    print("\n[M5]: Začínám nahrávat...")
                
                elif line.startswith("AUDIO:"):
                    try:
                        bytes_to_read = int(line.split(":")[1])
                        print(f"[M5]: Posílám audio ({bytes_to_read} bytů)...")
                        
                        raw_audio = b''
                        start_time = time.time()
                        while len(raw_audio) < bytes_to_read:
                            chunk = ser.read(min(bytes_to_read - len(raw_audio), 4096))
                            if not chunk:
                                if time.time() - start_time > 5:
                                    print("Chyba: Timeout při čtení audia!")
                                    break
                                continue
                            raw_audio += chunk
                        
                        if len(raw_audio) < bytes_to_read:
                            print(f"Chyba: Přijato pouze {len(raw_audio)} z {bytes_to_read} bytů.")
                            continue

                        text = process_audio_stt(raw_audio)
                        if text:
                            answer = get_llm_response(text)
                            pcm_response = await generate_tts_pcm(answer)
                            if pcm_response:
                                send_to_m5(ser, pcm_response)
                        
                        print("\n--- HOTOVO. Čekám na další povel. ---")

                    except Exception as e:
                        print(f"Chyba zpracování: {e}")
            
            await asyncio.sleep(0.01)
        except serial.SerialException as e:
            print(f"Chyba spojení: {e}")
            await asyncio.sleep(2)
            try:
                ser.close()
                ser.open()
            except:
                pass

if __name__ == "__main__":
    asyncio.run(main_loop())
