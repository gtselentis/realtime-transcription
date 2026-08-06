"""Wraps the amazon-transcribe async streaming SDK (not boto3 - boto3 has no
support for Transcribe's bidirectional HTTP/2 streaming protocol).

One TranscribeStream instance = one Transcribe streaming session = one
browser WebSocket connection. There is no multiplexing across clients.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

from amazon_transcribe.client import TranscribeStreamingClient
from amazon_transcribe.handlers import TranscriptResultStreamHandler
from amazon_transcribe.model import TranscriptEvent


@dataclass(frozen=True, slots=True)
class TranscriptResult:
    result_id: str
    text: str
    is_partial: bool


class _QueueingResultHandler(TranscriptResultStreamHandler):
    def __init__(self, transcript_result_stream, queue: "asyncio.Queue[TranscriptResult]") -> None:
        super().__init__(transcript_result_stream)
        self._queue = queue

    async def handle_transcript_event(self, transcript_event: TranscriptEvent) -> None:
        for result in transcript_event.transcript.results:
            if not result.alternatives:
                continue
            text = result.alternatives[0].transcript
            if not text:
                continue
            await self._queue.put(
                TranscriptResult(
                    result_id=result.result_id or "",
                    text=text,
                    is_partial=bool(result.is_partial),
                )
            )


class TranscribeStream:
    """One bidirectional Transcribe streaming session.

    Usage:
        stream = TranscribeStream(region, language_code, sample_rate_hz)
        await stream.start()
        await stream.send_audio_chunk(pcm_bytes)   # repeatedly
        async for result in stream.results():      # concurrently, in another task
            ...
        await stream.aclose()
    """

    def __init__(self, region: str, language_code: str, sample_rate_hz: int) -> None:
        self._client = TranscribeStreamingClient(region=region)
        self._language_code = language_code
        self._sample_rate_hz = sample_rate_hz
        self._session = None
        self._queue: "asyncio.Queue[TranscriptResult | None]" = asyncio.Queue()
        self._drain_task: asyncio.Task[None] | None = None
        self._error: Exception | None = None
        self._input_ended = False

    async def start(self) -> None:
        self._session = await self._client.start_stream_transcription(
            language_code=self._language_code,
            media_sample_rate_hz=self._sample_rate_hz,
            media_encoding="pcm",
        )
        handler = _QueueingResultHandler(self._session.output_stream, self._queue)
        self._drain_task = asyncio.create_task(self._drain(handler))

    async def _drain(self, handler: _QueueingResultHandler) -> None:
        try:
            await handler.handle_events()
        except Exception as exc:  # surfaced to the consumer via results()
            self._error = exc
        finally:
            await self._queue.put(None)

    async def send_audio_chunk(self, chunk: bytes) -> None:
        assert self._session is not None, "start() must be awaited before sending audio"
        await self._session.input_stream.send_audio_event(audio_chunk=chunk)

    async def end_input(self) -> None:
        if self._input_ended:
            return
        self._input_ended = True
        assert self._session is not None, "start() must be awaited before ending input"
        await self._session.input_stream.end_stream()

    async def results(self) -> AsyncIterator[TranscriptResult]:
        while True:
            item = await self._queue.get()
            if item is None:
                break
            yield item
        if self._error is not None:
            raise self._error

    async def aclose(self) -> None:
        await self.end_input()
        if self._drain_task is not None:
            await self._drain_task
