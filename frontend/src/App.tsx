import { wsUrl } from "./config/runtimeConfig";
import { useTranscription } from "./hooks/useTranscription";
import { MicButton } from "./components/MicButton";
import { StatusBadge } from "./components/StatusBadge";
import { TranscriptView } from "./components/TranscriptView";
import "./App.css";

function App() {
  const { status, partialText, finalizedSegments, errorMessage, start, stop } = useTranscription(wsUrl);

  return (
    <main className="app">
      <h1>Realtime Transcription</h1>
      <div className="app__controls">
        <MicButton status={status} onStart={start} onStop={stop} />
        <StatusBadge status={status} />
      </div>
      {errorMessage && <p className="app__error">{errorMessage}</p>}
      <TranscriptView finalizedSegments={finalizedSegments} partialText={partialText} />
    </main>
  );
}

export default App;
