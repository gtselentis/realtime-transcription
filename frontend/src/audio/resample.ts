const TARGET_SAMPLE_RATE = 16000;

/**
 * Linear-interpolation resample to 16kHz. Browsers give AudioContext
 * whatever native rate the hardware wants (typically 44.1/48kHz) with no
 * reliable way to force 16kHz at the source, so this runs on every captured
 * chunk. Simple linear interpolation is an acceptable quality tradeoff for
 * speech at this stage, vs. a proper polyphase resampler.
 */
export function resampleTo16k(input: Float32Array, inputSampleRate: number): Float32Array {
  if (inputSampleRate === TARGET_SAMPLE_RATE) {
    return input;
  }

  const ratio = inputSampleRate / TARGET_SAMPLE_RATE;
  const outputLength = Math.floor(input.length / ratio);
  const output = new Float32Array(outputLength);

  for (let i = 0; i < outputLength; i++) {
    const srcIndex = i * ratio;
    const srcIndexFloor = Math.floor(srcIndex);
    const srcIndexCeil = Math.min(srcIndexFloor + 1, input.length - 1);
    const frac = srcIndex - srcIndexFloor;
    output[i] = input[srcIndexFloor] * (1 - frac) + input[srcIndexCeil] * frac;
  }

  return output;
}
