// Serves MediaPipe from this origin so the demo runs offline. `npm run face:model` fetches the model once; the WASM
// copy runs on install and before dev/build. Neither file is committed.
import { createHash } from "node:crypto";
import { cpSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";

const OUT = new URL("../public/mediapipe/", import.meta.url);
const MODEL_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";
const MODEL_SHA256 = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff";
mkdirSync(OUT, { recursive: true });

if (process.argv[2] === "model") {
  const target = new URL("face_landmarker.task", OUT);
  const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
  if (existsSync(target) && sha(readFileSync(target)) === MODEL_SHA256) {
    console.log("face model already present");
  } else {
    const bytes = Buffer.from(await (await fetch(MODEL_URL)).arrayBuffer());
    if (sha(bytes) !== MODEL_SHA256) throw new Error(`face model checksum mismatch (got ${sha(bytes)})`);
    writeFileSync(target, bytes);
    console.log("face model downloaded");
  }
} else {
  cpSync(new URL("../node_modules/@mediapipe/tasks-vision/wasm", import.meta.url), new URL("wasm", OUT), { recursive: true });
}
