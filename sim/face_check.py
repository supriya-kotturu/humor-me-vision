"""Exp 54 (D-146): does the face reader tell a slight smile from talking, and are the head-pose signs right?

Usage, after a guided face check (`POST /face-check` writes data/face-checks/<id>.jsonl, local only):
    python -m sim.face_check [--record]       # print the result; --record saves reports/metrics/face_check.json

Aggregates only come out of this module: the record holds shares, medians, quantiles and counts, and the smile averaged over
0.5 s bins around each slight_smile and talking hold (14 numbers a hold). Never a window's value: 10 Hz face values are
session data from the operator's face, which the repo does not commit (a test caps every list in the record at 20 items).

Log: a `check_start` row, 28 `cue` rows (14 cues x 2 rounds, `t0`..`t1` in epoch seconds) and `face` rows at 10 Hz.
A window belongs to a hold when `t0 + drop_s <= t <= t1`; the first second is dropped because the person is still
moving into the pose. Only rows with `present: true` count (an absent row logs zeros).

The bars were fixed in D-146 before the data:
  (a) at least 90% of slight_smile windows have smile above neutral's 95th percentile of smile (same run);
  (b) at most 10% of talking windows are above that same line.
The line is neutral's own percentile over the run's neutral windows (both rounds), and per round it is that
round's neutral only. Head pose: median yaw of head_left and head_right minus neutral's median yaw must have
opposite signs and each be at least 10 degrees; the same for pitch with head_up and head_down.

Uncertainty. Windows are 10 Hz and neighbours are nearly the same number, so a per-window Wilson interval would be
far too narrow: 40 windows are really a handful of independent looks. The CI is a block bootstrap: a hold's windows
are cut into 1 s blocks and whole blocks are resampled (the line is held fixed). The per-round shares are the honest
spread and are always shown next to it.

Post hoc, decides nothing (chosen after seeing the data): two gates on top of "smile above the line". The squint gate
also needs squint above neutral's median squint; the jaw gate also needs the rolling 1 s standard deviation of jaw
(+-0.5 s over present rows) under JAW_STD. `live_talking` counts, in counted live shows, the share of smiling rows
(smile above LIVE_SMILE) where that jaw spread is at least JAW_STD.

What the numbers lean on: one person's face and one camera; nothing here comes from `audience.yaml`.
"""
import argparse
import hashlib
import json
import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.log import read_session  # noqa: E402
from sim import cache  # noqa: E402

NAME = "face_check"
CHECKS_DIR = ROOT / "data" / "face-checks"
SESSIONS_DIR = ROOT / "data" / "sessions"
CHECKS = ("779530b775ff", "6be7d3a9d68a")  # run 1 (flawed page), run 2 (fixed page)
LIVE_SHOWS = ("1b43c473ca82", "434fc1cccff6", "3554d05f3580", "c59f58acb6ca")
CUES = ("neutral", "slight_smile", "big_smile", "laugh", "talking", "yawn", "annoyed", "bored", "look_away",
        "hand_over_mouth", "head_left", "head_right", "head_up", "head_down")
FEATURES = ("smile", "squint", "jaw", "brow_down", "frown", "press", "blink", "gaze_away", "yaw", "pitch")
GATED_CUES = ("slight_smile", "talking", "big_smile", "laugh", "yawn")
MIN_TURN = 10.0   # degrees; D-146
JAW_STD = 0.05    # post hoc: a jaw still enough to be a held smile
LIVE_SMILE = 0.1  # post hoc: a row counts as smiling
SERIES_PAD = 2.0  # seconds before a hold's start in the time chart
BIN_S = 0.5       # the time chart averages smile over bins this wide
QUANTILES = (5, 25, 50, 75, 95)
BOOT = 10_000
BOOT_SEED = 54


def digest(checks, live) -> str:
    """Names and bytes of the logs read, so a changed log re-runs and an absent one is `missing`."""
    h = hashlib.sha256()
    for path in [CHECKS_DIR / f"{c}.jsonl" for c in checks] + [SESSIONS_DIR / f"{s}.jsonl" for s in live]:
        if not path.exists():
            return "missing"
        h.update(path.name.encode() + path.read_bytes())
    return h.hexdigest()[:16]


def load_check(check_id: str) -> dict:
    rows = read_session(CHECKS_DIR / f"{check_id}.jsonl")
    start = next(r for r in rows if r["event"] == "check_start")
    return {"check": start["check"], "git_sha": start.get("git_sha"),
            "cues": [r for r in rows if r["event"] == "cue"],
            "face": [r for r in rows if r["event"] == "face"]}


def present_rows(face, features=FEATURES) -> dict[str, np.ndarray]:
    rows = [r for r in face if r["present"]]
    cols = {"t": np.array([r["t"] for r in rows])}
    for f in features:
        cols[f] = np.array([r[f] for r in rows], dtype=float)
    return cols


def rolling_std(t: np.ndarray, x: np.ndarray, half: float = 0.5) -> np.ndarray:
    """Population std of x over the present rows within +-half seconds of each row (the row included)."""
    out = np.empty(len(t))
    lo = np.searchsorted(t, t - half - 1e-9, side="left")
    hi = np.searchsorted(t, t + half + 1e-9, side="right")
    for i, (a, b) in enumerate(zip(lo, hi)):
        out[i] = x[a:b].std()
    return out


def holds(data: dict, cols, drop_s: float) -> dict[tuple[str, int], np.ndarray]:
    """(cue, round) -> row indices into `cols` inside the hold."""
    t = cols["t"]
    return {(c["cue"], c["round"]): np.where((t >= c["t0"] + drop_s) & (t <= c["t1"]))[0] for c in data["cues"]}


def blocks(idx: np.ndarray, t: np.ndarray, t0: float, drop_s: float) -> list[np.ndarray]:
    """A hold's rows cut into 1 s blocks, counted from the hold's first kept second."""
    b = np.floor(t[idx] - (t0 + drop_s)).astype(int)
    return [idx[b == k] for k in sorted(set(b))]


def share_ci(parts: list[np.ndarray], above: np.ndarray, rng) -> list[float]:
    """Block bootstrap 95% CI of the share above the line; `parts` is every 1 s block of the cue's holds."""
    n = np.array([len(p) for p in parts])
    k = np.array([above[p].sum() for p in parts])
    pick = rng.integers(len(parts), size=(BOOT, len(parts)))
    s = k[pick].sum(1) / n[pick].sum(1)
    return [round(float(v), 3) for v in np.percentile(s, [2.5, 97.5])]


def analyse(check_id: str, drop_s_override, neutral_pct: float, bar_a: float, bar_b: float) -> dict:
    data = load_check(check_id)
    hold_s = data["check"]["hold_s"]
    drop_s = data["check"]["drop_s"] if drop_s_override is None else drop_s_override
    cols = present_rows(data["face"])
    t, smile = cols["t"], cols["smile"]
    hold = holds(data, cols, drop_s)
    t0 = {(c["cue"], c["round"]): c["t0"] for c in data["cues"]}
    rounds = sorted({c["round"] for c in data["cues"]})
    jaw_std = rolling_std(t, cols["jaw"])

    def idx(cue, rs):
        return np.concatenate([hold[(cue, r)] for r in rs])

    line = float(np.percentile(smile[idx("neutral", rounds)], neutral_pct))
    squint_med = float(np.median(cols["squint"][idx("neutral", rounds)]))
    rng = np.random.default_rng(BOOT_SEED)

    def share(cue, rs, line_):
        i = idx(cue, rs)
        return float((smile[i] > line_).mean()), len(i)

    bars = {}
    for key, cue, bar, passes in (("a", "slight_smile", bar_a, lambda s: s >= bar_a),
                                  ("b", "talking", bar_b, lambda s: s <= bar_b)):
        pooled, n = share(cue, rounds, line)
        per_round = {}
        for r in rounds:
            line_r = float(np.percentile(smile[idx("neutral", [r])], neutral_pct))
            s, n_r = share(cue, [r], line_r)
            per_round[str(r)] = {"line": round(line_r, 4), "share": round(s, 3), "windows": n_r}
        parts = [b for r in rounds for b in blocks(hold[(cue, r)], t, t0[(cue, r)], drop_s)]
        bars[key] = {"cue": cue, "bar": bar, "share": round(pooled, 3), "windows": n,
                     "ci95_block": share_ci(parts, smile > line, rng), "per_round": per_round,
                     "passes": bool(passes(round(pooled, 3)))}

    pose = {}
    for axis, pair in (("yaw", ("head_left", "head_right")), ("pitch", ("head_up", "head_down"))):
        base = float(np.median(cols[axis][idx("neutral", rounds)]))
        raw = {c: float(np.median(cols[axis][idx(c, rounds)])) for c in pair}
        diff = {c: round(v - base, 1) for c, v in raw.items()}
        a, b = diff[pair[0]], diff[pair[1]]
        pose[axis] = {"neutral": round(base, 1), "median": {c: round(v, 1) for c, v in raw.items()}, "diff": diff,
                      "passes": bool(a * b < 0 and min(abs(a), abs(b)) >= MIN_TURN)}

    medians = {c: {f: round(float(np.median(cols[f][idx(c, rounds)])), 4) for f in FEATURES} for c in CUES}
    gates = {}
    for c in GATED_CUES:
        i = idx(c, rounds)
        above = smile[i] > line
        gates[c] = {"windows": len(i), "smile": round(float(above.mean()), 3),
                    "squint": round(float((above & (cols["squint"][i] > squint_med)).mean()), 3),
                    "jaw": round(float((above & (jaw_std[i] < JAW_STD)).mean()), 3)}

    # For the charts: aggregates only (see the module docstring), never a window's value.
    spread = {}
    for c in CUES:
        v = smile[idx(c, rounds)]
        q = np.percentile(v, QUANTILES)
        spread[c] = {"n": len(v), "above_line": round(float((v > line).mean()), 3),
                     **{f"p{k}": round(float(x), 4) for k, x in zip(QUANTILES, q)}}
    edges = np.arange(-SERIES_PAD, hold_s + BIN_S / 2, BIN_S)
    series = {}
    for c in ("slight_smile", "talking"):
        series[c] = {}
        for r in rounds:
            rel = t - t0[(c, r)]
            cells = [(rel >= lo) & (rel < hi) for lo, hi in zip(edges[:-1], edges[1:])]
            series[c][str(r)] = [round(float(smile[m].mean()), 4) if m.any() else None for m in cells]

    return {"id": check_id, "version": data["check"]["version"], "drop_s": drop_s, "git_sha": data["git_sha"],
            "present_rows": len(t), "absent_rows": len(data["face"]) - len(t), "neutral_line": round(line, 4),
            "neutral_squint_median": round(squint_med, 4), "bars": bars, "pose": pose, "medians": medians,
            "post_hoc_gates": gates, "smile_spread": spread, "smile_bins": series}


def live_talking(show: str) -> dict:
    cols = present_rows([r for r in read_session(SESSIONS_DIR / f"{show}.jsonl") if r["event"] == "face"], ("smile", "jaw"))
    smiling = cols["smile"] > LIVE_SMILE
    moving = rolling_std(cols["t"], cols["jaw"]) >= JAW_STD
    n = int(smiling.sum())
    return {"present_rows": len(cols["t"]), "smiling_rows": n,
            "jaw_moving": round(float((smiling & moving).sum() / n), 3) if n else None}


def run(checks, drop_s, neutral_pct, bar_a, bar_b, live, key) -> dict:
    """`key` is `digest(...)` and only keys the cache; the cue ids and the bars are the other params."""
    return {"runs": {c: analyse(c, drop_s, neutral_pct, bar_a, bar_b) for c in checks},
            "live_talking": {s: live_talking(s) for s in live},
            "constants": {"min_turn_deg": MIN_TURN, "jaw_std": JAW_STD, "live_smile": LIVE_SMILE,
                          "boot": BOOT, "boot_seed": BOOT_SEED}}


def params(checks=CHECKS, live=LIVE_SHOWS) -> dict:
    return {"checks": list(checks), "drop_s": None, "neutral_pct": 95, "bar_a": 0.90, "bar_b": 0.10,
            "live": list(live), "key": digest(checks, live)}


def stored() -> dict | None:
    """The committed record, readable without the local logs; None if never recorded."""
    path = cache.METRICS / f"{NAME}.json"
    return json.loads(path.read_text(encoding="utf-8"))["results"] if path.exists() else None


def result(rerun: bool = False) -> dict | None:
    """Recompute through the cache when the logs are here; else read the committed record."""
    p = params()
    return stored() if p["key"] == "missing" else cache.run_or_load(NAME, run, rerun=rerun, **p)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    p = params()
    if p["key"] == "missing":
        sys.exit("a face-check or session log is missing under data/")
    res = cache.run_or_load(NAME, run, rerun=a.record, **p) if a.record else run(**p)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
