// Hand-written, unbundled AudioWorkletProcessor - runs on the audio
// rendering thread. Loaded directly via
// `audioContext.audioWorklet.addModule('/pcm-worklet-processor.js')`,
// outside Vite's module graph (there's no mature first-class Vite plugin for
// bundling AudioWorklet modules, and this file is small enough that fighting
// the bundler for it isn't worth it).
//
// Buffers Float32 samples (Web Audio delivers 128-sample quantums per
// process() call) into larger chunks before posting to the main thread, to
// avoid flooding postMessage with tiny messages. Posts using a transferable
// ArrayBuffer to avoid a copy across the thread boundary.
class PCMCaptureProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this._bufferSize = options?.processorOptions?.bufferSize ?? 1024;
    this._buffer = new Float32Array(this._bufferSize);
    this._writeIndex = 0;
  }

  process(inputs) {
    const channelData = inputs[0]?.[0];
    if (!channelData) {
      return true;
    }

    let readIndex = 0;
    while (readIndex < channelData.length) {
      const spaceLeft = this._bufferSize - this._writeIndex;
      const toCopy = Math.min(spaceLeft, channelData.length - readIndex);
      this._buffer.set(channelData.subarray(readIndex, readIndex + toCopy), this._writeIndex);
      this._writeIndex += toCopy;
      readIndex += toCopy;

      if (this._writeIndex === this._bufferSize) {
        // Copy out before transferring, since this._buffer is reused as the
        // next accumulator - transferring it directly would detach it.
        const outBuffer = this._buffer.buffer.slice(0);
        this.port.postMessage({ type: 'audio', buffer: outBuffer }, [outBuffer]);
        this._writeIndex = 0;
      }
    }

    return true;
  }
}

registerProcessor('pcm-capture-processor', PCMCaptureProcessor);
