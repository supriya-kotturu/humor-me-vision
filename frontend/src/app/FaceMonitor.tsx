"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import type { FaceStats } from "./faceCapture";
import { angleBar, bitLine, BARS, barPercent, formatAngle, formatScore, landmarkBox } from "./monitorBars";
import type { FaceRow } from "./faceWindow";
import styles from "./FaceMonitor.module.css";

const W = 240;
const H = 180; // the camera is 4:3

type Props = {
  stream: MediaStream;
  contours: number[];
  landmarks: RefObject<Float32Array | null>;
  row: FaceRow | null;
  bitMean: number | null;
  stats: FaceStats | null;
};

/**
 * Debug view's face monitor (D-146 addendum): the camera as a local, mirrored <video> with the detector's landmarks
 * drawn over it, and a bar per score. Invariant 2: it is only this tab's own stream; the canvas is write-only (no
 * read-back, no capture), and neither the picture nor the landmarks are sent, logged or stored.
 */
export default function FaceMonitor({ stream, contours, landmarks, row, bitMean, stats }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [drawMs, setDrawMs] = useState(0);

  useEffect(() => {
    const el = video.current;
    if (!el) return;
    el.srcObject = stream;
    el.play().catch(() => {}); // a preview that can't start must not break the show
    return () => {
      el.srcObject = null; // the tracks belong to the capture; its stop() releases the camera
    };
  }, [stream]);

  useEffect(() => {
    const ctx = canvas.current?.getContext("2d");
    if (!ctx) return;
    let raf = 0;
    let spent = 0;
    let frames = 0;
    let reportedAt = performance.now();
    const draw = () => {
      raf = requestAnimationFrame(draw);
      const began = performance.now();
      ctx.clearRect(0, 0, W, H);
      const pts = landmarks.current;
      if (pts) {
        ctx.lineWidth = 1;
        ctx.strokeStyle = "rgba(255,255,255,0.9)";
        ctx.beginPath();
        for (let i = 0; i + 1 < contours.length; i += 2) {
          const a = contours[i] * 2, b = contours[i + 1] * 2;
          ctx.moveTo(pts[a] * W, pts[a + 1] * H);
          ctx.lineTo(pts[b] * W, pts[b + 1] * H);
        }
        ctx.stroke();
        const { x0, y0, x1, y1 } = landmarkBox(pts);
        ctx.strokeStyle = "#4d9bf5";
        ctx.strokeRect(x0 * W, y0 * H, (x1 - x0) * W, (y1 - y0) * H);
      }
      spent += performance.now() - began;
      frames++;
      if (began - reportedAt >= 1000) {
        setDrawMs(spent / frames);
        spent = 0;
        frames = 0;
        reportedAt = began;
      }
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [landmarks, contours]);

  return (
    <aside className={styles.panel} aria-label="Face monitor">
      <div className={styles.view} style={{ width: W, height: H }}>
        {/* Mirrored like a mirror, so moving left moves the picture left; the canvas shares the flip. */}
        <div className={styles.mirror}>
          <video ref={video} muted playsInline width={W} height={H} />
          <canvas ref={canvas} width={W} height={H} />
        </div>
      </div>
      <p className={styles.line}>
        face {row?.present ? "✓" : "✗"}
        {stats && ` · worker ${stats.workerMs.toFixed(0)} ms · ${stats.fps.toFixed(1)} fps · draw ${drawMs.toFixed(1)} ms`}
      </p>
      <ul className={styles.bars}>
        {BARS.map(({ key, label }) => {
          const v = row ? (row[key] as number) : 0;
          return (
            <li key={key}>
              <span>{label}</span>
              <span className={styles.track}>
                <span className={styles.fill} style={{ width: `${barPercent(v)}%` }} />
              </span>
              <span className={styles.value}>{formatScore(v)}</span>
            </li>
          );
        })}
        {([["yaw", row?.yaw ?? 0], ["pitch", row?.pitch ?? 0]] as const).map(([label, deg]) => {
          const { left, width } = angleBar(deg);
          return (
            <li key={label}>
              <span>{label}</span>
              <span className={styles.track}>
                <span className={styles.centre} />
                <span className={styles.fill} style={{ left: `${left}%`, width: `${width}%` }} />
              </span>
              <span className={styles.value}>{formatAngle(deg)}</span>
            </li>
          );
        })}
      </ul>
      <p className={styles.line}>{bitLine(bitMean)}</p>
    </aside>
  );
}
