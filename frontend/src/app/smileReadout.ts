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

// Raw numbers only: no level, no verdict, so nothing nudges the next rating beyond what the operator sees.
export function readoutText(bit: BitSmile | null, soFar: number | null): string {
  if (!bit) return "no face seen this bit";
  const base = `smile ${bit.mean.toFixed(2)} avg · ${bit.peak.toFixed(2)} peak`;
  return soFar === null ? base : `${base} · show so far ${soFar.toFixed(2)}`;
}
