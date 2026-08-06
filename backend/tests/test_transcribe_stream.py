"""Standalone validation that Transcribe streaming auth + the SDK integration
work, with no WebSocket/HTTP code involved. This is the highest-risk piece of
the whole system (auth, region availability, SDK API surface), so it's meant
to be run and confirmed first, before trusting anything built on top of it.

Opt-in only: set RUN_LIVE_AWS_TESTS=1 to run it. It makes a real call to AWS
Transcribe (needs credentials with transcribe:StartStreamTranscription in a
region where streaming transcription is available) and costs a small amount
of money, so it must never run by default in CI or on a bare `pytest`.

Needs a real speech fixture at fixtures/sample_16k_mono.wav (16kHz mono
16-bit PCM WAV, a few seconds of clear speech) - not checked into the repo.
A synthesized tone will not produce a meaningful transcript and defeats the
point of this test; supply a short recording of your own voice.
"""

import asyncio
import os
import wave
from pathlib import Path

import pytest

from app.transcribe_stream import TranscribeStream

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "sample_16k_mono.wav"
CHUNK_MS = 100

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_LIVE_AWS_TESTS") != "1",
    reason="opt-in live AWS test - set RUN_LIVE_AWS_TESTS=1 (needs real credentials + fixture WAV)",
)


def _read_pcm_chunks(path: Path, chunk_ms: int) -> list[bytes]:
    with wave.open(str(path), "rb") as wav_file:
        assert wav_file.getframerate() == 16000, "fixture must be 16kHz"
        assert wav_file.getnchannels() == 1, "fixture must be mono"
        assert wav_file.getsampwidth() == 2, "fixture must be 16-bit PCM"
        frames_per_chunk = int(16000 * chunk_ms / 1000)
        chunks = []
        while data := wav_file.readframes(frames_per_chunk):
            chunks.append(data)
        return chunks


async def _stream_fixture_and_collect_final_text() -> str:
    if not FIXTURE_PATH.exists():
        pytest.skip(f"missing fixture WAV at {FIXTURE_PATH}")

    chunks = _read_pcm_chunks(FIXTURE_PATH, CHUNK_MS)
    region = os.environ.get("AWS_REGION", "us-east-1")
    stream = TranscribeStream(region=region, language_code="en-US", sample_rate_hz=16000)
    await stream.start()

    finals: list[str] = []

    async def send_audio() -> None:
        for chunk in chunks:
            await stream.send_audio_chunk(chunk)
            await asyncio.sleep(CHUNK_MS / 1000)  # simulate realtime pacing
        await stream.end_input()

    async def collect_results() -> None:
        async for result in stream.results():
            if not result.is_partial:
                finals.append(result.text)

    await asyncio.gather(send_audio(), collect_results())
    await stream.aclose()
    return " ".join(finals)


def test_transcribe_stream_returns_final_transcript():
    text = asyncio.run(_stream_fixture_and_collect_final_text())
    assert text.strip(), "expected at least one non-empty final transcript"
