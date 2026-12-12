// `npm run test:face`: summarizeWindow under Node's built-in TypeScript stripping, no dependencies.
import assert from "node:assert/strict";
const { summarizeWindow, takeWindow, gazeAway, headPose, mouthGeometry, NO_FACE } = await import("../src/app/faceWindow.ts");

const f = (smile, squint = 0, jaw = 0, present = true) => ({ ...NO_FACE, smile, squint, jaw, present });
const none = f(0, 0, 0, false);
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} != ${b}`);

assert.equal(summarizeWindow([], 0, 100), null);

const row = summarizeWindow([f(0.2, 0.4, 0.1), f(0.4, 0.6, 0.3)], 1000, 1100);
near(row.smile, 0.3);
near(row.squint, 0.5);
near(row.jaw, 0.2);
assert.equal(row.present, true);
near(row.t, 1.05); // centre of the window, in seconds

// averages skip the frames with no face
near(summarizeWindow([f(0.6), none, f(0.2)], 0, 100).smile, 0.4);

// exactly half present counts as present; less does not, and then everything is exactly zero
assert.equal(summarizeWindow([f(0.5), none], 0, 100).present, true);
assert.deepEqual(summarizeWindow([f(0.5, 0.5, 0.5), none, none], 0, 100), {
  type: "face", t: 0.05, ...NO_FACE, present: false,
});

// out-of-range scores are clamped
const wild = summarizeWindow([f(1.5, -0.2, 2)], 0, 100);
assert.deepEqual([wild.smile, wild.squint, wild.jaw], [1, 0, 1]);

// frames join the window they were captured in, however late the worker answered; too-late frames are dropped
const at = (capturedAt) => ({ capturedAt, frame: f(capturedAt) });
const split = takeWindow([at(99), at(120), at(250), at(100), at(205)], 100, 200);
assert.deepEqual(split.frames.map((x) => x.smile), [120, 100]);
assert.deepEqual(split.rest.map((x) => x.capturedAt), [250, 205]);
assert.equal(split.late, 1);

const { summarizeBit, median, readoutText } = await import("../src/app/smileReadout.ts");
const r = (smile, present = true) => ({ smile, present });
assert.equal(summarizeBit([]), null);
assert.equal(summarizeBit([r(0.9, false)]), null);
const bit = summarizeBit([r(0.1), r(0.5), r(0.9, false), r(0.3)]); // the absent row is ignored
near(bit.mean, 0.3);
near(bit.peak, 0.5);
assert.equal(bit.n, 3);
assert.equal(median([]), null);
near(median([0.3, 0.1, 0.2]), 0.2);
near(median([0.1, 0.3, 0.2, 0.4]), 0.25);
assert.equal(readoutText(2, null, 0.1), "Bit 3 smile: no face seen");
assert.equal(readoutText(0, bit, null), "Bit 1 smile: 0.30 avg · 0.50 peak · 0.3 s of face");
assert.equal(readoutText(0, bit, 0.04), "Bit 1 smile: 0.30 avg · 0.50 peak · 0.3 s of face · earlier bits 0.04");

// D-146: the extra features average like the others, angles included, over frames with a face
const g = (o) => ({ ...f(0.1), ...o });
const v2 = summarizeWindow([g({ brow_down: 0.2, yaw: -20, pitch: 10, blink: 1 }), none, g({ brow_down: 0.4, yaw: 40, pitch: 30 })], 0, 100);
near(v2.brow_down, 0.3); near(v2.yaw, 10); near(v2.pitch, 20); near(v2.blink, 0.5);
assert.deepEqual(summarizeWindow([g({ yaw: 120, frown: 2 })], 0, 100).yaw, 90);
assert.equal(summarizeWindow([g({ frown: 2 })], 0, 100).frown, 1);

// gaze: per eye the largest direction, then the mean of the eyes
const gz = (o) => (name) => o[name] ?? 0;
near(gazeAway(gz({})), 0);
near(gazeAway(gz({ eyeLookOutLeft: 0.6, eyeLookInRight: 0.2, eyeLookDownRight: 0.4 })), 0.5);
near(gazeAway(gz({ eyeLookUpLeft: 1, eyeLookUpRight: 1 })), 1);

// head pose from a known rotation R = Ry(yaw) Rx(pitch), column-major, with a uniform scale of 3 and a translation
const rot = (yawD, pitchD, scale = 1) => {
  const y = (yawD * Math.PI) / 180, p = (pitchD * Math.PI) / 180;
  const [cy, sy, cp, sp] = [Math.cos(y), Math.sin(y), Math.cos(p), Math.sin(p)];
  const R = [[cy, sy * sp, sy * cp], [0, cp, -sp], [-sy, cy * sp, cy * cp]];
  const m = new Float32Array(16);
  for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) m[c * 4 + r] = R[r][c] * scale;
  m[12] = 5; m[13] = -2; m[14] = -40; m[15] = 1;
  return m;
};
for (const [yw, pt] of [[0, 0], [30, 0], [-45, 10], [20, -35], [-80, 60]]) {
  for (const scale of [1, 3]) {
    const h = headPose(rot(yw, pt, scale));
    assert.ok(Math.abs(h.yaw - yw) < 1e-3 && Math.abs(h.pitch - pt) < 1e-3, `${yw},${pt}: ${h.yaw},${h.pitch}`);
  }
}
// D-147 geometric smile on a hand-built face in a 640x480 frame: cheeks 0.3..0.7 wide (256 px), forehead 0.2 to chin 0.8
// tall (288 px). Mouth corners 0.42..0.58 (102.4 px) at y=cornerY; inner lips at 0.63 and 0.65, so the lip centre is 0.64.
const W = 640, H = 480;
const face = (cornerY, lips = [0.63, 0.65], scale = 1) => {
  const pts = Array.from({ length: 478 }, () => ({ x: 0.5, y: 0.5 }));
  const set = (i, x, y) => (pts[i] = { x: 0.5 + (x - 0.5) * scale, y: 0.5 + (y - 0.5) * scale });
  set(234, 0.3, 0.5); set(454, 0.7, 0.5); set(10, 0.5, 0.2); set(152, 0.5, 0.8);
  set(61, 0.42, cornerY); set(291, 0.58, cornerY); set(13, 0.5, lips[0]); set(14, 0.5, lips[1]);
  return pts;
};
const smile = mouthGeometry(face(0.62), W, H);
near(smile.geo_width, 102.4 / 256);
near(smile.geo_lift, (0.02 * H) / (0.6 * H)); // corners 0.02 above the lip centre, over face height
near(smile.geo_open, (0.02 * H) / (0.6 * H));
assert.ok(smile.geo_lift > 0, "corners above the lip centre are positive");
const frown = mouthGeometry(face(0.66), W, H);
near(frown.geo_lift, (-0.02 * H) / (0.6 * H));
assert.ok(frown.geo_lift < 0, "corners below the lip centre are negative");
near(mouthGeometry(face(0.64), W, H).geo_lift, 0); // flat mouth
near(mouthGeometry(face(0.64, [0.64, 0.64]), W, H).geo_open, 0); // closed
// talking: mouth opens, corners stay level with the lip centre, so lift stays near 0 while open grows
const talk = mouthGeometry(face(0.64, [0.60, 0.68]), W, H);
near(talk.geo_lift, 0);
near(talk.geo_open, (0.08 * H) / (0.6 * H)); // 4x the smile's opening
// the same face at half size, and at a third, gives the same numbers: distance to the camera cancels
for (const k of [0.5, 1 / 3]) {
  const small = mouthGeometry(face(0.62, [0.63, 0.65], k), W, H);
  for (const key of ["geo_width", "geo_lift", "geo_open"]) near(small[key], smile[key]);
}
// pixel units, not raw 0..1: a square frame reads the same face with a different width ratio
near(mouthGeometry(face(0.62), 480, 480).geo_width, 0.16 / 0.4);

// windows average the geo fields over frames with a face, absent frames are skipped, and absent windows are zeros
const geo = (g) => ({ ...f(0.1), ...g });
const gw = summarizeWindow([geo({ geo_width: 0.4, geo_lift: 0.04, geo_open: 0.1 }), none, geo({ geo_width: 0.5, geo_lift: -0.02, geo_open: 0.3 })], 0, 100);
near(gw.geo_width, 0.45); near(gw.geo_lift, 0.01); near(gw.geo_open, 0.2);
assert.deepEqual([summarizeWindow([geo({ geo_lift: 0.9, geo_width: 3, geo_open: -1 })], 0, 100)].map((r) => [r.geo_lift, r.geo_width, r.geo_open])[0], [0.5, 2, 0]);
const gone = summarizeWindow([geo({ geo_lift: 0.1 }), none, none], 0, 100);
assert.deepEqual([gone.geo_width, gone.geo_lift, gone.geo_open], [0, 0, 0]);
assert.equal(Object.is(gone.geo_lift, -0), false);
console.log("geometric smile ok");
console.log("face window ok");

// End screen data (D-145 addendum)
const ss = await import("../src/app/endCharts.ts");
const fs = (t, smile, present = true) => ({ t, smile, present });

// smoothing averages the rows within +-0.5 s that had a face, and skips rows with none
const sm = ss.smooth([fs(10, 0), fs(10.1, 0.3), fs(10.2, 0.6), fs(10.3, 0.9, false), fs(12, 0.4)], 10);
assert.equal(sm.length, 4);
near(sm[1].smile, 0.3);
near(sm[3].smile, 0.4);
near(sm[1].x, 0.1);
assert.deepEqual(ss.smooth([fs(1, 0.5, false)], 0), []);
assert.equal(ss.segments(sm).length, 2); // the 1.7 s without a face is a gap, not a line through it
assert.equal(ss.segments([]).length, 0);

// bands: one per bit that has both ends, labelled from the end message
const rows = [fs(10, 0.2), fs(10.5, 0.4), fs(21, 0.8), fs(21.5, 0.0, false)];
const bs = ss.bands(
  [{ bit: 1, start: 20, end: 30 }, { bit: 0, start: 10, end: 20 }, { bit: 2, start: 30, end: 30 }],
  [{ bit: 0, mode: "cynic", level: 2, key: "K" }],
  rows, 10,
);
assert.deepEqual(bs.map((b) => b.bit), [0, 1]); // sorted, the empty span dropped
assert.deepEqual([bs[0].mode, bs[0].level, bs[0].key, bs[1].mode], ["cynic", 2, "K", null]);
near(bs[0].mean, 0.3); near(bs[0].peak, 0.4); near(bs[0].x1, 10); near(bs[1].mean, 0.8);
assert.equal(ss.bandAt(bs, 10).bit, 1);
assert.equal(ss.bandAt(bs, 25), null);

// hover finds the nearest point; axes use round numbers
assert.equal(ss.nearest([{ x: 0, smile: 0 }, { x: 5, smile: 1 }, { x: 9, smile: 0 }], 6), 1);
assert.equal(ss.nearest([], 6), -1);
assert.equal(ss.clock(75), "1:15");
const a1 = ss.axis(0, 0.42);
assert.deepEqual([a1.lo, a1.hi, a1.ticks.length], [0, 0.5, 6]);
const ax = ss.axis(0.43, 0.61);
assert.ok(ax.lo <= 0.43 && ax.hi >= 0.61 && ax.ticks[0] === ax.lo);

// dumbbell rows: best expected reward first; an untried mode has delta exactly 0
const dm = ss.dumbbellRows([
  { mode: "a", before: 0.4, after: 0.4, bits: 0, learned: 0 },
  { mode: "b", before: 0.5, after: 0.62, bits: 2, learned: 2 },
]);
assert.deepEqual(dm.map((m) => m.mode), ["b", "a"]);
assert.equal(dm[1].delta, 0);

// the end message: a malformed or missing field is dropped, never drawn
const learntOk = { modes: [{ mode: "a", before: 0.4, after: 0.5, bits: 1, learned: 1 }] };
assert.equal(ss.parseEnd({ learnt: learntOk }).learnt.length, 1);
assert.equal(ss.parseEnd({}).learnt, null);
assert.deepEqual(ss.parseEnd({}).bits, []);
assert.equal(ss.parseEnd({ learnt: { modes: [{ mode: "a", before: "x" }] } }).learnt, null);
assert.deepEqual(ss.parseEnd({ bits: [{ bit: 0, mode: "cynic", level: 3, key: "W" }, { nope: 1 }] }).bits, [
  { bit: 0, mode: "cynic", level: 3, key: "W" },
]);
// without the server's per-bit list the ratings come from the keys the browser saw, and carry no mode
assert.deepEqual([...ss.ratedBits(new Map([[2, "K"], [0, "D"]]), []).map((b) => [b.bit, b.mode, b.level])], [[0, null, 0], [2, null, 2]]);
assert.equal(ss.ratedBits(new Map([[0, "K"]]), [{ bit: 0, mode: "cynic", level: 3, key: "W" }])[0].mode, "cynic");
console.log("end screen data ok");

// setup presets: a preset sets the face and the rating rule, nothing else
const sp = await import("../src/app/setupPresets.ts");
assert.deepEqual(sp.PRESETS.face, { face: true, rateLines: false });
assert.deepEqual(sp.PRESETS.classic, { face: false, rateLines: true });
assert.deepEqual(Object.keys(sp.PRESETS).sort(), ["classic", "face"]);
assert.equal(sp.DEFAULT_PRESET, "face");
console.log("setup presets ok");

// debug view's face monitor: fixed axes, centred angle bar, box, running line
const fm = await import("../src/app/monitorBars.ts");
assert.deepEqual([fm.barPercent(0.5), fm.barPercent(-1), fm.barPercent(3)], [50, 0, 100]);
assert.equal(fm.formatScore(0.456), "0.46");
assert.deepEqual(fm.angleBar(45), { left: 50, width: 25 });
assert.deepEqual(fm.angleBar(-90), { left: 0, width: 50 });
assert.deepEqual(fm.angleBar(400), { left: 50, width: 50 });
assert.equal(fm.formatAngle(-12.4), "-12°");
assert.equal(fm.formatAngle(0), "+0°");
assert.deepEqual(fm.landmarkBox([0.2, 0.3, 0.6, 0.1, 0.4, 0.9]), { x0: 0.2, y0: 0.1, x1: 0.6, y1: 0.9 });
assert.equal(fm.bitLine(0.456), "this bit so far: smile 0.46 avg");
assert.equal(fm.bitLine(null), "this bit so far: smile no face seen");
console.log("face monitor ok");

// face-found status while the show gets ready
assert.equal(fm.presenceState([]), "missing");
assert.equal(fm.presenceState([...Array(9).fill(true), false]), "found"); // exactly 90%
assert.equal(fm.presenceState([...Array(8).fill(true), false, false]), "partial");
assert.equal(fm.presenceState([true, false]), "partial"); // exactly 50%
assert.equal(fm.presenceState([true, false, false]), "missing");
console.log("face presence ok");

const fc = await import("../src/app/faceCheck.ts");
const names = fc.CUES.map((c) => c.cue);
assert.equal(names.length, 14);
const p1 = fc.plan(7, 2);
assert.deepEqual(p1, fc.plan(7, 2)); // same seed, same order
assert.equal(p1.length, 28);
for (const round of [1, 2]) {
  assert.deepEqual(p1.filter((s) => s.round === round).map((s) => s.cue).sort(), [...names].sort());
}
assert.notDeepEqual(p1.map((s) => s.cue), fc.plan(8, 2).map((s) => s.cue));
const spans = p1.slice(0, 2).map((s, i) => ({ ...s, t0: i, t1: i + 5 }));
const payload = fc.buildPayload(7, "CPU", spans, [{ type: "face", t: 1 }]);
assert.deepEqual(Object.keys(payload), ["check", "cues", "rows"]);
assert.deepEqual(Object.keys(payload.check), ["version", "hold_s", "drop_s", "rounds", "seed", "delegate"]);
assert.deepEqual(Object.keys(payload.cues[0]), ["cue", "round", "t0", "t1"]);
assert.equal(payload.rows[0].type, "face");
assert.doesNotMatch(fc.SENTENCE, /joke|robot|funny|bar\b|laugh/i); // the talking cue must not invite a smile
assert.ok(!names.includes("practice")); // the practice cue is never scored or sent
console.log("face check ok");
const rk = await import("../src/app/reactionKeys.ts");
assert.equal(rk.ratingAfterWait("saving"), "unconfirmed"); // a lost reply frees the end screen
for (const r of ["ask", "saved", "skipped", "unconfirmed", null]) assert.equal(rk.ratingAfterWait(r), r);
assert.equal(rk.ratingOnSaved("unconfirmed"), "saved"); // a late reply still counts
assert.equal(rk.ratingOnSaved("saving"), "saved");
assert.equal(rk.ratingOnSaved("skipped"), "skipped");
console.log("rating wait ok");
const sp2 = await import("../src/app/setupPresets.ts");
assert.equal(sp2.FACE_LIMITS.length, 4);
assert.ok(sp2.FACE_LIMITS.some((l) => /talk/.test(l)), "the talking limit (Exp 54 bar b) is stated");
console.log("face limits ok");

const fw2 = await import("../src/app/faceWindow.ts");
assert.deepEqual(fw2.grabFailed(null, 1000), { failingSince: 1000, giveUp: false }); // one bad frame is skipped
assert.equal(fw2.grabFailed(1000, 1000 + fw2.GRAB_GIVE_UP_MS - 1).giveUp, false);
assert.equal(fw2.grabFailed(1000, 1000 + fw2.GRAB_GIVE_UP_MS).giveUp, true); // 3 s of failures in a row stops it
console.log("frame retry ok");

const mb2 = await import("../src/app/monitorBars.ts");
assert.equal(mb2.faceLost(null, 0, 9_999), false); // no face yet, but under 10 s since capture started
assert.equal(mb2.faceLost(null, 0, 10_000), true); // rows that never had a face, or stopped coming
assert.equal(mb2.faceLost(50_000, 0, 59_999), false);
assert.equal(mb2.faceLost(50_000, 0, 60_000), true); // 10 s since the last face seen
console.log("face lost ok");
