#!/usr/bin/env python3
"""Dev CLI: streams a WAV file over the WS protocol at realistic pacing and
prints partial/final transcript events as they arrive.

Validates the full backend concurrency path (main.py / ws_handler.py /
transcribe_stream.py) without needing a browser or the frontend's audio
pipeline. Requires the `websockets` package (already a transitive dependency
of the backend's uv environment).

Usage:
    uv run --project backend python scripts/stream_wav_to_local_ws.py path/to/audio.wav
    uv run --project backend python scripts/stream_wav_to_local_ws.py path/to/audio.wav --url ws://localhost:8000/ws
"""

import argparse
import asyncio
import json
import sys
import wave

import websockets

CHUNK_MS = 100


def read_pcm_chunks(path: str, chunk_ms: int) -> tuple[list[bytes], int]:
    with wave.open(path, "rb") as wav_file:
        sample_rate = wav_file.getframerate()
        if wav_file.getnchannels() != 1 or wav_file.getsampwidth() != 2:
            raise ValueError("WAV must be mono, 16-bit PCM (use ffmpeg to convert if needed)")
        if sample_rate not in (8000, 16000):
            raise ValueError(f"WAV sample rate must be 8000 or 16000 Hz, got {sample_rate}")
        frames_per_chunk = int(sample_rate * chunk_ms / 1000)
        chunks = []
        while data := wav_file.readframes(frames_per_chunk):
            chunks.append(data)
        return chunks, sample_rate


async def stream(url: str, wav_path: str, language_code: str) -> None:
    chunks, sample_rate = read_pcm_chunks(wav_path, CHUNK_MS)
    print(f"loaded {len(chunks)} chunks from {wav_path} ({sample_rate} Hz)", file=sys.stderr)

    async with websockets.connect(url) as ws:
        await ws.send(json.dumps({"type": "start", "sampleRate": sample_rate, "languageCode": language_code}))

        async def send_audio() -> None:
            for chunk in chunks:
                await ws.send(chunk)
                await asyncio.sleep(CHUNK_MS / 1000)  # realtime pacing, not as-fast-as-possible
            await ws.send(json.dumps({"type": "stop"}))
            print("-- finished sending audio, sent stop --", file=sys.stderr)

        async def receive_events() -> None:
            try:
                async for message in ws:
                    print(message)
            except websockets.exceptions.ConnectionClosed as exc:
                print(f"-- connection closed: {exc} --", file=sys.stderr)

        send_task = asyncio.create_task(send_audio())
        receive_task = asyncio.create_task(receive_events())
        await send_task
        try:
            await asyncio.wait_for(receive_task, timeout=10)
        except asyncio.TimeoutError:
            receive_task.cancel()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav_path", help="path to a mono 16-bit PCM WAV file (8kHz or 16kHz)")
    parser.add_argument("--url", default="ws://localhost:8000/ws", help="backend WS endpoint")
    parser.add_argument("--language-code", default="en-US")
    args = parser.parse_args()
    asyncio.run(stream(args.url, args.wav_path, args.language_code))


if __name__ == "__main__":
    main()
