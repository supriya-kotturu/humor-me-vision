import { FaceLandmarker, FilesetResolver } from "@mediapipe/tasks-vision";
import type { FaceFrame } from "./faceWindow";

export type WorkerIn =
  | { type: "init"; model: string; wasm: string; delegate: "CPU" | "GPU" }
  | { type: "frame"; bitmap: ImageBitmap; capturedAt: number; ts: number };
export type WorkerOut =
  | { type: "ready" }
  | { type: "init-failed"; message: string }
  | { type: "result"; capturedAt: number; frame: FaceFrame; ms: number }
  | { type: "error"; message: string };

// Numbers only go back; the bitmap is closed here and never drawn, encoded or posted (D-145).
const ctx = self as unknown as {
  postMessage(m: WorkerOut): void;
  onmessage: ((e: MessageEvent<WorkerIn>) => void) | null;
};
let landmarker: FaceLandmarker | null = null;

function toFrame(categories: { categoryName: string; score: number }[] | undefined): FaceFrame {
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

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

ctx.onmessage = async ({ data }) => {
  if (data.type === "init") {
    try {
      landmarker = await FaceLandmarker.createFromOptions(await FilesetResolver.forVisionTasks(data.wasm), {
        baseOptions: { modelAssetPath: data.model, delegate: data.delegate },
        runningMode: "VIDEO",
        outputFaceBlendshapes: true,
        numFaces: 1,
      });
      ctx.postMessage({ type: "ready" });
    } catch (error) {
      ctx.postMessage({ type: "init-failed", message: message(error) });
    }
    return;
  }
  const began = performance.now();
  try {
    if (!landmarker) throw new Error("frame before init");
    const result = landmarker.detectForVideo(data.bitmap, data.ts);
    ctx.postMessage({
      type: "result",
      capturedAt: data.capturedAt,
      frame: toFrame(result.faceBlendshapes[0]?.categories),
      ms: performance.now() - began,
    });
  } catch (error) {
    ctx.postMessage({ type: "error", message: message(error) });
  } finally {
    data.bitmap.close();
  }
};
