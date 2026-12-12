"""D-145 addendum 2026-12-11: one show's logged face rows -> per-bit features -> a level 0..3.

Pure and deterministic, numpy only. Not wired into the director or the show loop. The spec is frozen before Exp 53, which
scores the map leave-one-show-out; every constant below is a judgment call, not measured, unless a source is named.
"""
from dataclasses import dataclass

import numpy as np

from app.pauses import intervals

BIT_TAIL_S = 3.0           # a reaction trails the audio; the same tail the smile readout and checkpoint 1 used
BASELINE_S = 20.0          # D-145: the first ~20 s of a show is the viewer's neutral
MIN_BASELINE_PRESENT = 0.9  # below this the window is mostly no-face, so its median is not a neutral
MIN_BASELINE_ROWS = 20     # two seconds of face: fewer rows make a median of noise
BASELINE_SMILE_MAX = 0.1   # above Exp 54's neutral 95th percentiles (0.077, 0.012): the show started mid-smile
SMILE_LINE = 0.1           # same line, on the baseline-corrected smile
DEBOUNCE_S = 0.5           # a flicker across the line is one smile, not two
SQUINT_MARGIN = 0.05       # squint this far above baseline marks a cheek-raised (Duchenne) row
MIN_PRESENT_SHARE = 0.7    # D-145: a bit with less face than this gives no director update
LAUGH_SMILE = 0.6          # Exp 54 laugh cue medians: smile 0.87 / 0.90 (raw values)
LAUGH_JAW = 0.2            # Exp 54 laugh cue medians: jaw 0.25 / 0.26; yawn smile 0.21 / 0.32 fails the smile test
LAUGH_3_S = 2.0            # 20 consecutive 100 ms windows: longer than a flash smile
ROW_S = 0.1                # the browser's window; a longer gap between rows breaks a laugh run
MAX_SKEW_S = 2.0           # D-145 timestamp addendum: past this |at - t| the browser clock is not trusted
P_CUT = 0.5
C = 1.0                    # sklearn's meaning: weight of the data term against 0.5 * |w|^2
NEWTON_ITERS = 30          # fixed, so the same input gives the same coefficients
FEATURES = ("mean", "peak", "above_share", "onsets", "duchenne_share", "present_share", "neighbour_delta", "laugh_s")


def _timed(rows: list[dict]) -> tuple[list[tuple], int]:
    """Face rows as (time, present, smile, squint, jaw) sorted by time, and how many used `at` instead of `t`.
    Rows inside a pause are dropped: a held show is not a reaction to a joke. An unmatched pause runs to the end."""
    out, fallbacks = [], 0
    paused = intervals(rows)
    for r in rows:
        if r["event"] != "face":
            continue
        t, used_at = r["t"], False
        if abs(r.get("at", t) - t) > MAX_SKEW_S:
            t, used_at = r["at"], True
        if any(p <= t < q for p, q in paused):
            continue
        fallbacks += used_at
        out.append((t, r["present"], r["smile"], r["squint"], r["jaw"]))
    return sorted(out, key=lambda f: f[0]), fallbacks


def baseline(rows: list[dict]) -> dict:
    """The show's neutral smile and squint, from present rows only. Falls back to the whole show's median, and says why."""
    face, _ = _timed(rows)
    t0 = next(r["at"] for r in rows if r["event"] == "show_start")
    window = [f for f in face if t0 <= f[0] < t0 + BASELINE_S]
    present = [f for f in window if f[1]]
    why = []
    if not window or len(present) / len(window) < MIN_BASELINE_PRESENT:
        why.append("low_presence")
    if len(present) < MIN_BASELINE_ROWS:
        why.append("few_rows")
    if present and np.median([f[2] for f in present]) > BASELINE_SMILE_MAX:
        why.append("high_smile")
    used = present if not why else [f for f in face if f[1]]
    med = (lambda i: float(np.median([f[i] for f in used]))) if used else (lambda i: None)
    return {"smile": med(2), "squint": med(3), "source": "first_20s" if not why else "show_median", "why": why,
            "window_rows": len(window), "window_present": len(present)}


def _onsets(s: np.ndarray, t: np.ndarray) -> int:
    """Upward crossings of SMILE_LINE that follow at least DEBOUNCE_S below it. A window that opens above the line has no
    observed crossing, so it counts none; one that opens below starts armed."""
    count, armed, below_since = 0, bool(len(s) and s[0] <= SMILE_LINE), None
    for value, time in zip(s, t):
        if value > SMILE_LINE:
            count, armed, below_since = count + int(armed), False, None
        else:
            below_since = time if below_since is None else below_since
            armed = armed or time - below_since >= DEBOUNCE_S - 1e-9
    return count


def _laugh_s(window: list[tuple]) -> float:
    """Longest run of consecutive rows with a laughing face; an absent row or a gap in the stream ends a run."""
    best = run = 0
    prev = None
    for t, present, smile, _, jaw in window:
        hit = present and smile >= LAUGH_SMILE and jaw >= LAUGH_JAW
        run = (run + 1 if prev is not None and t - prev <= 2.5 * ROW_S else 1) if hit else 0
        prev, best = t, max(best, run)
    return round(best * ROW_S, 6)


def _features(window: list[tuple], base: dict) -> dict | None:
    present = [f for f in window if f[1]]
    if not window or len(present) / len(window) < MIN_PRESENT_SHARE:
        return None
    t = np.array([f[0] for f in present])
    s = np.array([f[2] for f in present]) - base["smile"]
    above = s > SMILE_LINE
    squint = np.array([f[3] for f in present])
    return {"mean": float(s.mean()), "peak": float(np.percentile(s, 95)), "above_share": float(above.mean()),
            "onsets": _onsets(s, t),
            "duchenne_share": float((squint[above] > base["squint"] + SQUINT_MARGIN).mean()) if above.any() else 0.0,
            "present_share": len(present) / len(window), "neighbour_delta": 0.0, "laugh_s": _laugh_s(window)}


def bit_features(rows: list[dict]) -> dict:
    """{"bits": {bit: features or None}, "baseline": baseline info, "fallbacks": n rows timed by `at`}.
    A bit's window runs from its first line's audio start to its last line's audio end plus BIT_TAIL_S.
    `neighbour_delta` (chosen after seeing show 3724413a3cb0 fade, so post hoc) is the bit's mean minus the mean of its
    neighbours' means, in bit order, skipping a neighbour with no features; 0 when alone."""
    face, fallbacks = _timed(rows)
    base = baseline(rows)
    spans: dict[int, list[float]] = {}
    for r in (r for r in rows if r["event"] == "joke_played"):
        lo, hi = spans.setdefault(r["bit"], [r["audio_start_at"], r["audio_end_at"]])
        spans[r["bit"]] = [min(lo, r["audio_start_at"]), max(hi, r["audio_end_at"])]
    bits = {}
    for bit, (lo, hi) in sorted(spans.items()):
        window = [f for f in face if lo <= f[0] <= hi + BIT_TAIL_S]
        bits[bit] = _features(window, base) if base["smile"] is not None else None
    order = list(bits)
    for i, bit in enumerate(order):
        near = [bits[order[j]]["mean"] for j in (i - 1, i + 1) if 0 <= j < len(order) and bits[order[j]]]
        if bits[bit] and near:
            bits[bit]["neighbour_delta"] = bits[bit]["mean"] - float(np.mean(near))
    return {"bits": bits, "baseline": base, "fallbacks": fallbacks}


def bit_levels(rows: list[dict]) -> dict[int, int]:
    """The operator's whole-bit rating, chosen as `director.bit_reward` does: last button row, else last row of any
    source. A timed-out (null) rating is left out."""
    levels = {}
    for bit in {r["bit"] for r in rows if r["event"] == "bit_label"}:
        labels = [r for r in rows if r["event"] == "bit_label" and r["bit"] == bit]
        level = ([r for r in labels if r["source"] == "button"] or labels)[-1]["level"]
        if level is not None:
            levels[bit] = level
    return levels


def reward(level: int | None) -> float | None:
    """Level on the same 0..1 scale as D-136's reward_v2."""
    return None if level is None else level / 3


def _vector(features: dict) -> list[float]:
    return [float(features[name]) for name in FEATURES]


def _logistic(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float]:
    """L2 logistic regression by Newton steps from zero, class-balanced, intercept unpenalised. A missing class gives a
    constant model rather than a fit."""
    n, d = X.shape
    if y.min() == y.max():
        return np.zeros(d), 20.0 if y[0] else -20.0
    sw = np.where(y == 1, n / (2 * y.sum()), n / (2 * (n - y.sum())))
    A = np.hstack([X, np.ones((n, 1))])
    w = np.zeros(d + 1)
    ridge = np.diag([1.0] * d + [0.0])
    for _ in range(NEWTON_ITERS):
        p = 1 / (1 + np.exp(-(A @ w)))
        grad = ridge @ w + C * A.T @ (sw * (p - y))
        hess = ridge + C * A.T @ (A * (sw * p * (1 - p))[:, None])
        w = w - np.linalg.solve(hess, grad)
    return w[:d], float(w[d])


@dataclass
class FaceMap:
    """Levels 0..2 from two cumulative logistic fits; level 3 from a fixed laugh rule, which no data can validate (no bit
    has been rated 3, so any predicted 3 counts as a disagreement unless the rating was 3)."""
    mean: list[float]
    std: list[float]
    coef: dict[str, list[float]]   # "ge1", "ge2": weights on the z-scored vector
    bias: dict[str, float]
    laugh_3_s: float = LAUGH_3_S

    def to_dict(self) -> dict:
        return {"features": list(FEATURES), "mean": self.mean, "std": self.std, "coef": self.coef, "bias": self.bias,
                "laugh_3_s": self.laugh_3_s, "p_cut": P_CUT, "c": C}

    @classmethod
    def from_dict(cls, d: dict) -> "FaceMap":
        if tuple(d["features"]) != FEATURES:
            raise ValueError("feature order differs from this module's FEATURES")
        return cls(d["mean"], d["std"], d["coef"], d["bias"], d["laugh_3_s"])

    def _p(self, key: str, z: np.ndarray) -> float:
        return float(1 / (1 + np.exp(-(z @ np.array(self.coef[key]) + self.bias[key]))))

    def predict(self, features: dict | None) -> int | None:
        """0 if P(>=1) < 0.5, else 2 if P(>=2) >= 0.5, else 1. The two fits are separate, so P(>=2) >= 0.5 can happen
        while P(>=1) < 0.5; that is returned as 1 (the guard in the spec), never as 0, so a higher cut never gives a
        lower level than a lower cut."""
        if features is None:
            return None
        if features["laugh_s"] >= self.laugh_3_s:
            return 3
        z = (np.array(_vector(features)) - self.mean) / self.std
        p1, p2 = self._p("ge1", z), self._p("ge2", z)
        if p2 >= P_CUT:
            return 2 if p1 >= P_CUT else 1
        return 0 if p1 < P_CUT else 1


def fit_map(examples: list[tuple[dict | None, int]]) -> FaceMap:
    """Fit on (features, level) pairs; pairs with no features are skipped. Levels 3 train as 2 (level 3 is a rule)."""
    pairs = [(f, min(level, 2)) for f, level in examples if f is not None]
    X = np.array([_vector(f) for f, _ in pairs])
    levels = np.array([level for _, level in pairs])
    mean, std = X.mean(axis=0), X.std(axis=0)
    std[std == 0] = 1.0
    Z = (X - mean) / std
    coef, bias = {}, {}
    for key, k in (("ge1", 1), ("ge2", 2)):
        w, b = _logistic(Z, (levels >= k).astype(float))
        coef[key], bias[key] = w.tolist(), b
    return FaceMap(mean.tolist(), std.tolist(), coef, bias)
