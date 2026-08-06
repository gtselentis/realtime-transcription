import type { FinalizedSegment } from "../hooks/useTranscription";

interface TranscriptViewProps {
  finalizedSegments: FinalizedSegment[];
  partialText: string;
}

export function TranscriptView({ finalizedSegments, partialText }: TranscriptViewProps) {
  const finalizedText = finalizedSegments.map((segment) => segment.text).join(" ");
  const isEmpty = finalizedText.length === 0 && partialText.length === 0;

  return (
    <div className="transcript-view" aria-live="polite">
      {isEmpty ? (
        <span className="transcript-view__placeholder">Transcript will appear here as you speak…</span>
      ) : (
        <>
          {finalizedText}
          {finalizedText && partialText ? " " : ""}
          {partialText && <span className="transcript-view__partial">{partialText}</span>}
        </>
      )}
    </div>
  );
}
