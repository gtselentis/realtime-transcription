// WebSocket JSON message schema. Mirrors backend/app/protocol.py - keep both
// in sync by hand, there is no shared codegen step.
//
// Binary WS frames (not modeled here) carry raw Int16 PCM LE audio with no
// envelope; only JSON text frames use these types.

export interface StartMessage {
  type: "start";
  sampleRate: 16000;
  languageCode: string;
}

export interface StopMessage {
  type: "stop";
}

export type ClientMessage = StartMessage | StopMessage;

export interface ReadyMessage {
  type: "ready";
}

export interface PartialMessage {
  type: "partial";
  text: string;
  resultId: string;
}

export interface FinalMessage {
  type: "final";
  text: string;
  resultId: string;
}

export interface ErrorMessage {
  type: "error";
  message: string;
  fatal: boolean;
}

export interface ClosedMessage {
  type: "closed";
  reason: string;
}

export type ServerMessage = ReadyMessage | PartialMessage | FinalMessage | ErrorMessage | ClosedMessage;

export function parseServerMessage(raw: string): ServerMessage | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }

  if (typeof parsed !== "object" || parsed === null || !("type" in parsed)) {
    return null;
  }

  const candidate = parsed as { type: unknown };
  switch (candidate.type) {
    case "ready":
    case "partial":
    case "final":
    case "error":
    case "closed":
      return parsed as ServerMessage;
    default:
      return null;
  }
}
