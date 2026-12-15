"""Exp 56 (D-147): does our geometric smile tell a slight smile from talking better than MediaPipe's learned one?

Usage, after two guided face checks recorded with the geometric ratios (local only, data/face-checks/<id>.jsonl):
    python -m sim.face_geo [--record]          # print; --record saves reports/metrics/face_geo.json

Scores compared on the same windows: `smile` (MediaPipe's mouthSmile blendshape, the Exp 54 detector), `geo_lift`
(pre-registered primary, D-147) and `geo_width` (secondary). `geo_open` is a covariate, never a smile score.

Bars are Exp 54's, per run, pooled over rounds, each score against its own line (neutral's 95th percentile of that score):
  (a) at least 90% of slight_smile windows above the line;   (b) at most 10% of talking windows above it.
Same dropped first second, present rows only, same 1 s block bootstrap as `sim.face_check`.

The comparison the report needs is paired: on talking windows, MediaPipe's share above its line minus geo_lift's share
above its line, both computed on the same resampled blocks, so a positive interval means geo_lift reads talking as a
smile less often. Also on slight_smile (geo_lift minus MediaPipe: positive means geo_lift catches more slight smiles).

Head turn: each score's median on head_left/head_right against neutral, because yaw foreshortens 2-D ratios (D-147 limit).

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
    missing = [k for k in COLS if rows and k not in rows[0]]
    if not rows or missing:
        raise ValueError(f"face rows lack {missing or 'present rows'}: was this check recorded before D-147?")
    cols = {"t": np.array([r["t"] for r in rows]), **{k: np.array([r[k] for r in rows], dtype=float) for k in COLS}}
    cols[POST_HOC] = cols["geo_lift"] - cols["geo_open"] / 2
    return cols


def _boot_shares(parts, above: np.ndarray, pick) -> np.ndarray:
    """Share above the line in every bootstrap resample; `pick` is shared so two scores stay paired."""
    n = np.array([len(p) for p in parts])
    k = np.array([above[p].sum() for p in parts])
    return k[pick].sum(1) / n[pick].sum(1)


def _ci(x) -> list[float]:
    return [round(float(v), 3) for v in np.percentile(x, [2.5, 97.5])]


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

    parts = {cue: [b for r in rounds for b in fc.blocks(hold[(cue, r)], t, t0[(cue, r)], drop_s)]
             for cue in BAR_CUES.values()}
    pick = {cue: rng.integers(len(p), size=(fc.BOOT, len(p))) for cue, p in parts.items()}

    scores, boot = {}, {}
    for s in SCORES + (POST_HOC,):
        x = cols[s]
        line = float(np.percentile(x[idx("neutral")], neutral_pct))
        bars = {}
        for key, cue in BAR_CUES.items():
            i = idx(cue)
            share = round(float((x[i] > line).mean()), 3)
            per_round = {}
            for r in rounds:
                line_r = float(np.percentile(x[idx("neutral", [r])], neutral_pct))
                per_round[str(r)] = round(float((x[idx(cue, [r])] > line_r).mean()), 3)
            boot[(s, cue)] = _boot_shares(parts[cue], x > line, pick[cue])
            bar = bar_a if key == "a" else bar_b
            bars[key] = {"cue": cue, "bar": bar, "share": share, "windows": len(i), "per_round": per_round,
                         "ci95_block": _ci(boot[(s, cue)]), "passes": bool(share >= bar if key == "a" else share <= bar)}
        base = float(np.median(x[idx("neutral")]))
        spread = {}
        for c in fc.CUES:
            v = x[idx(c)]
            spread[c] = {"n": len(v), "above_line": round(float((v > line).mean()), 3),
                         **{f"p{k}": round(float(q), 4) for k, q in zip(QUANTILES, np.percentile(v, QUANTILES))}}
        scores[s] = {"neutral_line": round(line, 4), "bars": bars, "passes_both": bars["a"]["passes"] and bars["b"]["passes"],
                     "head_turn_shift": {c: round(float(np.median(x[idx(c)])) - base, 4) for c in ("head_left", "head_right")},
                     "spread": spread}

    paired = {
        "talking_smile_minus_geo_lift": boot[("smile", "talking")] - boot[(PRIMARY, "talking")],
        "slight_smile_geo_lift_minus_smile": boot[(PRIMARY, "slight_smile")] - boot[("smile", "slight_smile")],
        # secondary score, reported because the primary failed; same resamples, so still paired
        "talking_smile_minus_geo_width": boot[("smile", "talking")] - boot[("geo_width", "talking")],
        "slight_smile_geo_width_minus_smile": boot[("geo_width", "slight_smile")] - boot[("smile", "slight_smile")],
    }
    paired = {k: {"diff": round(float(np.median(v)), 3), "ci95_block": _ci(v)} for k, v in paired.items()}

    covariate = {c: {k: round(float(np.median(cols[k][idx(c)])), 4) for k in ("geo_open", "jaw")} for c in fc.CUES}
    return {"id": check_id, "git_sha": data["git_sha"], "drop_s": drop_s, "present_rows": len(t),
            "scores": scores, "paired": paired, "open_and_jaw_medians": covariate}


def run(checks, neutral_pct, bar_a, bar_b, key) -> dict:
    """`key` is `digest(checks)` and only keys the cache."""
    runs = {c: analyse(c, neutral_pct, bar_a, bar_b) for c in checks}
    verdict = {s: all(r["scores"][s]["passes_both"] for r in runs.values()) for s in SCORES + (POST_HOC,)}
    return {"runs": runs, "passes_both_in_every_run": verdict, "primary": PRIMARY, "post_hoc": [POST_HOC],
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
