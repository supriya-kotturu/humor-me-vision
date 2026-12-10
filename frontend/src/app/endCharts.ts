// Data shaping for the end screen's charts, kept pure so it can be tested apart from React and SVG.
export type ModeLearnt = { mode: string; before: number; after: number; bits: number; learned: number };
export type EndSummary = { learnt: ModeLearnt[] | null };

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

// What `show_end` carries; an old server, or a show that did not ask, sends no `learnt`, and a malformed one is dropped
// rather than drawn.
export function parseEnd(msg: { learnt?: unknown }): EndSummary {
  const modes = (msg.learnt as { modes?: unknown } | undefined)?.modes;
  const learnt =
    Array.isArray(modes) && modes.length > 0 &&
    modes.every((m) => m && typeof m.mode === "string" && isNum(m.before) && isNum(m.after) && isNum(m.bits) && isNum(m.learned))
      ? (modes as ModeLearnt[])
      : null;
  return { learnt };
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
