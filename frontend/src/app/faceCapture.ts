import { grabFailed, summarizeWindow, takeWindow, type FaceRow, type StampedFrame } from "./faceWindow";
import type { WorkerIn, WorkerOut } from "./face.worker";

export type FaceDelegate = "CPU" | "GPU";
// workerMs: model time per frame, off the main thread. mainMs: what each grab costs the main thread. dropped: grab
// ticks skipped because the worker was still busy. late: answers that came back after their window was sent.
// cameraGaps: times the camera delivered no new frame for over CAMERA_GAP_MS.
export type FaceStats = { fps: number; workerMs: number; mainMs: number; dropped: number; late: number; cameraGaps: number };

const ASSETS = "/mediapipe";
const FRAME_MS = 1000 / 15; // enough to average a 100 ms window; more only costs the CPU Kokoro needs
const WINDOW_MS = 100;
const HOLD_MS = 100; // a window is summarised this long after it closes, so frames still in the worker land in it
// In a live show (2daa99735319) 1.6% of windows were empty while the writer and Kokoro ran, with only 2 drops and no
// late rows, so the camera, not the worker, stopped delivering frames. Count those gaps rather than guess again.
const CAMERA_GAP_MS = 200;
const STATS_MS = 1000;
const STALL_MS = 3000; // well past the ~1 s first GPU frame, so a slow start isn't called a hang

export type FaceSinks = {
  onRow: (row: FaceRow) => void;
  onStats: (stats: FaceStats) => void;
  // Capture died mid-show (e.g. a lost GPU context); the camera is already released when this is called.
  onError: (error: unknown) => void;
  // Debug view only (D-146 addendum): the face's landmarks as packed x, y in 0..1, or null with no face. Never sent or kept.
  onLandmarks?: (points: Float32Array | null) => void;
};

// What debug view draws from: the camera stream (shown mirrored in this tab only) and the outline's index pairs.
export type FaceHandle = (() => void) & { stream: MediaStream; contours: number[]; setLandmarks: (on: boolean) => void };

const median = (xs: number[]) => (xs.length ? [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)] : 0);

/**
 * Reads the operator's face (D-145): each frame goes to a worker running MediaPipe and is closed there, never
 * drawn, encoded or sent back (the debug preview is the camera stream in a local <video>, not these frames); only a numeric row per 100 ms leaves this function. Rejects when the model file,
 * worker or camera is unavailable. Resolves to a stop function that releases the camera and ends the worker.
 */
export async function startFaceCapture(delegate: FaceDelegate, sinks: FaceSinks): Promise<FaceHandle> {
  const model = `${ASSETS}/face_landmarker.task`;
  if (!(await fetch(model, { method: "HEAD" })).ok) throw new Error("the face model is missing: run `npm run face:model`");

  // Classic, not `{ type: "module" }`: MediaPipe's wasm loader needs importScripts, which module workers lack.
  const worker = new Worker(new URL("./face.worker.ts", import.meta.url));
  const post = (m: WorkerIn, transfer: Transferable[] = []) => worker.postMessage(m, transfer);
  let onFail: (error: unknown) => void = () => {};
  worker.onerror = (e) => onFail(new Error(e.message || "the face worker crashed"));
  worker.onmessageerror = () => onFail(new Error("the face worker sent an unreadable message"));
  let contours: number[] = [];
  try {
    await new Promise<void>((resolve, reject) => {
      onFail = reject;
      worker.onmessage = ({ data }: MessageEvent<WorkerOut>) => {
        if (data.type === "ready") {
          contours = data.contours;
          resolve();
        }
        else if (data.type === "init-failed") reject(new Error(data.message));
      };
      post({
        type: "init",
        model: new URL(model, location.href).href,
        wasm: new URL(`${ASSETS}/wasm`, location.href).href,
        delegate,
      });
    });
  } catch (error) {
    worker.terminate();
    throw error;
  }

  // A crash while the camera opens would otherwise be lost: the init promise has already settled.
  let early: unknown = null;
  onFail = (error) => (early ??= error);

  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480 }, audio: false });
  } catch (error) {
    worker.terminate();
    throw error;
  }
  const video = document.createElement("video");
  const release = () => {
    stream.getTracks().forEach((track) => track.stop());
    video.srcObject = null;
    worker.terminate();
  };
  video.muted = true;
  video.playsInline = true;
  video.srcObject = stream;
  try {
    await video.play();
  } catch (error) {
    release(); // the camera light must go off whenever capture is not running
    throw error;
  }

  let buffer: StampedFrame[] = [];
  let workerCosts: number[] = [];
  let mainCosts: number[] = [];
  let seen = 0;
  let dropped = 0;
  let late = 0;
  let cameraGaps = 0;
  let frameAt = performance.now();
  let inGap = false;
  let grabFailingSince: number | null = null; // first failed frame copy since the last good one
  let inFlight = false; // one frame at a time: a queue would only add lag behind a slow model
  let sentAt = 0;
  let lastTime = -1;
  let windowStart = Date.now();
  let statsAt = windowStart;

  let wantLandmarks = false;
  let stopped = false;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    clearInterval(grab);
    clearInterval(flush);
    release();
  };
  const fail = (error: unknown) => {
    if (stopped) return;
    stop(); // a failure repeats every frame; stop once and say so rather than go silent
    sinks.onError(error);
  };
  worker.onmessage = ({ data }: MessageEvent<WorkerOut>) => {
    if (stopped) return;
    if (data.type === "error") return fail(new Error(data.message));
    if (data.type !== "result") return;
    inFlight = false;
    buffer.push({ capturedAt: data.capturedAt, frame: data.frame });
    if (wantLandmarks) sinks.onLandmarks?.(data.landmarks ?? null);
    workerCosts.push(data.ms);
    seen++;
  };

  const grab = setInterval(async () => {
    if (video.readyState < 2 || video.currentTime === lastTime) {
      if (!inGap && performance.now() - frameAt > CAMERA_GAP_MS) {
        inGap = true;
        cameraGaps++;
      }
      return;
    }
    frameAt = performance.now();
    inGap = false;
    if (inFlight) {
      // A hung worker would otherwise drop every grab and the rows would just stop, with "camera on" still up.
      if (performance.now() - sentAt > STALL_MS) fail(new Error("the face worker stopped answering"));
      dropped++;
      return;
    }
    lastTime = video.currentTime;
    inFlight = true;
    const began = performance.now();
    sentAt = began;
    const capturedAt = Date.now();
    try {
      const bitmap = await createImageBitmap(video);
      if (stopped) return bitmap.close();
      post({ type: "frame", bitmap, capturedAt, ts: performance.now() }, [bitmap]);
      mainCosts.push(performance.now() - began);
      grabFailingSince = null;
    } catch (error) {
      inFlight = false; // nothing reached the worker, so the next tick may try again
      dropped++;
      const g = grabFailed(grabFailingSince, performance.now());
      grabFailingSince = g.failingSince;
      if (g.giveUp) fail(error);
    }
  }, FRAME_MS);

  const flush = setInterval(() => {
    const now = Date.now();
    while (now - HOLD_MS >= windowStart + WINDOW_MS) {
      const end = windowStart + WINDOW_MS;
      const { frames, rest, late: tooLate } = takeWindow(buffer, windowStart, end);
      buffer = rest;
      late += tooLate;
      const row = summarizeWindow(frames, windowStart, end);
      if (row) sinks.onRow(row);
      windowStart = end;
    }
    if (now - statsAt >= STATS_MS) {
      sinks.onStats({ fps: (seen * 1000) / (now - statsAt), workerMs: median(workerCosts), mainMs: median(mainCosts), dropped, late, cameraGaps });
      workerCosts = [];
      mainCosts = [];
      seen = 0;
      dropped = 0;
      late = 0;
      cameraGaps = 0;
      statsAt = now;
    }
  }, WINDOW_MS);

  onFail = fail;
  if (early) fail(early);

  return Object.assign(stop, {
    stream,
    contours,
    setLandmarks: (on: boolean) => {
      wantLandmarks = on;
      if (!stopped) post({ type: "landmarks", on });
    },
  });
}
