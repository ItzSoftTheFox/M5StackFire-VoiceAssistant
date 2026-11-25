"""Key-less macOS backends for the gateway (STT_MODE=mac, LLM_MODE=claude).

- mac_transcribe: Apple SFSpeechRecognizer via mac_demo/MacSTT.app (on-device).
- claude_tokens:  streamed text from the local Claude Code CLI (`claude -p`).
"""
import asyncio
import json
import shutil
import tempfile
import wave
from pathlib import Path

STT_APP = Path(__file__).resolve().parent.parent / 'mac_demo' / 'MacSTT.app'
DEBUG_DIR = Path(__file__).resolve().parent  # last_stt_*.wav (gitignored *.wav)


async def mac_transcribe(pcm, sample_rate=16000, locale='cs-CZ'):
    """Transcribe mono s16le PCM; returns '' when no speech was detected."""
    if not STT_APP.exists():
        raise RuntimeError(f'{STT_APP} missing; run mac_demo/build.sh')
    with tempfile.TemporaryDirectory() as tmp:
        wav_path, out_path = Path(tmp) / 'audio.wav', Path(tmp) / 'out.txt'
        raw_path = Path(tmp) / 'raw.wav'
        with wave.open(str(raw_path), 'wb') as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(pcm)
        shutil.copyfile(raw_path, DEBUG_DIR / 'last_stt_raw.wav')
        # The M5 ADC mic is quiet, has DC offset and hiss: clean + normalise for Apple STT.
        ffmpeg = await asyncio.create_subprocess_exec(
            'ffmpeg', '-loglevel', 'error', '-y', '-i', str(raw_path),
            '-af', 'highpass=f=120,lowpass=f=6000,afftdn=nf=-25,dynaudnorm=p=0.9:m=30',
            '-ar', str(sample_rate), '-ac', '1', '-sample_fmt', 's16', str(wav_path))
        if await ffmpeg.wait() != 0:
            shutil.copyfile(raw_path, wav_path)
        shutil.copyfile(wav_path, DEBUG_DIR / 'last_stt_clean.wav')
        # `open` gives MacSTT its own TCC identity (Speech Recognition permission).
        proc = await asyncio.create_subprocess_exec(
            'open', '-W', '-n', '-g', str(STT_APP), '--args',
            '--out', str(out_path), '--file', str(wav_path), '--locale', locale)
        await proc.wait()
        result = out_path.read_text(encoding='utf-8').strip() if out_path.exists() else ''
    if result.startswith('ERROR:'):
        raise RuntimeError(result[6:].strip())
    return result


async def claude_tokens(system_prompt, user_prompt, model='haiku'):
    """Yield text deltas from `claude -p`; the process is killed if the consumer stops early."""
    cmd = [
        'claude', '-p', user_prompt, '--model', model, '--system-prompt', system_prompt,
        '--tools', '', '--strict-mcp-config', '--disable-slash-commands',
        '--setting-sources', '', '--no-session-persistence',
        '--output-format', 'stream-json', '--verbose', '--include-partial-messages',
    ]
    with tempfile.TemporaryDirectory() as cwd:  # neutral cwd: no project CLAUDE.md
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=cwd, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, limit=1 << 22)
        emitted = False
        try:
            async for raw in proc.stdout:
                try:
                    event = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if event.get('type') == 'stream_event':
                    delta = event['event'].get('delta', {})
                    if delta.get('type') == 'text_delta' and delta.get('text'):
                        emitted = True
                        yield delta['text']
                elif event.get('type') == 'result' and event.get('is_error'):
                    raise RuntimeError(f"claude CLI error: {event.get('result')}")
            await proc.wait()
            if proc.returncode != 0 and not emitted:
                err = (await proc.stderr.read()).decode(errors='replace').strip()
                raise RuntimeError(f'claude CLI exited {proc.returncode}: {err[:300]}')
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
