"""Exercises the WS handler's full concurrency path (ws_handler.py) with a
fake TranscribeStream standing in for the real SDK, so this suite runs
without any AWS credentials or network access.

Covers exactly the scenarios flagged in the plan as most leak-prone:
client-initiated stop, abrupt disconnect, and rejecting a connection that
never sends `start`.
"""

from collections.abc import AsyncIterator

import pytest
from starlette.testclient import TestClient

import app.ws_handler as ws_handler_module
from app.main import app
from app.transcribe_stream import TranscriptResult


class FakeTranscribeStream:
    """Stand-in for TranscribeStream that never touches real AWS."""

    instances: list["FakeTranscribeStream"] = []

    def __init__(
        self,
        region: str,
        language_code: str,
        sample_rate_hz: int,
        session_id: str | None = None,
        session_resume_window_minutes: int | None = None,
    ) -> None:
        self.region = region
        self.language_code = language_code
        self.sample_rate_hz = sample_rate_hz
        self.session_id = session_id
        self.session_resume_window_minutes = session_resume_window_minutes
        self.sent_chunks: list[bytes] = []
        self.ended = False
        self.closed = False
        self._results = [
            TranscriptResult(result_id="r1", text="hello", is_partial=True),
            TranscriptResult(result_id="r1", text="hello world", is_partial=False),
        ]
        FakeTranscribeStream.instances.append(self)

    async def start(self) -> None:
        pass

    async def send_audio_chunk(self, chunk: bytes) -> None:
        self.sent_chunks.append(chunk)

    async def end_input(self) -> None:
        self.ended = True

    async def results(self) -> AsyncIterator[TranscriptResult]:
        for result in self._results:
            yield result

    async def aclose(self) -> None:
        self.closed = True
        self.ended = True


@pytest.fixture(autouse=True)
def fake_transcribe(monkeypatch):
    FakeTranscribeStream.instances.clear()
    monkeypatch.setattr(ws_handler_module, "TranscribeStream", FakeTranscribeStream)
    yield


def test_full_session_partial_then_final_then_stop():
    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "sampleRate": 16000, "languageCode": "en-US"})
        assert ws.receive_json() == {"type": "ready"}
        assert ws.receive_json() == {"type": "partial", "text": "hello", "resultId": "r1"}
        assert ws.receive_json() == {"type": "final", "text": "hello world", "resultId": "r1"}

        ws.send_bytes(b"\x00\x01\x02\x03")
        ws.send_json({"type": "stop"})

    assert len(FakeTranscribeStream.instances) == 1
    stream = FakeTranscribeStream.instances[0]
    assert stream.sent_chunks == [b"\x00\x01\x02\x03"]
    assert stream.ended is True
    assert stream.closed is True


def test_abrupt_disconnect_cleans_up_stream():
    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start", "sampleRate": 16000, "languageCode": "en-US"})
        assert ws.receive_json() == {"type": "ready"}
        # Client goes away without ever sending `stop` - the `with` block
        # exit below tears the connection down abruptly.

    assert len(FakeTranscribeStream.instances) == 1
    assert FakeTranscribeStream.instances[0].closed is True


def test_missing_start_message_closes_connection():
    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "stop"})
        with pytest.raises(Exception):
            ws.receive_json()

    assert FakeTranscribeStream.instances == []


def test_invalid_json_before_start_closes_connection():
    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        ws.send_text("not valid json")
        with pytest.raises(Exception):
            ws.receive_json()

    assert FakeTranscribeStream.instances == []
