import { useCallback, useRef, useState } from "react";
import { startAudioCapture } from "../audio/audioCapture";
import type { AudioCaptureHandle } from "../audio/audioCapture";
import { TranscriptionSocket } from "../ws/transcriptionSocket";
import type { ServerMessage } from "../ws/protocol";

export type TranscriptionStatus = "idle" | "requesting-permission" | "connecting" | "streaming" | "error";

export interface FinalizedSegment {
  resultId: string;
  text: string;
}

export interface UseTranscriptionResult {
  status: TranscriptionStatus;
  partialText: string;
  finalizedSegments: FinalizedSegment[];
  errorMessage: string | null;
  start: () => Promise<void>;
  stop: () => Promise<void>;
}

const DEFAULT_LANGUAGE_CODE = "en-US";

/**
 * Owns the whole capture lifecycle: mic permission -> WS connect -> audio
 * pipeline -> live transcript state. `partialText` is replaced in place on
 * each `partial` event (the live-updating captioning effect); on `final` it
 * moves into `finalizedSegments` and clears.
 */
export function useTranscription(wsUrl: string): UseTranscriptionResult {
  const [status, setStatus] = useState<TranscriptionStatus>("idle");
  const [partialText, setPartialText] = useState("");
  const [finalizedSegments, setFinalizedSegments] = useState<FinalizedSegment[]>([]);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const captureRef = useRef<AudioCaptureHandle | null>(null);
  const socketRef = useRef<TranscriptionSocket | null>(null);

  const handleServerMessage = useCallback((message: ServerMessage) => {
    switch (message.type) {
      case "ready":
        setStatus("streaming");
        break;
      case "partial":
        setPartialText(message.text);
        break;
      case "final":
        setFinalizedSegments((prev) => [...prev, { resultId: message.resultId, text: message.text }]);
        setPartialText("");
        break;
      case "error":
        setErrorMessage(message.message);
        if (message.fatal) {
          setStatus("error");
        }
        break;
      case "closed":
        break;
    }
  }, []);

  const cleanup = useCallback(async () => {
    await captureRef.current?.stop();
    captureRef.current = null;
    socketRef.current?.close();
    socketRef.current = null;
  }, []);

  const stop = useCallback(async () => {
    socketRef.current?.sendControl({ type: "stop" });
    await cleanup();
    setStatus("idle");
  }, [cleanup]);

  const start = useCallback(async () => {
    setErrorMessage(null);
    setPartialText("");
    setFinalizedSegments([]);
    setStatus("requesting-permission");

    const socket = new TranscriptionSocket({
      url: wsUrl,
      onMessage: handleServerMessage,
      onStatusChange: (wsStatus) => {
        if (wsStatus === "closed" || wsStatus === "error") {
          setStatus((current) => (current === "idle" ? current : "error"));
        }
      },
    });
    socketRef.current = socket;

    try {
      setStatus("connecting");
      await socket.connect();
      socket.sendControl({ type: "start", sampleRate: 16000, languageCode: DEFAULT_LANGUAGE_CODE });

      const capture = await startAudioCapture({
        onChunk: (chunk) => socket.sendAudio(chunk),
        onError: (error) => {
          setErrorMessage(error.message);
          setStatus("error");
        },
      });
      captureRef.current = capture;
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : String(error));
      setStatus("error");
      await cleanup();
    }
  }, [wsUrl, handleServerMessage, cleanup]);

  return { status, partialText, finalizedSegments, errorMessage, start, stop };
}
