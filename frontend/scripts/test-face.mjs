// `npm run test:face`: summarizeWindow under Node's built-in TypeScript stripping, no dependencies.
import assert from "node:assert/strict";
const { summarizeWindow } = await import("../src/app/faceWindow.ts");

const f = (smile, cheek = 0, jaw = 0, present = true) => ({ smile, cheek, jaw, present });
const none = f(0, 0, 0, false);
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} != ${b}`);

assert.equal(summarizeWindow([], 0, 100), null);

const row = summarizeWindow([f(0.2, 0.4, 0.1), f(0.4, 0.6, 0.3)], 1000, 1100);
near(row.smile, 0.3);
near(row.cheek, 0.5);
near(row.jaw, 0.2);
assert.equal(row.present, true);
near(row.t, 1.05); // centre of the window, in seconds

// averages skip the frames with no face
near(summarizeWindow([f(0.6), none, f(0.2)], 0, 100).smile, 0.4);

// exactly half present counts as present; less does not, and then everything is exactly zero
assert.equal(summarizeWindow([f(0.5), none], 0, 100).present, true);
assert.deepEqual(summarizeWindow([f(0.5, 0.5, 0.5), none, none], 0, 100), {
  type: "face", t: 0.05, smile: 0, cheek: 0, jaw: 0, present: false,
});

// out-of-range scores are clamped
const wild = summarizeWindow([f(1.5, -0.2, 2)], 0, 100);
assert.deepEqual([wild.smile, wild.cheek, wild.jaw], [1, 0, 1]);
console.log("face window ok");
