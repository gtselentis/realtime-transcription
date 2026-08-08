"""Per-connection concurrency core.

Each browser WebSocket connection gets its own TranscribeStream (one
Transcribe session) and two concurrent tasks for the lifetime of the
connection:

- pump-in:  browser WS -> Transcribe (forwards binary audio frames, watches
            for a `stop` control message or disconnect)
- pump-out: Transcribe -> browser WS (forwards partial/final transcript
            events as JSON)

These run in an asyncio.TaskGroup so that if either one fails or the client
disconnects, the other is cancelled automatically and TranscribeStream.aclose()
in the `finally` block guarantees the Transcribe session is torn down - this
is the most leak-prone part of the whole system if done sloppily.

Note: Transcribe streaming sessions idle-timeout after ~15s of silence, which
surfaces as an SDKError out of `results()`. This first pass treats that (and
any other mid-stream Transcribe error) as fatal to the connection rather than
transparently reopening a new stream - see README follow-ups.
"""

import asyncio
import json
import logging
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from starlette.websockets import WebSocketState

from .config import Settings
from .protocol import StartMessage, StopMessage, parse_client_message
from .transcribe_stream import TranscribeStream

logger = logging.getLogger(__name__)


class _ConnectionLog(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        return f"[conn={self.extra['connection_id']}] {msg}", kwargs


async def handle_connection(websocket: WebSocket, settings: Settings) -> None:
    connection_id = uuid4().hex[:8]
    log = _ConnectionLog(logger, {"connection_id": connection_id})

    await websocket.accept()
    log.info("accepted")

    start_message = await _await_start_message(websocket, settings, log)
    if start_message is None:
        return

    # A dedicated UUID for Transcribe's own SessionId (distinct from
    # connection_id above, which is just a short log-correlation tag) -
    # Transcribe requires the full 36-char UUID format.
    transcribe_session_id = str(uuid4())
    stream = TranscribeStream(
        region=settings.aws_region,
        language_code=start_message.languageCode,
        sample_rate_hz=start_message.sampleRate,
        session_id=transcribe_session_id,
        session_resume_window_minutes=settings.transcribe_session_resume_window_minutes,
    )
    try:
        await stream.start()
    except Exception:
        log.exception("failed to open Transcribe stream")
        await _safe_send_json(
            websocket, {"type": "error", "message": "failed to start transcription", "fatal": True}
        )
        await _safe_close(websocket, code=1011)
        return

    await websocket.send_json({"type": "ready"})
    log.info("transcribe stream ready (language=%s)", start_message.languageCode)

    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(_pump_in(websocket, stream, log), name=f"{connection_id}-pump-in")
            tg.create_task(_pump_out(websocket, stream, log), name=f"{connection_id}-pump-out")
    except* WebSocketDisconnect:
        log.info("client disconnected")
    except* Exception as eg:
        log.exception("connection ended with error(s): %s", eg.exceptions)
        await _safe_send_json(
            websocket, {"type": "error", "message": "transcription session ended unexpectedly", "fatal": True}
        )
    finally:
        await stream.aclose()
        await _safe_close(websocket)
        log.info("closed")


async def _await_start_message(
    websocket: WebSocket, settings: Settings, log: logging.LoggerAdapter
) -> StartMessage | None:
    try:
        raw = await asyncio.wait_for(
            websocket.receive_text(), timeout=settings.start_message_timeout_seconds
        )
    except (TimeoutError, WebSocketDisconnect):
        log.warning("no start message received in time")
        await _safe_close(websocket, code=1002)
        return None

    try:
        message = parse_client_message(json.loads(raw))
    except (ValueError, ValidationError):
        log.warning("invalid start message: %r", raw)
        await _safe_close(websocket, code=1002)
        return None

    if not isinstance(message, StartMessage):
        log.warning("expected start message first, got: %r", message)
        await _safe_close(websocket, code=1002)
        return None

    return message


async def _pump_in(websocket: WebSocket, stream: TranscribeStream, log: logging.LoggerAdapter) -> None:
    while True:
        message = await websocket.receive()

        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", 1000))

        if (data := message.get("bytes")) is not None:
            await stream.send_audio_chunk(data)
            continue

        if (text := message.get("text")) is not None:
            try:
                client_message = parse_client_message(json.loads(text))
            except (ValueError, ValidationError):
                log.warning("ignoring malformed control message: %r", text)
                continue
            if isinstance(client_message, StopMessage):
                log.info("received stop, ending input stream")
                await stream.end_input()
                return


async def _pump_out(websocket: WebSocket, stream: TranscribeStream, log: logging.LoggerAdapter) -> None:
    async for result in stream.results():
        await websocket.send_json(
            {
                "type": "partial" if result.is_partial else "final",
                "text": result.text,
                "resultId": result.result_id,
            }
        )


async def _safe_send_json(websocket: WebSocket, payload: dict) -> None:
    if websocket.client_state == WebSocketState.CONNECTED:
        try:
            await websocket.send_json(payload)
        except Exception:
            logger.debug("failed to send message, socket likely already closing", exc_info=True)


async def _safe_close(websocket: WebSocket, code: int = 1000) -> None:
    if websocket.client_state not in (WebSocketState.DISCONNECTED,):
        try:
            await websocket.close(code=code)
        except Exception:
            logger.debug("failed to close socket, likely already closed", exc_info=True)
