"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { startFaceCapture, type FaceDelegate, type FaceHandle } from "../faceCapture";
import type { FaceRow } from "../faceWindow";
import { buildPayload, CUES, GET_READY_S, HOLD_S, HOLD_TIP, plan, PRACTICE, READY_TIP, ROUNDS, type CueSpan, type Planned } from "../faceCheck";
import styles from "./page.module.css";

const API = "http://localhost:8000";
const TICK_MS = 100;

type Phase = { index: number; step: "ready" | "hold"; left: number }; // index -1 is the practice cue
type Status = "intro" | "starting" | "running" | "sending" | "done" | "error";

const textOf = (cue: string) => CUES.find((c) => c.cue === cue)?.text ?? cue;

/**
 * Exp 54's guided face check (D-146). Invariant 2: rows are numbers collected in memory and POSTed once at the end;
 * the preview is this tab's own stream in a local <video>, with no scores shown (seeing them changes the face you make).
 */
export default function FaceCheck() {
  const [status, setStatus] = useState<Status>("intro");
  const [message, setMessage] = useState("");
  const [delegate, setDelegate] = useState<FaceDelegate>("CPU");
  const [steps, setSteps] = useState<Planned[]>([]);
  const [phase, setPhase] = useState<Phase | null>(null);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [faceFound, setFaceFound] = useState(true);
  const video = useRef<HTMLVideoElement>(null);
  const handle = useRef<FaceHandle | null>(null);
  const run = useRef(0); // bumped to cancel the sequence in flight

  const release = useCallback(() => {
    run.current++;
    handle.current?.();
    handle.current = null;
    setStream(null);
    setPhase(null);
  }, []);
  useEffect(() => release, [release]);

  useEffect(() => {
    const el = video.current;
    if (!el || !stream) return;
    el.srcObject = stream;
    el.play().catch(() => {});
    return () => {
      el.srcObject = null; // the capture's stop() releases the camera
    };
  }, [stream]);

  const wait = (ms: number, token: number, onTick: (left: number) => void) =>
    new Promise<boolean>((resolve) => {
      const end = performance.now() + ms;
      const id = setInterval(() => {
        const left = end - performance.now();
        if (token !== run.current || left <= 0) {
          clearInterval(id);
          return resolve(token === run.current);
        }
        onTick(left / 1000);
      }, TICK_MS);
    });

  const start = async () => {
    const token = ++run.current;
    const seed = Math.floor(Math.random() * 2 ** 31);
    const order = plan(seed, ROUNDS);
    const rows: FaceRow[] = [];
    const spans: CueSpan[] = [];
    let holding = false;
    let sending = false;
    setSteps(order);
    setMessage("");
    setStatus("starting");
    try {
      const face = await startFaceCapture(delegate, {
        onRow: (row) => {
          rows.push(row);
          if (holding) setFaceFound(row.present);
        },
        onStats: () => {},
        onError: (error) => {
          if (token !== run.current) return;
          release();
          setMessage(`The camera or face reader stopped: ${error instanceof Error ? error.message : String(error)}`);
          setStatus("error");
        },
      });
      if (token !== run.current) return face(); // aborted while the camera opened
      handle.current = face;
      setStream(face.stream);
      setStatus("running");

      for (let index = -1; index < order.length; index++) {
        const secs = (step: Phase["step"]) => (left: number) => setPhase({ index, step, left });
        setPhase({ index, step: "ready", left: GET_READY_S });
        if (!(await wait(GET_READY_S * 1000, token, secs("ready")))) return;
        holding = true;
        setFaceFound(true); // don't carry the last hold's hint into this one
        const t0 = Date.now() / 1000; // the clock of the rows' `t`: epoch seconds
        setPhase({ index, step: "hold", left: HOLD_S });
        const finished = await wait(HOLD_S * 1000, token, secs("hold"));
        holding = false;
        if (!finished) return;
        if (index >= 0) spans.push({ ...order[index], t0, t1: Date.now() / 1000 });
      }

      release(); // camera off before the upload
      sending = true;
      setStatus("sending");
      const response = await fetch(`${API}/face-check`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildPayload(seed, delegate, spans, rows)),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail ?? body.error ?? body.message ?? `the server said ${response.status}`);
      setMessage(`Saved as ${body.id}: ${body.rows} rows, ${body.cues} cues.`);
      setStatus("done");
    } catch (error) {
      if (token !== run.current && !sending) return;
      release();
      setMessage(error instanceof Error ? error.message : String(error));
      setStatus("error");
    }
  };

  const stop = () => {
    release();
    setMessage("Stopped. Nothing was sent.");
    setStatus("intro");
  };

  const cue = phase ? (phase.index < 0 ? PRACTICE : textOf(steps[phase.index].cue)) : null;
  const next = phase?.step === "ready";
  const idle = status === "intro" || status === "done" || status === "error";

  return (
    <main className={styles.page}>
      <Link href="/" className={styles.back}>← Back to setup</Link>
      <h1>Face check (Exp 54)</h1>
      {idle && (
        <section className={styles.intro}>
          <p>
            It records numbers about your face, about 10 a second, while you follow {steps.length || CUES.length * ROUNDS} short
            prompts. No image is sent, stored or logged.
          </p>
          <p>It takes about 3.5 minutes. Sit as you would at a show, with your face in the frame.</p>
          <label>
            Face reader runs on{" "}
            <select value={delegate} onChange={(e) => setDelegate(e.target.value === "GPU" ? "GPU" : "CPU")}>
              <option value="CPU">CPU</option>
              <option value="GPU">GPU</option>
            </select>
          </label>
        </section>
      )}
      {message && <p className={status === "error" ? styles.error : styles.progress} role="status">{message}</p>}
      {idle && (
        <button type="button" className={styles.button} onClick={start}>
          {status === "intro" ? "Start the face check" : "Run it again"}
        </button>
      )}
      {status === "starting" && <p className={styles.progress}>Starting the camera…</p>}
      {status === "sending" && <p className={styles.progress}>Sending…</p>}
      {status === "running" && cue && phase && (
        <>
          <div className={styles.preview}>
            <video ref={video} muted playsInline />
          </div>
          <p className={styles.progress}>{phase.index < 0 ? "Practice" : `Cue ${phase.index + 1} of ${steps.length}`}</p>
          {next ? (
            <p className={styles.next}>{READY_TIP} Next: {cue}</p>
          ) : (
            <>
              <p className={styles.cue}>{cue}</p>
              <p className={styles.progress}>{HOLD_TIP}</p>
              <p className={styles.count} aria-live="off">{Math.ceil(phase.left)}</p>
              <p className={styles.hint}>{faceFound ? "" : "face not found"}</p>
            </>
          )}
          <div className={styles.row}>
            <button type="button" className={`${styles.button} ${styles.secondary}`} onClick={stop}>Stop (sends nothing)</button>
          </div>
        </>
      )}
    </main>
  );
}
