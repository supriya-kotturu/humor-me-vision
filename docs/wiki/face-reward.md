# Face reward

**Where it fits:** the bit reward. Today the operator presses a key to rate each bit (D-136). D-145 lets a webcam read the
operator's face instead, so they can just watch. **Used in:** the backend's per-bit reward, Exp 53, and the rating-only shows.
Exp 53 failed, so nothing here is live. Terms are in the [glossary](glossary.md).

## The idea

The operator is the only audience. If their smile tracks how funny a bit was, a smile score can stand in for the rating.
The reward stays one number per bit, on the same 0 to 3 scale, and a key press still wins over the face.

## What the browser reads

MediaPipe's Face Landmarker runs in the browser and gives 52 **blendshapes** per frame: numbers from 0 to 1 for each face
movement. We keep three groups: `mouthSmile` (left, right), `eyeSquint` (left, right) and `jawOpen`. A **Duchenne smile**
lifts the cheeks and narrows the eyes as well as moving the mouth, so the squint number helps tell a real smile from a
polite one. MediaPipe also has `cheekSquint`, but it read about 0 for a whole live show, so we don't use it.

The model runs in a **Web Worker**, not on the page's main thread. It took 40 ms a frame on the CPU, which would have
stalled Kokoro audio and the operator's key presses. The page sends each camera frame to the worker, which reads the
numbers, closes the frame and sends back only the numbers. If the worker is still busy, that frame is skipped.

## More numbers for Exp 54 (D-146)

Smile alone can't tell a bored face from a neutral one. The worker now also sends `brow_down`, `frown`, `press`, `blink`
and `gaze_away` (all 0 to 1), plus head `yaw` and `pitch` in degrees. They are only numbers, from the same model call.
They are logged, not used in the reward: Exp 54 checks whether they predict yawn, annoyed or bored, and whether a slight
smile still beats neutral while talking stays low.

## What the face check found (Exp 54)

The operator held 14 faces for 5 s each, twice, in two runs. Run 1 had a flaw (the talking sentence was a joke), so run 2 is the
one to trust. A slight smile read above the neutral face in 75% and 90% of windows (bar: 90%). Talking read above it in 31% and 56%
(bar: at most 10%), so the smile bars are not met. Head turns read cleanly: your left is +yaw, up is -pitch. Other faces: a yawn looks
like a smile, a hand over the mouth hides one, annoyed shows only the brows, bored looks neutral, and big smile and laugh read alike.

We kept smile as built. Smiling while talking reads as a smile, and that is a known limit. In the 4 counted shows the jaw moves in at
most 3% of smiling rows, so it barely touches Exp 53's data. If it ever matters, a jaw-movement gate is the fallback; it was chosen
after seeing the data and costs about a quarter of laugh windows. Why: [D-146](../agent/decisions-detail.md#d-146).

## How a bit's face becomes a level

`backend/app/face.py` (PR 5, built before Exp 53 and not live). It takes the face rows of one show and does three things.

1. **Baseline.** Median smile and squint of the first 20 s with a face. If that window is mostly empty, or the viewer was already smiling, it uses the whole show's median instead and says so.
2. **Features per bit.** For each bit's audio plus 3 s: mean and peak smile above baseline, the share of rows over the smile line, how many times a smile started, how many of those rows also squint, a **neighbour delta** (this bit against the bits next to it, for a smile that fades over a show), and the longest **laugh run**. A bit with a face in under 70% of its rows gets none.
3. **Level.** Levels 0 to 2 come from two small logistic fits to the operator's own ratings. Level 3 is a fixed rule: a laugh run of 2 s or more. No bit has been rated 3, so the rule can't be checked yet. Reward is level / 3.

Exp 53 scores this leave-one-show-out. The features and constants were fixed before it, with no agreement computed on real logs. Why: [D-145](../agent/decisions-detail.md#d-145).

**Result (Exp 53, 2026-12-11): it failed.** On 10 shows (80 bits) the map's level matched the operator's rating with weighted kappa 0.55 and agreed on laugh or no laugh for 70% of bits. The low ends of the confidence intervals, which are what count, were 0.34 (bar 0.6) and 59% (bar 80%). Always guessing "no laugh" scores 57%. So the keys stay the reward and the face is not used as one. We did not measure how well the operator agrees with themselves, so we can't say whether the bar was reachable.
**Which features matter (Exp 55, exploratory).** After the failure we looked at the same 80 bits once more, for the report only; it decides nothing and is not a way to pass the gate. Dropping a feature and refitting, only `peak` (the smile's 95th percentile) costs a clear amount of kappa (0.55 to 0.40). A map fitted on `peak` alone gets kappa 0.49. Dropping `mean`, `neighbour_delta` or `laugh_s` nudges kappa up, but not by more than noise at 10 shows. Facial squint (`duchenne_share`) and how much of the bit had a face (`present_share`) alone do no better than guessing "no laugh". Switching off the level-3 rule changes little. No version gets near the bars.

## Where the smile score comes from

With "Show my smile after I rate" ticked, a line under the rating prompt reads, for example,
`Bit 3 smile: 0.08 avg · 0.42 peak · 8.7 s of face · earlier bits 0.04`. Each part:

| Part | How it is made |
|---|---|
| The model | MediaPipe Face Landmarker, running in the browser in a Web Worker. Each camera frame (about 15 a second) gives 52 blendshape scores from 0 to 1; frames are dropped after reading. |
| `smile` | The mean of `mouthSmileLeft` and `mouthSmileRight` for a frame, averaged over the frames in each 100 ms window. Those windows are the `face` rows the server logs. |
| The bit | Rows from the bit's first line until its rating prompt opens. Rows with no face are left out. |
| `avg`, `peak` | The mean and the highest of those rows. |
| `s of face` | How many rows had a face, times 0.1 s: how much the numbers stand on. |
| `earlier bits` | The median of the earlier bits' averages in this show, so a bit can be read against your own level tonight. |

It is a raw number, not a rating: there is no per-show baseline and no learned map yet (built in PR 5, scored in Exp 53). It shows only
once the bit's rating window has closed and stays up through the next bit, so it can never steer the rating it sits
next to.

## Our own smile measure (D-147)

Where it fits: Exp 56 compares MediaPipe's smile score with one we compute ourselves, on the same bars as Exp 54. The worker already gets 478 face landmarks; from eight of them (mouth corners, inner lips, cheeks, forehead and chin) it makes three ratios, each divided by the face's size so distance from the camera cancels. `geo_lift` is how far the mouth corners sit above the middle of the lips (a smile is positive, a frown negative); it is the main score, because talking opens the mouth but should move the corners little. `geo_width` (mouth width over cheek width) is reported beside it, and `geo_open` (how open the lips are) is a check on talking. They are logged like the other numbers, per 100 ms window. The reward does not use them. Why: [D-147](../agent/decisions-detail.md#d-147).

**What Exp 56 found (2026-12-15).** Two new face checks, same bars as Exp 54. `geo_lift` failed: talking read above neutral in
79% and 66% of windows, worse than MediaPipe (35%, 42%). The reason is in the formula: it measures the corners from the middle
of the inner lips, and that middle drops when the jaw opens. `geo_width` read talking as a smile in only 2% and 6% of windows,
clearly better than MediaPipe, but with so few windows its range still crosses the 10% bar, so it has not passed. It was the
backup score and a head turn narrows it, so this is a finding, not a new reward. Numbers: [metrics.md](../metrics.md#our-geometric-smile-against-mediapipes-exp-56).

## The end-of-show smile chart

With the same tickbox on, the page ends with "How you smiled": your smile through the show (the `face` rows, averaged over one
second) with one band per bit, labelled with its number and the key you gave it. It appears after you rate the whole show, and only
when the readout was on, so a show without the readout never shows you your smile. A second tickbox, "Show what the robot learnt",
adds a chart of what the director expected for each mode before and after the show and names each bit's mode in the bands. It does
not use the face and is off by default, because seeing styles next to ratings could teach you to rate by style.

## Seeing what the camera reads

Turn on the Lines switch and a panel shows your mirrored camera with the face outline drawn on it, a bar for each score and
how long the model takes. It is only for testing: the picture stays in your tab and nothing in it is sent or logged. Seeing
yourself changes your face, so keep Lines off in shows that count. While a show gets ready, the screen also says whether a
face is found (in both views, presence only), so you can fix the light before the first line.

## Why only the browser

Invariant 2 says no image leaves the browser. Frames are read and dropped there; the server gets about 10 rows of numbers a
second (plus "face present"). Sending frames would also put a face on the websocket and load the CPU that Kokoro speech uses.

## From face to reward

1. **Baseline:** the first 20 s of a show set the person's neutral face; later values are measured against it.
2. **Per bit:** the backend averages the corrected smile over the bit.
3. **Map:** a small per-person map, fitted on that person's own bit ratings, turns the average into level 0 to 3.
4. **Reward** = level / 3, logged as a detector label. Keys always override. If the face is missing for over 30% of a bit,
   the director is not updated for that bit.

Line-level face readings may help guess the next mode mid-bit, but never set the reward.

## The risk

One person alone barely reacts out loud. Smiles fade less than laughs, which is why we use smile features. Also, rating while
being watched changes behaviour, so the test shows hide the line keys and ask only for the bit rating.

## How we decide

- **Pilot:** 2 rating-only shows (about 16 bits). Stop if the smile score separates bits rated 2 or more from 1 or less
  with AUC under 0.65, or the face is seen in under 90% of frames.
- **Exp 53:** about 10 rating-only shows, tested one show at a time (leave-one-show-out). It passes only if the low end of
  the confidence interval meets D-60's bar (80% laugh / no-laugh agreement, weighted kappa 0.6). We also check the first 5
  shows, since the demo is about that long, and compare with the operator re-rating 15 bits a day later.

Why and what was rejected: [D-145](../agent/decisions-detail.md#d-145).

## The guided face check (Exp 54)

The check page holds 14 cues for 5 s each, twice, and posts the numbers once to `POST /face-check`; the backend logs them under `data/face-checks/`. Why: [D-146 addendum](../agent/decisions-detail.md#d-146).

## Known limits

- Smiling while talking reads as a smile, a yawn reads as a smile, and a hand over the mouth hides it (Exp 54).
- Rarely, the screen goes black and the camera drops mid-show. It is most likely Chrome running out of GPU memory, since the writer model holds most of the card. It happened in 2 of about 30 face-on shows and is not fixed. Where to look: the [dev log](../dev-log.md) entry of 2026-12-11.

