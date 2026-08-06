import type { TranscriptionStatus } from "../hooks/useTranscription";

interface MicButtonProps {
  status: TranscriptionStatus;
  onStart: () => void;
  onStop: () => void;
}

export function MicButton({ status, onStart, onStop }: MicButtonProps) {
  const isActive = status === "requesting-permission" || status === "connecting" || status === "streaming";
  const isBusy = status === "requesting-permission" || status === "connecting";

  return (
    <button
      type="button"
      className="mic-button"
      disabled={isBusy}
      aria-pressed={isActive}
      onClick={isActive ? onStop : onStart}
    >
      {isActive ? "Stop" : "Start listening"}
    </button>
  );
}
