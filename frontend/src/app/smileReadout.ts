import type { FaceRow } from "./faceWindow";

export type BitSmile = { mean: number; peak: number; n: number };

// Rows with no face say nothing about smiling, so a bit with none has no summary rather than a zero.
export function summarizeBit(rows: Pick<FaceRow, "smile" | "present">[]): BitSmile | null {
  const seen = rows.filter((r) => r.present);
  if (seen.length === 0) return null;
  return {
    mean: seen.reduce((sum, r) => sum + r.smile, 0) / seen.length,
    peak: Math.max(...seen.map((r) => r.smile)),
    n: seen.length,
  };
}

export function median(xs: number[]): number | null {
  if (xs.length === 0) return null;
  const s = [...xs].sort((a, b) => a - b);
  const mid = s.length >> 1;
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

// How the number is made, for the hover text and anyone reading a screenshot of it.
export const READOUT_SOURCE =
  "MediaPipe Face Landmarker, run in this browser: the mouthSmileLeft and mouthSmileRight blendshapes (0 to 1), " +
  "averaged into one row per 100 ms. For a bit: the mean and the highest of those rows from its first line until " +
  "its rating prompt, rows with no face left out. Earlier bits: the median of their means. No baseline, no model: " +
  "raw numbers, not a rating.";

// Raw numbers only: no level, no verdict, so nothing nudges the next rating beyond what the operator sees.
// `n` rows are 100 ms each, so the seconds say how much face the numbers stand on.
export function readoutText(bitNo: number, bit: BitSmile | null, soFar: number | null): string {
  const head = `Bit ${bitNo + 1} smile`;
  if (!bit) return `${head}: no face seen`;
  const base = `${head}: ${bit.mean.toFixed(2)} avg · ${bit.peak.toFixed(2)} peak · ${(bit.n / 10).toFixed(1)} s of face`;
  return soFar === null ? base : `${base} · earlier bits ${soFar.toFixed(2)}`;
}
