import type { FaceDelegate } from "./faceCapture";
import type { FaceRow } from "./faceWindow";

// Exp 54's guided face check (D-146). The backend's POST /face-check takes exactly what buildPayload returns.
export const HOLD_S = 5;
export const GET_READY_S = 2;
export const DROP_S = 1; // the analysis drops this much of each hold's start (settling into the face)
export const ROUNDS = 2;
// Plain on purpose: the first run's sentence was a joke and made the talking cue smile (dev-log 2026-12-09).
export const SENTENCE = "The next train leaves the station at nine, and the one after that comes at half past ten.";
// One unscored cue first, so the first scored cue isn't also the one where you learn the pace.
export const PRACTICE = "Practice, not scored: smile and keep it until the countdown ends";
export const HOLD_TIP = "Hold it until the countdown ends";
export const READY_TIP = "Relax your face.";

// The preview is mirrored, so the head cues say "your left" explicitly.
export const CUES = [
  { cue: "neutral", text: "Relax, face the screen, neutral face" },
  { cue: "slight_smile", text: "A slight smile, as at a mildly funny line" },
  { cue: "big_smile", text: "A big smile" },
  { cue: "laugh", text: "Laugh, a fake laugh is fine" },
  { cue: "talking", text: `Read this aloud: ${SENTENCE}` },
  { cue: "yawn", text: "Yawn, a fake yawn is fine" },
  { cue: "annoyed", text: "Look annoyed" },
  { cue: "bored", text: "Look bored, as if the show dragged" },
  { cue: "look_away", text: "Look at something to your side, away from the screen" },
  { cue: "hand_over_mouth", text: "Cover your mouth with your hand and smile behind it" },
  { cue: "head_left", text: "Turn your head to your left, about 20 to 30 degrees, and hold" },
  { cue: "head_right", text: "Turn your head to your right, about 20 to 30 degrees, and hold" },
  { cue: "head_up", text: "Tilt your head up, about 20 to 30 degrees, and hold" },
  { cue: "head_down", text: "Tilt your head down, about 20 to 30 degrees, and hold" },
] as const;

export type CueName = (typeof CUES)[number]["cue"];
export type Planned = { cue: CueName; round: number };
export type CueSpan = Planned & { t0: number; t1: number };

// mulberry32: small, seedable, and the same on every platform, so a logged seed replays the order.
function prng(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Every cue once per round, each round shuffled independently from the one seed. */
export function plan(seed: number, rounds: number = ROUNDS): Planned[] {
  const rand = prng(seed);
  const out: Planned[] = [];
  for (let round = 1; round <= rounds; round++) {
    const names: CueName[] = CUES.map((c) => c.cue);
    for (let i = names.length - 1; i > 0; i--) {
      const j = Math.floor(rand() * (i + 1));
      [names[i], names[j]] = [names[j], names[i]];
    }
    names.forEach((cue) => out.push({ cue, round }));
  }
  return out;
}

export function buildPayload(seed: number, delegate: FaceDelegate | null, cues: CueSpan[], rows: FaceRow[]) {
  return {
    check: { version: 1, hold_s: HOLD_S, drop_s: DROP_S, rounds: ROUNDS, seed, delegate },
    cues: cues.map(({ cue, round, t0, t1 }) => ({ cue, round, t0, t1 })),
    rows,
  };
}
