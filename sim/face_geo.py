"""Exp 56 (D-147): does our geometric smile tell a slight smile from talking better than MediaPipe's learned one?

Usage, after two guided face checks recorded with the geometric ratios (local only, data/face-checks/<id>.jsonl):
    python -m sim.face_geo [--record]          # print; --record saves reports/metrics/face_geo.json

Scores compared on the same windows: `smile` (MediaPipe's mouthSmile blendshape, the Exp 54 detector), `geo_lift`
(pre-registered primary, D-147) and `geo_width` (secondary). `geo_open` is a covariate, never a smile score.

Bars are Exp 54's, per run, pooled over rounds, each score against its own line (neutral's 95th percentile of that score):
  (a) at least 90% of slight_smile windows above the line;   (b) at most 10% of talking windows above it.
Same dropped first second and present rows only as `sim.face_check`.

Uncertainty (stricter than Exp 54, after review): a 1 s block bootstrap that resamples the neutral blocks too and recomputes
each score's line inside every resample, because a 95th percentile of 80 windows rests on about 4 of them. A bar is `met`
when the whole 95% interval is on the right side of it, `missed` when the whole interval is on the wrong side, and
`inconclusive` otherwise (CLAUDE.md, measure before cut, rule 4). Per-round shares use the pooled line, so they average to
the pooled share.

The comparison the report needs is paired: on talking windows, MediaPipe's share above its line minus geo_lift's share
above its line, both computed on the same resampled blocks (cue and neutral), so a positive interval means geo_lift
reads talking as a smile less often. Also on slight_smile (geo_lift minus MediaPipe: positive means geo_lift catches
more slight smiles). `diff` is the observed difference; the interval is the bootstrap's.

Head turn: each score's median on head_left/head_right against neutral, because yaw foreshortens 2-D ratios (D-147 limit),
next to the slight smile's margin over the line (its median minus the line): a shift larger than that margin can drop a
typical slight smile below the line.

Post hoc, decides nothing (chosen after seeing run 1 and 2 fail bar (b) on geo_lift): geo_lift measures the corners
against the midpoint of the inner lips, so a dropping jaw lowers that midpoint by half the opening and reads as lift.
`lift_upper` = geo_lift - geo_open / 2 measures against the upper lip only; exact up to the lips' small x offset, and
computable from the logged ratios because a window's mean is linear.

Decides nothing about the reward (D-147): it is a detector comparison for the report. Aggregates only in the record,
never a window's value (same rule as Exp 54). Leans on one person's face and one camera; nothing from `audience.yaml`.
"""
import argparse
import hashlib
import json
import sys

import numpy as np

from sim import cache
from sim import face_check as fc

NAME = "face_geo"
CHECKS = ("db15e61a57f8", "f22ac9eb2b84")  # run 1, run 2 (2026-12-15)
SCORES = ("smile", "geo_lift", "geo_width")
PRIMARY = "geo_lift"
COLS = SCORES + ("geo_open", "jaw")
BAR_CUES = {"a": "slight_smile", "b": "talking"}
QUANTILES = (5, 25, 50, 75, 95)
BOOT_SEED = 56


def digest(checks) -> str:
    h = hashlib.sha256()
    for c in checks:
        path = fc.CHECKS_DIR / f"{c}.jsonl"
        if not path.exists():
            return "missing"
        h.update(path.name.encode() + path.read_bytes())
    return h.hexdigest()[:16] if checks else "missing"


POST_HOC = "lift_upper"


def _cols(face) -> dict[str, np.ndarray]:
    rows = [r for r in face if r["present"]]
    missing = sorted({k for r in rows for k in COLS if k not in r})
    if not rows or missing:
        raise ValueError(f"face rows lack {missing or 'present rows'}: was this check recorded before D-147?")
    cols = {"t": np.array([r["t"] for r in rows]), **{k: np.array([r[k] for r in rows], dtype=float) for k in COLS}}
    cols[POST_HOC] = cols["geo_lift"] - cols["geo_open"] / 2
    return cols


def _boot(cols, names, neutral_parts, cue_parts, neutral_pct, rng) -> dict[tuple[str, str], np.ndarray]:
    """(score, cue) -> share above the line in every resample. Each resample redraws the neutral blocks and every cue's
    blocks once, shared by all scores (so differences stay paired), and recomputes each score's line from its neutral draw."""
    npick = rng.integers(len(neutral_parts), size=(fc.BOOT, len(neutral_parts)))
    cpick = {cue: rng.integers(len(p), size=(fc.BOOT, len(p))) for cue, p in cue_parts.items()}
    out = {(s, cue): np.empty(fc.BOOT) for s in names for cue in cue_parts}
    for b in range(fc.BOOT):
        nidx = np.concatenate([neutral_parts[j] for j in npick[b]])
        cidx = {cue: np.concatenate([p[j] for j in cpick[cue][b]]) for cue, p in cue_parts.items()}
        for s in names:
            x = cols[s]
            line = np.percentile(x[nidx], neutral_pct)
            for cue, i in cidx.items():
                out[(s, cue)][b] = (x[i] > line).mean()
    return out


def _ci(x) -> list[float]:
    return [round(float(v), 3) for v in np.percentile(x, [2.5, 97.5])]


def outcome(ci, bar, at_least: bool) -> str:
    """met: the whole interval is on the right side of the bar; missed: the whole interval is on the wrong side."""
    lo, hi = ci
    if (lo >= bar) if at_least else (hi <= bar):
        return "met"
    if (hi < bar) if at_least else (lo > bar):
        return "missed"
    return "inconclusive"


def combine(outcomes) -> str:
    outcomes = list(outcomes)
    return "met" if all(o == "met" for o in outcomes) else "missed" if "missed" in outcomes else "inconclusive"


def analyse(check_id: str, neutral_pct: float, bar_a: float, bar_b: float) -> dict:
    data = fc.load_check(check_id)
    drop_s = data["check"]["drop_s"]
    cols = _cols(data["face"])
    t = cols["t"]
    hold = fc.holds(data, cols, drop_s)
    t0 = {(c["cue"], c["round"]): c["t0"] for c in data["cues"]}
    rounds = sorted({c["round"] for c in data["cues"]})
    rng = np.random.default_rng(BOOT_SEED)

    def idx(cue, rs=rounds):
        return np.concatenate([hold[(cue, r)] for r in rs])

    def parts_of(cue):
        return [b for r in rounds for b in fc.blocks(hold[(cue, r)], t, t0[(cue, r)], drop_s)]

    names = SCORES + (POST_HOC,)
    boot = _boot(cols, names, parts_of("neutral"), {cue: parts_of(cue) for cue in BAR_CUES.values()}, neutral_pct, rng)

    scores, observed = {}, {}
    for s in names:
        x = cols[s]
        line = float(np.percentile(x[idx("neutral")], neutral_pct))
        bars = {}
        for key, cue in BAR_CUES.items():
            i = idx(cue)
            observed[(s, cue)] = float((x[i] > line).mean())
            per_round = {str(r): round(float((x[idx(cue, [r])] > line).mean()), 3) for r in rounds}
            bar = bar_a if key == "a" else bar_b
            ci = _ci(boot[(s, cue)])
            bars[key] = {"cue": cue, "bar": bar, "share": round(observed[(s, cue)], 3), "windows": len(i),
                         "per_round": per_round, "ci95_block": ci, "outcome": outcome(ci, bar, at_least=key == "a")}
        base = float(np.median(x[idx("neutral")]))
        spread = {}
        for c in fc.CUES:
            v = x[idx(c)]
            spread[c] = {"n": len(v), "above_line": round(float((v > line).mean()), 3),
                         **{f"p{k}": round(float(q), 4) for k, q in zip(QUANTILES, np.percentile(v, QUANTILES))}}
        scores[s] = {"neutral_line": round(line, 4), "bars": bars, "outcome": combine(b["outcome"] for b in bars.values()),
                     "head_turn_shift": {c: round(float(np.median(x[idx(c)])) - base, 4) for c in ("head_left", "head_right")},
                     "slight_smile_margin": round(float(np.median(x[idx("slight_smile")])) - line, 4),
                     "spread": spread}

    pairs = {  # name -> (first, minus second, cue): positive means our measure does better
        "talking_smile_minus_geo_lift": ("smile", PRIMARY, "talking"),
        "slight_smile_geo_lift_minus_smile": (PRIMARY, "smile", "slight_smile"),
        # secondary score, reported because the primary failed; same resamples, so still paired
        "talking_smile_minus_geo_width": ("smile", "geo_width", "talking"),
        "slight_smile_geo_width_minus_smile": ("geo_width", "smile", "slight_smile"),
    }
    paired = {k: {"diff": round(observed[(a, cue)] - observed[(b, cue)], 3), "ci95_block": _ci(boot[(a, cue)] - boot[(b, cue)])}
              for k, (a, b, cue) in pairs.items()}

    covariate = {c: {k: round(float(np.median(cols[k][idx(c)])), 4) for k in ("geo_open", "jaw")} for c in fc.CUES}
    return {"id": check_id, "git_sha": data["git_sha"], "drop_s": drop_s, "present_rows": len(t),
            "scores": scores, "paired": paired, "open_and_jaw_medians": covariate}


def run(checks, neutral_pct, bar_a, bar_b, key) -> dict:
    """`key` is `digest(checks)` and only keys the cache."""
    runs = {c: analyse(c, neutral_pct, bar_a, bar_b) for c in checks}
    verdict = {s: combine(r["scores"][s]["outcome"] for r in runs.values()) for s in SCORES + (POST_HOC,)}
    return {"runs": runs, "outcome": verdict, "primary": PRIMARY, "post_hoc": [POST_HOC],
            "constants": {"boot": fc.BOOT, "boot_seed": BOOT_SEED}}


def params(checks=CHECKS) -> dict:
    return {"checks": list(checks), "neutral_pct": 95, "bar_a": 0.90, "bar_b": 0.10, "key": digest(checks)}


def stored() -> dict | None:
    path = cache.METRICS / f"{NAME}.json"
    return json.loads(path.read_text(encoding="utf-8"))["results"] if path.exists() else None


def result(rerun: bool = False) -> dict | None:
    p = params()
    return stored() if p["key"] == "missing" else cache.run_or_load(NAME, run, rerun=rerun, **p)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--checks", nargs="+", help="check ids to score instead of the pinned CHECKS (not recordable)")
    a = ap.parse_args()
    if a.checks and a.record:
        sys.exit("pin the ids in CHECKS before --record, so the record is reproducible")
    p = params(a.checks or CHECKS)
    if p["key"] == "missing":
        sys.exit("no Exp 56 check log under data/face-checks/ (pin them in CHECKS or pass --checks)")
    res = cache.run_or_load(NAME, run, rerun=True, **p) if a.record else run(**p)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
