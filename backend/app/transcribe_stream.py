"""Wraps the official `aws-sdk-transcribe-streaming` client (Smithy-based) -
not boto3, which has no support for Transcribe's bidirectional HTTP/2
streaming protocol.

Replaces the earlier `amazon-transcribe` (awslabs) SDK, which is deprecated
upstream in favor of this package - see docs/resiliency-plan.md Q3. The main
reason for the switch: this SDK exposes `session_resume_window`, which the
old one never did.

One TranscribeStream instance = one Transcribe streaming session = one
browser WebSocket connection. There is no multiplexing across clients.
"""

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass

from aws_sdk_transcribe_streaming.client import AsyncTranscribeStreamingClient
from aws_sdk_transcribe_streaming.config import Config
from aws_sdk_transcribe_streaming.models import (
    AudioEvent,
    AudioStreamAudioEvent,
    LanguageCode,
    MediaEncoding,
    ServiceError,
    StartStreamTranscriptionInput,
    TranscriptEvent,
)
from smithy_aws_core.identity import AWSCredentialsIdentity, IdentityChain
from smithy_aws_core.identity.container import ContainerCredentialsResolver
from smithy_http.aio.crt import AWSCRTHTTPClient


@dataclass(frozen=True, slots=True)
class TranscriptResult:
    result_id: str
    text: str
    is_partial: bool


async def _build_credentials_resolver(region: str):
    """Standard AWS credential chain, extended to cover ECS/Fargate task
    roles.

    `IdentityChain.create()`'s auto-discovered providers (env vars, shared
    config/profile - see the `smithy_aws_core` package's own registered
    entry points) do not include container credentials in this SDK version,
    which is what ECS Fargate task roles use
    (`AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`). Without this, the deployed
    backend would have no way to authenticate at all.
    """
    if "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI" in os.environ or "AWS_CONTAINER_CREDENTIALS_FULL_URI" in os.environ:
        return ContainerCredentialsResolver(http_client=AWSCRTHTTPClient())
    return await IdentityChain.create(identity_type=AWSCredentialsIdentity, region_override=region)


class TranscribeStream:
    """One bidirectional Transcribe streaming session.

    Usage:
        stream = TranscribeStream(region, language_code, sample_rate_hz, session_id=..., session_resume_window_minutes=...)
        await stream.start()
        await stream.send_audio_chunk(pcm_bytes)   # repeatedly
        async for result in stream.results():      # concurrently, in another task
            ...
        await stream.aclose()
    """

    def __init__(
        self,
        region: str,
        language_code: str,
        sample_rate_hz: int,
        session_id: str | None = None,
        session_resume_window_minutes: int | None = None,
    ) -> None:
        self._region = region
        self._language_code = language_code
        self._sample_rate_hz = sample_rate_hz
        self._session_id = session_id
        self._session_resume_window_minutes = session_resume_window_minutes
        self._client: AsyncTranscribeStreamingClient | None = None
        self._stream = None
        self._queue: "asyncio.Queue[TranscriptResult | None]" = asyncio.Queue()
        self._drain_task: asyncio.Task[None] | None = None
        self._error: Exception | None = None
        self._input_ended = False

    async def start(self) -> None:
        credentials_resolver = await _build_credentials_resolver(self._region)
        self._client = AsyncTranscribeStreamingClient(
            config=Config(
                region=self._region,
                aws_credentials_identity_resolver=credentials_resolver,
            )
        )
        self._stream = await self._client.start_stream_transcription(
            input=StartStreamTranscriptionInput(
                language_code=LanguageCode(self._language_code),
                media_sample_rate_hertz=self._sample_rate_hz,
                media_encoding=MediaEncoding.PCM,
                session_id=self._session_id,
                session_resume_window=self._session_resume_window_minutes,
            )
        )
        # Raises here (ServiceError subclasses) if Transcribe rejects the
        # session outright - same failure point as the old SDK's start().
        await self._stream.await_output()
        self._drain_task = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        assert self._stream is not None and self._stream.output_stream is not None
        try:
            async for event in self._stream.output_stream:
                value = event.value
                if isinstance(value, ServiceError):
                    raise value
                if isinstance(value, TranscriptEvent):
                    self._handle_transcript_event(value)
        except Exception as exc:  # surfaced to the consumer via results()
            self._error = exc
        finally:
            await self._queue.put(None)

    def _handle_transcript_event(self, transcript_event: TranscriptEvent) -> None:
        if transcript_event.transcript is None or not transcript_event.transcript.results:
            return
        for result in transcript_event.transcript.results:
            if not result.alternatives:
                continue
            text = result.alternatives[0].transcript
            if not text:
                continue
            self._queue.put_nowait(
                TranscriptResult(
                    result_id=result.result_id or "",
                    text=text,
                    is_partial=bool(result.is_partial),
                )
            )

    async def send_audio_chunk(self, chunk: bytes) -> None:
        assert self._stream is not None, "start() must be awaited before sending audio"
        await self._stream.input_stream.send(AudioStreamAudioEvent(value=AudioEvent(audio_chunk=chunk)))

    async def end_input(self) -> None:
        if self._input_ended:
            return
        self._input_ended = True
        assert self._stream is not None, "start() must be awaited before ending input"
        await self._stream.input_stream.close()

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
