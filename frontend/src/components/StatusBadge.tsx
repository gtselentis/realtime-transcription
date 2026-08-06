import type { TranscriptionStatus } from "../hooks/useTranscription";

const LABELS: Record<TranscriptionStatus, string> = {
  idle: "Idle",
  "requesting-permission": "Requesting microphone…",
  connecting: "Connecting…",
  streaming: "Listening",
  error: "Error",
};

export function StatusBadge({ status }: { status: TranscriptionStatus }) {
  return <span className={`status-badge status-badge--${status}`}>{LABELS[status]}</span>;
}
