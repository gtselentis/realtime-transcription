"""WebSocket JSON message schema.

Mirrors frontend/src/ws/protocol.ts - keep both in sync by hand, there is no
shared codegen step. Field names are camelCase to match the wire format
exactly (no serialization alias juggling).

Binary WS frames (not modeled here) carry raw Int16 PCM LE audio with no
envelope; only JSON text frames go through these models.
"""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, TypeAdapter


class StartMessage(BaseModel):
    type: Literal["start"] = "start"
    sampleRate: Literal[16000]
    languageCode: str


class StopMessage(BaseModel):
    type: Literal["stop"] = "stop"


ClientMessage = Annotated[Union[StartMessage, StopMessage], Field(discriminator="type")]
_client_message_adapter: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


def parse_client_message(raw: dict) -> ClientMessage:
    return _client_message_adapter.validate_python(raw)


class ReadyMessage(BaseModel):
    type: Literal["ready"] = "ready"


class PartialMessage(BaseModel):
    type: Literal["partial"] = "partial"
    text: str
    resultId: str


class FinalMessage(BaseModel):
    type: Literal["final"] = "final"
    text: str
    resultId: str


class ErrorMessage(BaseModel):
    type: Literal["error"] = "error"
    message: str
    fatal: bool


class ClosedMessage(BaseModel):
    type: Literal["closed"] = "closed"
    reason: str


ServerMessage = Union[ReadyMessage, PartialMessage, FinalMessage, ErrorMessage, ClosedMessage]
