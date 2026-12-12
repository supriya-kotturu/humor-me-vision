// One processed camera frame: blendshape scores in 0..1, or no face.
export type FaceFrame = {
  smile: number; squint: number; jaw: number; present: boolean;
  brow_down: number; frown: number; press: number; blink: number; gaze_away: number; // 0..1
  yaw: number; pitch: number; // degrees, -90..90
  // Geometric smile (D-147): mouth ratios from the landmarks, divided by a face size so camera distance cancels.
  geo_width: number; geo_lift: number; geo_open: number; // 0..2, -0.5..0.5, 0..1
};

// The `face` message the server accepts (D-145): numbers only, exactly these fields.
export type FaceRow = { type: "face"; t: number } & FaceFrame;

export const NO_FACE: Omit<FaceFrame, "present"> = {
  smile: 0, squint: 0, jaw: 0, brow_down: 0, frown: 0, press: 0, blink: 0, gaze_away: 0, yaw: 0, pitch: 0,
  geo_width: 0, geo_lift: 0, geo_open: 0,
};

/**
 * How far the eyes look away from straight ahead, 0..1: per eye the largest of the four look directions, then the
 * mean of the two eyes. The max ignores which way (in/out are mirrored between eyes and camera), so no sign to get wrong.
 */
export function gazeAway(score: (name: string) => number): number {
  const eye = (side: string) => Math.max(...["Out", "In", "Up", "Down"].map((d) => score(`eyeLook${d}${side}`)));
  return (eye("Left") + eye("Right")) / 2;
}

/**
 * Head yaw and pitch in degrees from MediaPipe's 4x4 facial transformation matrix (column-major, so R[r][c] =
 * m[c*4+r]). With R = Ry(yaw) * Rx(pitch): R[0][2] = sin(yaw)cos(pitch), R[2][2] = cos(yaw)cos(pitch), R[1][2] =
 * -sin(pitch). Hence yaw = atan2(R02, R22), pitch = atan2(-R12, hypot(R02, R22)); both ignore any uniform scale.
 * Signs follow the camera's frame and are not checked against a live head (D-146).
 */
export function headPose(m: ArrayLike<number>): { yaw: number; pitch: number } {
  const r02 = m[8], r12 = m[9], r22 = m[10];
  const deg = (rad: number) => Math.min(90, Math.max(-90, (rad * 180) / Math.PI));
  return { yaw: deg(Math.atan2(r02, r22)), pitch: deg(Math.atan2(-r12, Math.hypot(r02, r22))) };
}

// Standard MediaPipe face-mesh indices (the 478-point model's first 468 are the canonical mesh).
const MOUTH_LEFT = 61, MOUTH_RIGHT = 291, LIP_UPPER = 13, LIP_LOWER = 14, CHEEK_LEFT = 234, CHEEK_RIGHT = 454;
const FOREHEAD = 10, CHIN = 152;

/**
 * The geometric smile (D-147), from landmarks in normalised image coords. `w` and `h` are the frame size in pixels,
 * so x and y are measured in the same unit; without them a 4:3 frame would stretch every horizontal distance.
 * Distances are divided by the cheek-to-cheek width or forehead-to-chin height, which scale with the face as the
 * mouth does, so the ratios do not change with distance from the camera. z is not used: its scale is a model guess.
 *   geo_width = |mouth corners| / |cheeks|             a smile widens the mouth
 *   geo_lift  = (lip centre y - corner centre y) / face height; image y grows downward, so corners above the lip
 *               centre (a smile) give a positive value and drooping corners (a frown) a negative one
 *   geo_open  = |inner lips| / face height             talking and laughing open the mouth
 */
export function mouthGeometry(p: ArrayLike<{ x: number; y: number }>, w: number, h: number) {
  const dist = (a: number, b: number) => Math.hypot((p[a].x - p[b].x) * w, (p[a].y - p[b].y) * h);
  const height = dist(FOREHEAD, CHIN);
  const lipY = (p[LIP_UPPER].y + p[LIP_LOWER].y) / 2;
  const cornerY = (p[MOUTH_LEFT].y + p[MOUTH_RIGHT].y) / 2;
  return {
    geo_width: dist(MOUTH_LEFT, MOUTH_RIGHT) / dist(CHEEK_LEFT, CHEEK_RIGHT),
    geo_lift: ((lipY - cornerY) * h) / height,
    geo_open: dist(LIP_UPPER, LIP_LOWER) / height,
  };
}

export type StampedFrame = { capturedAt: number; frame: FaceFrame };

/**
 * Splits buffered frames at a window boundary by when they were captured, not when the worker answered, so
 * worker latency can't move a frame into the next window. Frames older than `startMs` came back after their
 * window was sent; they are dropped and counted as `late`, so the debug view shows them.
 */
export function takeWindow(buffer: StampedFrame[], startMs: number, endMs: number) {
  return {
    frames: buffer.filter((s) => s.capturedAt >= startMs && s.capturedAt < endMs).map((s) => s.frame),
    rest: buffer.filter((s) => s.capturedAt >= endMs),
    late: buffer.filter((s) => s.capturedAt < startMs).length,
  };
}

const clamp = (x: number) => Math.min(1, Math.max(0, x));

/**
 * Collapses the frames of one window into a row, or null when no frame was processed (a stalled camera must not
 * look like an absent face). `t` is the window's centre in epoch seconds, the same clock as the server's `at`, so
 * the gap between them is the lag. Averages cover the frames that had a face; below half the frames the row says
 * "not present" with exact zeros, which the server enforces.
 */
export function summarizeWindow(frames: FaceFrame[], startMs: number, endMs: number): FaceRow | null {
  if (frames.length === 0) return null;
  const seen = frames.filter((f) => f.present);
  const t = (startMs + endMs) / 2000;
  if (seen.length * 2 < frames.length) return { type: "face", t, ...NO_FACE, present: false };
  const mean = (pick: (f: FaceFrame) => number) => clamp(seen.reduce((sum, f) => sum + pick(f), 0) / seen.length);
  const angle = (pick: (f: FaceFrame) => number) =>
    Math.min(90, Math.max(-90, seen.reduce((sum, f) => sum + pick(f), 0) / seen.length));
  const ranged = (pick: (f: FaceFrame) => number, low: number, top: number) =>
    Math.min(top, Math.max(low, seen.reduce((sum, f) => sum + pick(f), 0) / seen.length));
  return {
    type: "face",
    t,
    smile: mean((f) => f.smile),
    squint: mean((f) => f.squint),
    jaw: mean((f) => f.jaw),
    brow_down: mean((f) => f.brow_down),
    frown: mean((f) => f.frown),
    press: mean((f) => f.press),
    blink: mean((f) => f.blink),
    gaze_away: mean((f) => f.gaze_away),
    yaw: angle((f) => f.yaw),
    pitch: angle((f) => f.pitch),
    geo_width: ranged((f) => f.geo_width, 0, 2),
    geo_lift: ranged((f) => f.geo_lift, -0.5, 0.5),
    geo_open: ranged((f) => f.geo_open, 0, 1),
    present: true,
  };
}

// A frame copy (createImageBitmap) can fail once under memory pressure, e.g. while the writer holds most of the GPU.
// Skip that frame; give up only after failures with no success for this long, so one bad frame doesn't end the
// show's face rows (live show 54ab8d6071e7 lost bits 4 to 8 to a single failure).
export const GRAB_GIVE_UP_MS = 3000;
export function grabFailed(failingSince: number | null, now: number): { failingSince: number; giveUp: boolean } {
  const since = failingSince ?? now;
  return { failingSince: since, giveUp: now - since >= GRAB_GIVE_UP_MS };
}
