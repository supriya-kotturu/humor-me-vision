// Data shaping for the end screen's two charts, kept pure so it can be tested apart from React and SVG.

export type FaceSample = { t: number; smile: number; present: boolean };
// A bit's span on the browser clock (epoch seconds): its first line until its rating prompt opens.
export type Span = { bit: number; start: number; end: number };
// `mode` is null when the show was not asked to tell the modes (the ratings then come from the browser's own key log).
export type EndBit = { bit: number; mode: string | null; level: number | null; key: string | null };
export const LEVELS: Record<string, number> = { W: 3, K: 2, Space: 1, D: 0 };

/** The server's per-bit list when there is one, else the keys the browser itself saw, with no mode. */
export function ratedBits(keys: Map<number, string>, fromServer: EndBit[]): EndBit[] {
  if (fromServer.length) return fromServer;
  return [...keys].sort((a, b) => a[0] - b[0]).map(([bit, key]) => ({ bit, mode: null, level: LEVELS[key] ?? null, key }));
}
export type ModeLearnt = { mode: string; before: number; after: number; bits: number; learned: number };
export type EndSummary = { learnt: ModeLearnt[] | null; bits: EndBit[] };
export type Point = { x: number; smile: number };

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

// What `show_end` carries; an old server sends neither field, and a malformed one is dropped rather than drawn.
export function parseEnd(msg: { learnt?: unknown; bits?: unknown }): EndSummary {
  const modes = (msg.learnt as { modes?: unknown } | undefined)?.modes;
  const learnt =
    Array.isArray(modes) && modes.length > 0 &&
    modes.every((m) => m && typeof m.mode === "string" && isNum(m.before) && isNum(m.after) && isNum(m.bits) && isNum(m.learned))
      ? (modes as ModeLearnt[])
      : null;
  const bits = Array.isArray(msg.bits)
    ? (msg.bits as EndBit[]).filter((b) => b && isNum(b.bit) && typeof b.mode === "string")
        .map((b) => ({ bit: b.bit, mode: b.mode, level: isNum(b.level) ? b.level : null, key: typeof b.key === "string" ? b.key : null }))
    : [];
  return { learnt, bits };
}

/** Moving average of the rows with a face, over +-`half` seconds, one point per such row, x in seconds from `t0`. */
export function smooth(rows: FaceSample[], t0: number, half = 0.5): Point[] {
  const seen = rows.filter((r) => r.present).sort((a, b) => a.t - b.t);
  const out: Point[] = [];
  let lo = 0;
  let hi = 0;
  let sum = 0;
  for (const r of seen) {
    while (hi < seen.length && seen[hi].t <= r.t + half) sum += seen[hi++].smile;
    while (seen[lo].t < r.t - half) sum -= seen[lo++].smile;
    out.push({ x: r.t - t0, smile: sum / (hi - lo) });
  }
  return out;
}

/** Splits a line where the face was missing for longer than `maxGap` seconds, so a gap is drawn as a gap. */
export function segments(points: Point[], maxGap = 0.5): Point[][] {
  const out: Point[][] = [];
  for (const p of points) {
    const last = out[out.length - 1];
    if (last && p.x - last[last.length - 1].x <= maxGap) last.push(p);
    else out.push([p]);
  }
  return out;
}

export type Band = {
  bit: number; mode: string | null; level: number | null; key: string | null;
  x0: number; x1: number; mean: number | null; peak: number | null; seconds: number;
};

/** One band per bit that has both ends. `mode` and the rating come from the server's end message, null if it lacked them. */
export function bands(spans: Span[], bits: EndBit[], rows: FaceSample[], t0: number): Band[] {
  return spans
    .filter((s) => s.end > s.start)
    .map((s) => {
      const info = bits.find((b) => b.bit === s.bit);
      const own = rows.filter((r) => r.present && r.t >= s.start && r.t < s.end).map((r) => r.smile);
      return {
        bit: s.bit, mode: info?.mode ?? null, level: info?.level ?? null, key: info?.key ?? null,
        x0: s.start - t0, x1: s.end - t0, seconds: own.length / 10,
        mean: own.length ? own.reduce((a, v) => a + v, 0) / own.length : null,
        peak: own.length ? Math.max(...own) : null,
      };
    })
    .sort((a, b) => a.x0 - b.x0);
}

export function nearest(points: Point[], x: number): number {
  let best = -1;
  points.forEach((p, i) => {
    if (best < 0 || Math.abs(p.x - x) < Math.abs(points[best].x - x)) best = i;
  });
  return best;
}

export const bandAt = (bs: Band[], x: number): Band | null => bs.find((b) => x >= b.x0 && x < b.x1) ?? null;

export function clock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** Round-number ticks covering [min, max]; `step` is the largest of 1, 2, 5 x 10^k giving at most `count` ticks. */
export function axis(min: number, max: number, count = 5): { lo: number; hi: number; ticks: number[] } {
  const span = Math.max(max - min, 1e-9);
  const raw = span / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const lo = Math.floor(min / step + 1e-9) * step;
  const hi = Math.ceil(max / step - 1e-9) * step;
  const ticks: number[] = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Math.round(v / step) * step);
  return { lo, hi, ticks };
}

/** Modes, best expected reward after the show first. A mode not tried tonight has before === after exactly. */
export function dumbbellRows(modes: ModeLearnt[]): (ModeLearnt & { delta: number })[] {
  return modes.map((m) => ({ ...m, delta: m.after - m.before })).sort((a, b) => b.after - a.after);
}
