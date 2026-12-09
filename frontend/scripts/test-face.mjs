// `npm run test:face`: summarizeWindow under Node's built-in TypeScript stripping, no dependencies.
import assert from "node:assert/strict";
const { summarizeWindow, takeWindow } = await import("../src/app/faceWindow.ts");

const f = (smile, squint = 0, jaw = 0, present = true) => ({ smile, squint, jaw, present });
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
  type: "face", t: 0.05, smile: 0, squint: 0, jaw: 0, present: false,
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
console.log("face window ok");
