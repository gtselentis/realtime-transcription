import { resampleTo16k } from "./resample";

const WORKLET_URL = "/pcm-worklet-processor.js";
const WORKLET_NAME = "pcm-capture-processor";
const WORKLET_BUFFER_SIZE = 1024;

export interface AudioCaptureHandle {
  stop: () => Promise<void>;
}

export interface AudioCaptureOptions {
  /** Called with raw Int16 PCM LE audio, ready to send as a binary WS frame. */
  onChunk: (pcm16: ArrayBuffer) => void;
  onError: (error: Error) => void;
}

/**
 * getUserMedia -> AudioContext -> AudioWorkletNode(pcm-capture-processor)
 * -> resample to 16kHz -> Float32 to Int16 -> onChunk.
 *
 * The worklet node has zero outputs (pure sink) - it doesn't need to reach
 * the speakers, and per spec stays active as long as it has a connected
 * input, so nothing needs to be wired to audioContext.destination.
 */
export async function startAudioCapture({ onChunk, onError }: AudioCaptureOptions): Promise<AudioCaptureHandle> {
  const mediaStream = await navigator.mediaDevices.getUserMedia({
    audio: {
      channelCount: 1,
      echoCancellation: true,
      noiseSuppression: true,
    },
  });

  const audioContext = new AudioContext();
  await audioContext.audioWorklet.addModule(WORKLET_URL);

  const source = audioContext.createMediaStreamSource(mediaStream);
  const workletNode = new AudioWorkletNode(audioContext, WORKLET_NAME, {
    numberOfInputs: 1,
    numberOfOutputs: 0,
    channelCount: 1,
    channelCountMode: "explicit",
    processorOptions: { bufferSize: WORKLET_BUFFER_SIZE },
  });

  workletNode.port.onmessage = (event: MessageEvent<{ type: string; buffer: ArrayBuffer }>) => {
    if (event.data?.type !== "audio") return;
    try {
      const float32 = new Float32Array(event.data.buffer);
      const resampled = resampleTo16k(float32, audioContext.sampleRate);
      // .buffer is typed ArrayBufferLike (to cover SharedArrayBuffer-backed views in
      // general), but float32ToInt16 always allocates a plain Int16Array, so this is safe.
      onChunk(float32ToInt16(resampled).buffer as ArrayBuffer);
    } catch (error) {
      onError(error instanceof Error ? error : new Error(String(error)));
    }
  };

  workletNode.onprocessorerror = () => {
    onError(new Error("audio worklet processor error"));
  };

  source.connect(workletNode);

  const stop = async () => {
    workletNode.port.onmessage = null;
    source.disconnect();
    workletNode.disconnect();
    for (const track of mediaStream.getTracks()) {
      track.stop();
    }
    await audioContext.close();
  };

  return { stop };
}

function float32ToInt16(input: Float32Array): Int16Array {
  const output = new Int16Array(input.length);
  for (let i = 0; i < input.length; i++) {
    const clamped = Math.max(-1, Math.min(1, input[i]));
    output[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
  }
  return output;
}
