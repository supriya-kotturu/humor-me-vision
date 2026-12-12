import type { FaceRow } from "./faceWindow";

// Numbers for the face monitor (D-146 addendum): what the detector reads, shown to the operator in this tab only.
export const BARS: { key: keyof FaceRow; label: string }[] = [
  { key: "smile", label: "smile" },
  { key: "squint", label: "squint" },
  { key: "jaw", label: "jaw" },
  { key: "brow_down", label: "brow down" },
  { key: "frown", label: "frown" },
  { key: "press", label: "press" },
  { key: "blink", label: "blink" },
  { key: "gaze_away", label: "gaze away" },
];

const clamp = (x: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, x));

// Fixed 0..1 axis, so two readings are comparable by eye.
export const barPercent = (score: number) => clamp(score, 0, 1) * 100;
export const formatScore = (score: number) => score.toFixed(2);

// Centred bar for a signed angle: the fill runs from the middle to the value, on a fixed -90..90 axis.
export function angleBar(deg: number): { left: number; width: number } {
  const pct = (clamp(deg, -90, 90) / 90) * 50;
  return { left: pct < 0 ? 50 + pct : 50, width: Math.abs(pct) };
}
export const formatAngle = (deg: number) => `${deg >= 0 ? "+" : "-"}${Math.abs(deg).toFixed(0)}°`;

// Bounding box of packed x, y landmarks, in 0..1.
export function landmarkBox(points: ArrayLike<number>) {
  let x0 = 1, y0 = 1, x1 = 0, y1 = 0;
  for (let i = 0; i + 1 < points.length; i += 2) {
    x0 = Math.min(x0, points[i]); x1 = Math.max(x1, points[i]);
    y0 = Math.min(y0, points[i + 1]); y1 = Math.max(y1, points[i + 1]);
  }
  return { x0, y0, x1, y1 };
}

export const bitLine = (mean: number | null) => `this bit so far: smile ${mean === null ? "no face seen" : `${formatScore(mean)} avg`}`;

// Is the camera finding a face while the show gets ready? From the presence of the last 5 s of face rows, so a
// checkpoint show isn't wasted on a face seen 7% of the time (D-145 addendum: counted shows need 90%).
export const PRESENCE_WINDOW_S = 5;
export type Presence = "found" | "partial" | "missing";
export function presenceState(present: boolean[]): Presence {
  const share = present.length ? present.filter(Boolean).length / present.length : 0;
  return share >= 0.9 ? "found" : share >= 0.5 ? "partial" : "missing";
}
export const PRESENCE_TEXT: Record<Presence, string> = {
  found: "Face found ✓",
  partial: "Face found only part of the time: check the light and sit in the middle of the frame",
  missing: "Face not found: check the light and sit in the middle of the frame",
};

// During the show: has the camera stopped seeing a face? Rows can keep coming with no face in them (another app or the
// OS took the camera and Chrome sends blank frames), or stop coming at all; both read as no face since the last one
// seen (live show 56e3b8290677 lost the face at 2:36 with no error, and nobody knew until the show ended).
export const FACE_LOST_S = 10;
export function faceLost(lastSeenMs: number | null, sinceMs: number, nowMs: number): boolean {
  return nowMs - (lastSeenMs ?? sinceMs) >= FACE_LOST_S * 1000;
}
export const FACE_LOST_TEXT = "No face for 10 s: check the camera, its shutter, or another app using it";
