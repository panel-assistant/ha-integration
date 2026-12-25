// The broadcast card's sound arithmetic: microphone samples in, websocket frames out.
export const RATE = 16000;
export const FRAME_SAMPLES = RATE * 0.04;

// Averages the input samples that fall into each output sample. Positions are whole numbers, so nothing drifts.
export function createDownsampler(inputRate, outputRate) {
  let sum = 0, count = 0, position = 0;
  return input => {
    const output = [];
    for (const sample of input) {
      sum += sample; count += 1; position += outputRate;
      if (position < inputRate) continue;
      const value = Math.max(-32768, Math.min(32767, Math.round(sum / count * 32768)));
      for (; position >= inputRate; position -= inputRate) output.push(value);
      sum = 0; count = 0;
    }
    return Int16Array.from(output);
  };
}

// Cuts samples into whole frames; flush() pads what is left with silence to one last frame.
export function createFramer(size = FRAME_SAMPLES) {
  let frame = new Int16Array(size), filled = 0;
  return {
    push(samples) {
      const frames = [];
      for (const sample of samples) {
        frame[filled++] = sample;
        if (filled === size) { frames.push(frame); frame = new Int16Array(size); filled = 0; }
      }
      return frames;
    },
    flush() {
      const frames = filled ? [frame] : [];
      frame = new Int16Array(size); filled = 0;
      return frames;
    },
  };
}

// One websocket message: the handler byte, then 16-bit little-endian sound. Without sound it means "let go".
export function packet(handler, frame = new Int16Array(0)) {
  const bytes = new Uint8Array(1 + frame.length * 2);
  bytes[0] = handler;
  const view = new DataView(bytes.buffer);
  frame.forEach((sample, index) => view.setInt16(1 + index * 2, sample, true));
  return bytes;
}
