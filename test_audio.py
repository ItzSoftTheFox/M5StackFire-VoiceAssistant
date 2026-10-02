"""Smoke-test actual FFmpeg PCM conversion using a synthetic tone; no device/API."""

import array
import io
import math
import subprocess
import sys
import wave


def main():
    from pc_gateway.main import FFMPEG_AF, SAMPLE_RATE

    samples = array.array('h', (
        int(3000 * math.sin(2 * math.pi * 440 * index / SAMPLE_RATE))
        for index in range(SAMPLE_RATE)
    ))
    if sys.byteorder != 'little':
        samples.byteswap()
    wav_data = io.BytesIO()
    with wave.open(wav_data, 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(SAMPLE_RATE)
        audio.writeframes(samples.tobytes())
    result = subprocess.run(
        ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', 'pipe:0',
         '-af', FFMPEG_AF, '-f', 's16le', '-acodec', 'pcm_s16le',
         '-ar', str(SAMPLE_RATE), '-ac', '1', 'pipe:1'],
        input=wav_data.getvalue(), capture_output=True, timeout=30, check=True,
    )
    if len(result.stdout) != SAMPLE_RATE * 2 or not any(result.stdout):
        raise RuntimeError('Unexpected length or silent PCM output from FFmpeg.')
    print(f'FFmpeg OK: 1 s, mono PCM s16le, {SAMPLE_RATE} Hz, {len(result.stdout)} bytes.')
    print('Synthetic audio only; microphone, speaker and live TTS were not tested.')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ImportError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'Audio check failed: {exc}', file=sys.stderr)
        raise SystemExit(1)
