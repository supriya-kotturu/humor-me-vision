import { FaceLandmarker, FilesetResolver } from "@mediapipe/tasks-vision";
import { gazeAway, headPose, mouthGeometry, NO_FACE, type FaceFrame } from "./faceWindow";

export type WorkerIn =
  | { type: "init"; model: string; wasm: string; delegate: "CPU" | "GPU" }
  | { type: "frame"; bitmap: ImageBitmap; capturedAt: number; ts: number }
  // Debug view on: answer each frame with its landmarks too, for the on-screen preview (D-146 addendum).
  | { type: "landmarks"; on: boolean };
export type WorkerOut =
  | { type: "ready"; contours: number[] } // contours: landmark index pairs, flat, for drawing the face outline
  | { type: "init-failed"; message: string }
  | { type: "result"; capturedAt: number; frame: FaceFrame; ms: number; landmarks?: Float32Array }
  | { type: "error"; message: string };

// Numbers only go back; the bitmap is closed here and never drawn, encoded or posted (D-145). Landmarks (x, y) go back
// only while debug view is on, and stay in the tab: the browser draws them and never sends or stores them.
const ctx = self as unknown as {
  postMessage(m: WorkerOut): void;
  onmessage: ((e: MessageEvent<WorkerIn>) => void) | null;
};
let landmarker: FaceLandmarker | null = null;
let withLandmarks = false;

function toFrame(categories: { categoryName: string; score: number }[] | undefined, matrix?: ArrayLike<number>, geo?: ReturnType<typeof mouthGeometry>): FaceFrame {
  if (!categories) return { ...NO_FACE, present: false };
  const score = (name: string) => categories.find((c) => c.categoryName === name)?.score ?? 0;
  const pair = (name: string) => (score(`${name}Left`) + score(`${name}Right`)) / 2;
  return {
    ...(matrix ? headPose(matrix) : { yaw: 0, pitch: 0 }),
    ...(geo ?? { geo_width: 0, geo_lift: 0, geo_open: 0 }),
    brow_down: pair("browDown"),
    frown: pair("mouthFrown"),
    press: pair("mouthPress"),
    blink: pair("eyeBlink"),
    gaze_away: gazeAway(score),
    smile: (score("mouthSmileLeft") + score("mouthSmileRight")) / 2,
    // eyeSquint, not cheekSquint: MediaPipe's cheekSquint stayed under 1e-5 for a whole live show (D-145 addendum).
    squint: (score("eyeSquintLeft") + score("eyeSquintRight")) / 2,
    jaw: score("jawOpen"),
    present: true,
  };
}

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

ctx.onmessage = async ({ data }) => {
  if (data.type === "init") {
    try {
      landmarker = await FaceLandmarker.createFromOptions(await FilesetResolver.forVisionTasks(data.wasm), {
        baseOptions: { modelAssetPath: data.model, delegate: data.delegate },
        runningMode: "VIDEO",
        outputFaceBlendshapes: true,
        outputFacialTransformationMatrixes: true,
        numFaces: 1,
      });
      ctx.postMessage({ type: "ready", contours: FaceLandmarker.FACE_LANDMARKS_CONTOURS.flatMap((c) => [c.start, c.end]) });
    } catch (error) {
      ctx.postMessage({ type: "init-failed", message: message(error) });
    }
    return;
  }
  if (data.type === "landmarks") {
    withLandmarks = data.on;
    return;
  }
  const began = performance.now();
  try {
    if (!landmarker) throw new Error("frame before init");
    const result = landmarker.detectForVideo(data.bitmap, data.ts);
    const face = result.faceLandmarks[0];
    const landmarks = withLandmarks && face ? Float32Array.from(face.flatMap((p) => [p.x, p.y])) : undefined;
    ctx.postMessage({
      type: "result",
      capturedAt: data.capturedAt,
      // Computed here whether or not the debug view is on; only these three numbers leave, never the points (D-147).
      frame: toFrame(
        result.faceBlendshapes[0]?.categories,
        result.facialTransformationMatrixes[0]?.data,
        face && mouthGeometry(face, data.bitmap.width, data.bitmap.height),
      ),
      ms: performance.now() - began,
      ...(landmarks ? { landmarks } : {}),
    });
  } catch (error) {
    ctx.postMessage({ type: "error", message: message(error) });
  } finally {
    data.bitmap.close();
  }
};
