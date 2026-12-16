# Smile as reward: the computer-vision project

Can a webcam read the operator's smile and stand in for the key they press after each bit? This is the
computer-vision part of humor-me, built for a CV course on top of the RL agent. It reads the face in the
browser and sends only numbers, never an image.

**Short answer: not yet.** A simple mouth-width ratio tells a smile from talking much better than MediaPipe's
own smile score, but a per-bit smile level does not yet agree with the operator well enough to replace the keys.
The keys stay the reward.

## Results

| Question | Result | Detail |
|---|---|---|
| Does MediaPipe's smile tell a slight smile from talking? | No: it reads 35-42% of talking as a smile (bar: at most 10%) | [Exp 54, Exp 56](metrics.md#our-geometric-smile-against-mediapipes-exp-56) |
| Does a smile built from face geometry do better? | Mouth width cuts that by 33-36 points with no clear loss on slight smiles; mouth-corner lift fails | [Exp 56](metrics.md#our-geometric-smile-against-mediapipes-exp-56) |
| Does a per-bit smile level agree with the operator's ratings? | Kappa 0.55, but the low end of its range (0.34) misses the 0.6 bar | [Exp 53](metrics.md#does-the-face-map-agree-with-the-operators-bit-ratings-exp-53) |
| Which features carry the signal? | Mostly the smile's peak (exploratory) | [Exp 55](metrics.md#which-features-carry-the-face-maps-signal-exp-55-exploratory) |

## How it works

1. **Browser.** MediaPipe Face Landmarker runs in a Web Worker. Each frame is read and closed there.
2. **Numbers only.** About 10 rows a second go to the backend: smile, eye squint, jaw, brows, blink, gaze, head
   pose, and three mouth ratios (mouth width, mouth-corner lift, lip opening). No image or raw landmark leaves the browser.
3. **Per bit.** The backend measures each bit's smile against the operator's neutral face and turns it into a
   0-3 level with a small model fitted to their own ratings.

One-slide overview of the project and these results: [can-smile-be-used-as-reward.pptx](slides/can-smile-be-used-as-reward.pptx).

More: [face-reward wiki page](wiki/face-reward.md). Why each choice was made: D-145, D-146, D-147 in the
[decision log](decisions.md).

## Run it

- Download the face model once: `cd frontend && npm run face:model`.
- Guided face check (hold 14 expressions on cue): start the app and open `http://localhost:3000/face-check`.
- Re-score the experiments from local logs:
  `python -m sim.face_check --record`, `python -m sim.face_geo --record`,
  `python -m sim.face_reward --record`, `python -m sim.feature_ablation --record`.
- Charts and claim checks: the Exp 53-56 sections of [decision-plot.ipynb](../notebooks/decision-plot.ipynb) and
  [decisions-live.ipynb](../notebooks/decisions-live.ipynb).
