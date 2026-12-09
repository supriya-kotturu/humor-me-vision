import type { FaceLandmarker } from "@mediapipe/tasks-vision";
import { summarizeWindow, type FaceFrame, type FaceRow } from "./faceWindow";

export type FaceDelegate = "CPU" | "GPU";
export type FaceStats = { fps: number; medianMs: number };

const ASSETS = "/mediapipe";
const FRAME_MS = 1000 / 15; // enough to average a 100 ms window; more only costs the CPU Kokoro needs
const WINDOW_MS = 100;
const STATS_MS = 1000;

export type FaceSinks = {
  onRow: (row: FaceRow) => void;
  onStats: (stats: FaceStats) => void;
  // Capture died mid-show (e.g. a lost GPU context); the camera is already released when this is called.
  onError: (error: unknown) => void;
};

const median = (xs: number[]) => (xs.length ? [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)] : 0);

function blendshapes(landmarker: FaceLandmarker, video: HTMLVideoElement): FaceFrame {
  const categories = landmarker.detectForVideo(video, performance.now()).faceBlendshapes[0]?.categories;
  if (!categories) return { smile: 0, squint: 0, jaw: 0, present: false };
  const score = (name: string) => categories.find((c) => c.categoryName === name)?.score ?? 0;
  return {
    smile: (score("mouthSmileLeft") + score("mouthSmileRight")) / 2,
    // eyeSquint, not cheekSquint: MediaPipe's cheekSquint stayed under 1e-5 for a whole live show (D-145 addendum).
    squint: (score("eyeSquintLeft") + score("eyeSquintRight")) / 2,
    jaw: score("jawOpen"),
    present: true,
  };
}

/**
 * Reads the operator's face in the browser (D-145): frames go to MediaPipe and are dropped, never drawn, encoded or
 * sent; only a numeric row per 100 ms leaves this function. Rejects when the model file or camera is unavailable.
 * Resolves to a stop function that releases the camera.
 */
export async function startFaceCapture(delegate: FaceDelegate, sinks: FaceSinks): Promise<() => void> {
  const model = `${ASSETS}/face_landmarker.task`;
  if (!(await fetch(model, { method: "HEAD" })).ok) throw new Error("the face model is missing: run `npm run face:model`");
  const { FaceLandmarker, FilesetResolver } = await import("@mediapipe/tasks-vision");
  const landmarker = await FaceLandmarker.createFromOptions(await FilesetResolver.forVisionTasks(`${ASSETS}/wasm`), {
    baseOptions: { modelAssetPath: model, delegate },
    runningMode: "VIDEO",
    outputFaceBlendshapes: true,
    numFaces: 1,
  });
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480 }, audio: false });
  } catch (error) {
    landmarker.close();
    throw error;
  }
  const video = document.createElement("video");
  const release = () => {
    stream.getTracks().forEach((track) => track.stop());
    video.srcObject = null;
    landmarker.close();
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

  let frames: FaceFrame[] = [];
  let costs: number[] = [];
  let seen = 0;
  let lastTime = -1;
  let windowStart = Date.now();
  let statsAt = windowStart;

  let stopped = false;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    clearInterval(grab);
    clearInterval(flush);
    release();
  };

  const grab = setInterval(() => {
    if (video.readyState < 2 || video.currentTime === lastTime) return;
    lastTime = video.currentTime;
    const began = performance.now();
    try {
      frames.push(blendshapes(landmarker, video));
    } catch (error) {
      stop(); // a throw here repeats every frame; stop once and say so rather than go silent
      sinks.onError(error);
      return;
    }
    costs.push(performance.now() - began);
    seen++;
  }, FRAME_MS);

  const flush = setInterval(() => {
    const end = Date.now();
    const row = summarizeWindow(frames, windowStart, end);
    if (row) sinks.onRow(row);
    frames = [];
    windowStart = end;
    if (end - statsAt >= STATS_MS) {
      sinks.onStats({ fps: (seen * 1000) / (end - statsAt), medianMs: median(costs) });
      costs = [];
      seen = 0;
      statsAt = end;
    }
  }, WINDOW_MS);

  return stop;
}
