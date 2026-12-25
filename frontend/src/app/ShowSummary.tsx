"use client";

import { useId, useMemo, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { REACTIONS } from "./reactionKeys";
import {
  axis, bandAt, bands, clock, dumbbellRows, nearest, segments, smooth, type Band, type EndBit, type FaceSample, type ModeLearnt,
  type Point, type Span,
} from "./endCharts";
import type { ShowSummary as Summary } from "./useShow";
import { DEMO } from "./config";
import styles from "./ShowSummary.module.css";

const W = 720;
const f2 = (x: number) => x.toFixed(2);
const ratingText = (b: { level: number | null; key: string | null }) =>
  b.level === null ? "no rating" : `${REACTIONS.find((r) => r.key === b.key)?.name ?? "rated"} (${b.level})`;
// With a long history one show moves a mode by thousandths; two decimals would print +0.00 and hide that it moved.
const fDelta = (d: number) => `${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(Math.abs(d) < 0.01 ? 3 : 2)}`;

type Tip = { x: number; y: number; head: string; rows: [string, string][] };

function Frame({ tip, children }: { tip: Tip | null; children: ReactNode }) {
  return (
    <div className={styles.frame}>
      {children}
      {tip && (
        <div className={styles.tip} style={{ left: `${tip.x}%`, top: `${tip.y}%` }} role="status">
          <strong>{tip.head}</strong>
          {tip.rows.map(([k, v]) => (
            <span key={k}>
              {k} {v}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

const CHAR = 6.6; // the page's mono face at 11px, for deciding whether a band's label fits

function SmileChart({ rows, spans, bits }: { rows: FaceSample[]; spans: Span[]; bits: EndBit[] }) {
  const fillId = useId();
  const t0 = spans.length ? Math.min(...spans.map((s) => s.start)) : 0;
  const { pts, bs } = useMemo(() => ({ pts: smooth(rows, t0), bs: bands(spans, bits, rows, t0) }), [rows, spans, bits, t0]);
  const [at, setAt] = useState<number | null>(null);
  const L = 44, R = 16, T = 62, B = 30, H = 150;
  const xmax = Math.max(1, ...bs.map((b) => b.x1));
  const inside = pts.filter((p) => p.x >= 0 && p.x <= xmax);
  const y = axis(0, Math.max(0.1, ...inside.map((p) => p.smile)), 4);
  const X = (v: number) => L + (v / xmax) * (W - L - R);
  const Y = (v: number) => T + H - ((v - y.lo) / (y.hi - y.lo)) * H;
  const xt = axis(0, xmax, 6).ticks.filter((v) => v <= xmax);

  if (inside.length === 0 || bs.length === 0) return <p className={styles.empty}>No face was seen during the bits, so there is no smile chart.</p>;

  const point: Point | null = at === null ? null : inside[at] ?? null;
  const band = point ? bandAt(bs, point.x) : null;
  const move = (e: PointerEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    setAt(nearest(inside, ((e.clientX - box.left) / box.width) * xmax));
  };
  const key = (e: KeyboardEvent) => {
    const step = e.key === "ArrowRight" ? 5 : e.key === "ArrowLeft" ? -5 : 0;
    if (!step) return;
    e.preventDefault();
    setAt((i) => Math.min(inside.length - 1, Math.max(0, (i ?? 0) + step)));
  };
  // Each line is kept only if it (or its short form) fits its band; the tooltip and the table carry the full text.
  const fits = (b: Band, text: string) => X(b.x1) - X(b.x0) >= text.length * CHAR + 10;

  return (
    <Frame
      tip={point && { x: (X(point.x) / W) * 100, y: (Y(point.smile) / (T + H + B)) * 100, head: f2(point.smile),
        rows: [["at", clock(point.x)], ["in", band ? `bit ${band.bit + 1}${band.mode ? ` (${band.mode})` : ""}` : "between bits"]] }}
    >
      <svg viewBox={`0 0 ${W} ${T + H + B}`} className={styles.svg} role="group" aria-label="Smile over the show, with one band per bit. Table below."
        tabIndex={0} onKeyDown={key} onBlur={() => setAt(null)}>
        {/* The same smile as the line, as a shape that fades to the 0 axis: it ties to the wave's softness and encodes
            nothing new, so the line stays the exact reading. Fixed to the plot, not each segment, so equal heights match. */}
        <defs>
          <linearGradient id={fillId} gradientUnits="userSpaceOnUse" x1={0} x2={0} y1={T} y2={T + H}>
            <stop offset="0" className={styles.fillTop} />
            <stop offset="1" className={styles.fillBottom} />
          </linearGradient>
        </defs>
        {y.ticks.map((v) => (
          <g key={v}>
            <line x1={L} x2={W - R} y1={Y(v)} y2={Y(v)} className={v === y.lo ? styles.axis : styles.grid} />
            <text x={L - 6} y={Y(v) + 4} textAnchor="end" className={styles.tick}>{f2(v)}</text>
          </g>
        ))}
        {bs.map((b) => {
          const head = `Bit ${b.bit + 1}`;
          // A short form before dropping a line: a 38 s bit is about 55 px, too narrow for "neurotic" or "rated 0".
          const pick = (...forms: string[]) => forms.find((l) => l && fits(b, l)) ?? "";
          const lines = [
            b.mode ? pick(b.mode, `${b.mode.slice(0, 4)}.`) : "",
            b.level === null ? pick("unrated", "–") : pick(`rated ${b.level}`, String(b.level)),
          ].filter(Boolean);
          return (
            <g key={b.bit}>
              <rect x={X(b.x0) + 1} width={Math.max(0, X(b.x1) - X(b.x0) - 2)} y={T} height={H} className={styles.band} />
              <text x={X(b.x0) + 6} y={T - 40} className={styles.bandHead}>{fits(b, head) ? head : String(b.bit + 1)}</text>
              {lines.map((l, i) => <text key={l} x={X(b.x0) + 6} y={T - 26 + i * 13} className={styles.bandText}>{l}</text>)}
            </g>
          );
        })}
        {xt.map((v) => <text key={v} x={X(v)} y={T + H + 18} textAnchor="middle" className={styles.tick}>{clock(v)}</text>)}
        {segments(inside).map((seg, i) => (
          <g key={i}>
            <polygon points={[...seg.map((p) => `${X(p.x)},${Y(p.smile)}`), `${X(seg[seg.length - 1].x)},${Y(y.lo)}`, `${X(seg[0].x)},${Y(y.lo)}`].join(" ")}
              fill={`url("#${fillId}")`} />
            <polyline points={seg.map((p) => `${X(p.x)},${Y(p.smile)}`).join(" ")} className={styles.line} />
          </g>
        ))}
        {point && (
          <g>
            <line x1={X(point.x)} x2={X(point.x)} y1={T} y2={T + H} className={styles.cross} />
            <circle cx={X(point.x)} cy={Y(point.smile)} r={4} className={styles.dot} />
          </g>
        )}
        <rect x={L} y={T} width={W - L - R} height={H} fill="transparent" onPointerMove={move} onPointerLeave={() => setAt(null)} />
      </svg>
      <details className={styles.table}>
        <summary>Table view</summary>
        <table>
          <thead>
            <tr><th>Bit</th><th>Mode</th><th>Your rating</th><th>Avg smile</th><th>Peak</th><th>Face seen</th></tr>
          </thead>
          <tbody>
            {bs.map((b) => (
              <tr key={b.bit}>
                <td>{b.bit + 1}</td><td>{b.mode ?? "-"}</td><td>{ratingText(b)}</td>
                <td>{b.mean === null ? "no face" : f2(b.mean)}</td><td>{b.peak === null ? "" : f2(b.peak)}</td><td>{b.seconds.toFixed(1)} s</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </Frame>
  );
}

const ROW = 34;

function LearntChart({ modes }: { modes: ModeLearnt[] }) {
  const rows = useMemo(() => dumbbellRows(modes), [modes]);
  const [hot, setHot] = useState<{ i: number; x: number; y: number } | null>(null);
  const L = 100, R = 270, T = 8, B = 28;
  const all = rows.flatMap((r) => [r.before, r.after]);
  const x = axis(Math.min(...all) - 0.02, Math.max(...all) + 0.02, 5);
  const X = (v: number) => L + ((v - x.lo) / (x.hi - x.lo)) * (W - L - R);
  const H = T + rows.length * ROW + B;
  const r = hot ? rows[hot.i] : null;
  const show = (i: number, e: PointerEvent | { currentTarget: Element }) => {
    const box = e.currentTarget.closest("svg")!.getBoundingClientRect();
    const at = "clientX" in e ? { x: ((e.clientX - box.left) / box.width) * 100, y: ((e.clientY - box.top) / box.height) * 100 } : { x: 50, y: 50 };
    setHot({ i, ...at });
  };

  return (
    <Frame
      tip={hot && r && { x: hot.x, y: hot.y, head: r.mode, rows: [
        ["before", f2(r.before)], ["after", f2(r.after)],
        ["bits tried", `${r.bits}${r.learned < r.bits ? ` (${r.learned} rated)` : ""}`]] }}
    >
      <p className={styles.legend}>
        <span><i className={styles.keyBefore} /> before the show</span>
        <span><i className={styles.keyAfter} /> after the show</span>
      </p>
      <svg viewBox={`0 0 ${W} ${H}`} className={styles.svg} role="group" aria-label="Expected reward per mode, before and after the show">
        {x.ticks.map((v) => (
          <g key={v}>
            <line x1={X(v)} x2={X(v)} y1={T} y2={H - B} className={styles.grid} />
            <text x={X(v)} y={H - 10} textAnchor="middle" className={styles.tick}>{f2(v)}</text>
          </g>
        ))}
        {rows.map((m, i) => {
          const cy = T + i * ROW + ROW / 2;
          const moved = m.bits > 0;
          return (
            <g key={m.mode} tabIndex={0} aria-label={`${m.mode}: ${f2(m.before)} before, ${f2(m.after)} after, ${m.bits} bits tried`}
              onPointerMove={(e) => show(i, e)} onPointerLeave={() => setHot(null)} onFocus={(e) => show(i, e)} onBlur={() => setHot(null)}>
              <rect x={0} y={cy - ROW / 2} width={W} height={ROW} fill="transparent" />
              <text x={0} y={cy + 4} className={styles.rowLabel}>{m.mode}</text>
              <line x1={X(m.before)} x2={X(m.after)} y1={cy} y2={cy} className={styles.link} />
              <circle cx={X(m.before)} cy={cy} r={5} className={styles.before} />
              <circle cx={X(m.after)} cy={cy} r={5} className={styles.after} />
              <text x={W - R + 20} y={cy + 4} className={styles.value}>
                {moved ? `${f2(m.before)} → ${f2(m.after)} (${fDelta(m.delta)}) · ${m.bits} ${m.bits === 1 ? "bit" : "bits"}` : `${f2(m.after)} · not tried`}
              </text>
            </g>
          );
        })}
      </svg>
    </Frame>
  );
}

export default function ShowSummary({ summary }: { summary: Summary }) {
  const { learnt, face } = summary;
  if (!learnt && !face) return null;
  return (
    <div className={styles.root}>
      {face && (
        <section aria-labelledby="smile-h">
          <h2 id="smile-h">How you smiled</h2>
          <p className={styles.note}>
            Your smile (0 to 1, averaged over one second) through the show. Each band is one bit, with the rating you gave it and its mode.
          </p>
          <SmileChart rows={face.rows} spans={face.spans} bits={face.bits} />
        </section>
      )}
      {learnt && (
        <section aria-labelledby="learnt-h">
          <h2 id="learnt-h">What the robot learnt</h2>
          <p className={styles.note}>
            What it expects each mode to score in this room, from 0 to 1, before the show and after it. Only the bits you rated move it, and
            only their own mode.{" "}
            {DEMO
              ? "A mode is a style of joke, and it used your ratings to pick your later bits. Your ratings stay with it, so the next visitor's robot has learnt from your show too."
              : "\"Before\" already holds every earlier live show, so with many past shows one show moves a mode only a little; a mode with few past bits in this room can move a lot."}
          </p>
          <LearntChart modes={learnt} />
        </section>
      )}
    </div>
  );
}
