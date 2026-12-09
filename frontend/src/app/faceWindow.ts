// One processed camera frame: blendshape scores in 0..1, or no face.
export type FaceFrame = { smile: number; squint: number; jaw: number; present: boolean };

// The `face` message the server accepts (D-145): numbers only, exactly these fields.
export type FaceRow = { type: "face"; t: number; smile: number; squint: number; jaw: number; present: boolean };

export type StampedFrame = { capturedAt: number; frame: FaceFrame };

/**
 * Splits buffered frames at a window boundary by when they were captured, not when the worker answered, so
 * worker latency can't move a frame into the next window. Frames older than `startMs` came back after their
 * window was sent; they are dropped and counted as `late`, so the debug view shows them.
 */
export function takeWindow(buffer: StampedFrame[], startMs: number, endMs: number) {
  return {
    frames: buffer.filter((s) => s.capturedAt >= startMs && s.capturedAt < endMs).map((s) => s.frame),
    rest: buffer.filter((s) => s.capturedAt >= endMs),
    late: buffer.filter((s) => s.capturedAt < startMs).length,
  };
}

const clamp = (x: number) => Math.min(1, Math.max(0, x));

/**
 * Collapses the frames of one window into a row, or null when no frame was processed (a stalled camera must not
 * look like an absent face). `t` is the window's centre in epoch seconds, the same clock as the server's `at`, so
 * the gap between them is the lag. Averages cover the frames that had a face; below half the frames the row says
 * "not present" with exact zeros, which the server enforces.
 */
export function summarizeWindow(frames: FaceFrame[], startMs: number, endMs: number): FaceRow | null {
  if (frames.length === 0) return null;
  const seen = frames.filter((f) => f.present);
  const t = (startMs + endMs) / 2000;
  if (seen.length * 2 < frames.length) return { type: "face", t, smile: 0, squint: 0, jaw: 0, present: false };
  const mean = (pick: (f: FaceFrame) => number) => clamp(seen.reduce((sum, f) => sum + pick(f), 0) / seen.length);
  return {
    type: "face",
    t,
    smile: mean((f) => f.smile),
    squint: mean((f) => f.squint),
    jaw: mean((f) => f.jaw),
    present: true,
  };
}
