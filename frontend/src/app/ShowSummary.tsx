"use client";

import { useMemo, useState, type FocusEvent, type PointerEvent, type ReactNode } from "react";
import { axis, dumbbellRows, type ModeLearnt } from "./endCharts";
import styles from "./ShowSummary.module.css";

const W = 720;
const f2 = (x: number) => x.toFixed(2);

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
  const show = (i: number, e: PointerEvent<SVGGElement> | FocusEvent<SVGGElement>) => {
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
          return (
            <g key={m.mode} tabIndex={0} aria-label={`${m.mode}: ${f2(m.before)} before, ${f2(m.after)} after, ${m.bits} bits tried`}
              onPointerMove={(e) => show(i, e)} onPointerLeave={() => setHot(null)} onFocus={(e) => show(i, e)} onBlur={() => setHot(null)}>
              <rect x={0} y={cy - ROW / 2} width={W} height={ROW} fill="transparent" />
              <text x={0} y={cy + 4} className={styles.rowLabel}>{m.mode}</text>
              <line x1={X(m.before)} x2={X(m.after)} y1={cy} y2={cy} className={styles.link} />
              <circle cx={X(m.before)} cy={cy} r={5} className={styles.before} />
              <circle cx={X(m.after)} cy={cy} r={5} className={styles.after} />
              <text x={W - R + 20} y={cy + 4} className={styles.value}>
                {m.bits > 0
                  ? `${f2(m.before)} → ${f2(m.after)} (${m.delta >= 0 ? "+" : "−"}${f2(Math.abs(m.delta))}) · ${m.bits} ${m.bits === 1 ? "bit" : "bits"}`
                  : `${f2(m.after)} · not tried`}
              </text>
            </g>
          );
        })}
      </svg>
    </Frame>
  );
}

export default function ShowSummary({ learnt }: { learnt: ModeLearnt[] }) {
  return (
    <div className={styles.root}>
      <section aria-labelledby="learnt-h">
        <h2 id="learnt-h">What the robot learnt</h2>
        <p className={styles.note}>
          What it expects each mode to score in this room, from 0 to 1, before the show and after it. Only the bits you rated move it, and
          only their own mode. The first rated bit in a mode moves it a lot, because the robot starts with a weak guess: one or two bits
          mostly decide tonight&apos;s &quot;after&quot;.
        </p>
        <LearntChart modes={learnt} />
      </section>
    </div>
  );
}
