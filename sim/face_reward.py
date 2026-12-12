"""Exp 53 (D-145): does a face map, fitted leave-one-show-out on the operator's own bit ratings, agree with those ratings?

Usage, with the 10 counted rating-only shows in data/sessions/ (real logs, local only):
    python -m sim.face_reward [--record]     # print the result; --record saves reports/metrics/face_reward.json

Runs once, with its bar fixed in D-145 before the data: the low end of the 95% CI over shows must be at least 0.6 for
quadratic-weighted kappa (levels 0..3) and at least 0.8 for laugh / no-laugh agreement (laugh = level 1 or more; D-60's bar).
Every constant lives in `backend/app/face.py` (frozen in the PR 5 addendum); nothing here is tuned.

Each held-out show is predicted by a map fitted on the other 9 shows' bits (`face.fit_map`), so no show is scored by a map
that has seen it. A bit with no features (present share under 0.7) or no rating is dropped and counted. A predicted 3 is a
plain disagreement unless the rating was 3 (the level-3 rule cannot be validated on data with no 3s).

Bootstrap: shows are resampled with replacement (a show is the unit; its bits are not independent), the pooled statistic is
recomputed, 95% percentile interval. A kappa with no spread in the resample (all ratings or all predictions one level, so the
chance-disagreement is 0) is scored 0.0, never 1.0, and the count of those resamples is recorded.

Aggregates only come out of this module: counts, shares, CIs and per-fold coefficients. Never a bit's face values, its
prediction or its text (a test caps every list in the record at 20 items).

What the numbers lean on: one viewer, one room, 10 shows; nothing here comes from `audience.yaml`.
"""
import argparse
import hashlib
import json
import pathlib
import sys

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import face  # noqa: E402
from app.log import read_session  # noqa: E402
from sim import cache  # noqa: E402

NAME = "face_reward"
SESSIONS_DIR = ROOT / "data" / "sessions"
SHOWS = ("1b43c473ca82", "434fc1cccff6", "3554d05f3580", "c59f58acb6ca", "88002f57b2bf",
         "52ea5049e098", "d80ea448ab02", "2e3f2d712e18", "3724413a3cb0", "4fdaa9aab355")
LEVELS = 4
SEED = 53
N_BOOT = 10_000
KAPPA_MIN = 0.6
AGREE_MIN = 0.8
FIRST_N = 5


def digest(shows) -> str:
    """Names and bytes of the logs read, so a changed log re-runs and an absent one is `missing`."""
    h = hashlib.sha256()
    for s in shows:
        path = SESSIONS_DIR / f"{s}.jsonl"
        if not path.exists():
            return "missing"
        h.update(path.name.encode() + path.read_bytes())
    return h.hexdigest()[:16]


def confusion(rated, predicted) -> np.ndarray:
    """Counts with rated on the rows and predicted on the columns, levels 0..3."""
    m = np.zeros((LEVELS, LEVELS), dtype=np.int64)
    for r, p in zip(rated, predicted):
        m[r, p] += 1
    return m


def _weights() -> np.ndarray:
    return (np.arange(LEVELS)[:, None] - np.arange(LEVELS)[None, :]) ** 2 / (LEVELS - 1) ** 2


def _chance(m: np.ndarray) -> float:
    """Weighted disagreement expected by chance; 0 when the ratings or the predictions sit on one level."""
    n = m.sum()
    return float((_weights() * np.outer(m.sum(1), m.sum(0)) / n).sum()) if n else 0.0


def qwk(m: np.ndarray) -> float:
    """Quadratic-weighted kappa of a confusion matrix; 0.0 when chance disagreement is 0 (no spread to measure)."""
    denom = _chance(m)
    return 0.0 if denom == 0 else float(1 - (_weights() * m).sum() / denom)


def agreement(m: np.ndarray) -> float:
    """Share of bits where 'laugh' (level 1 or more) is predicted exactly when it was rated."""
    n = m.sum()
    return float((m[0, 0] + m[1:, 1:].sum()) / n) if n else 0.0


def bootstrap(mats: np.ndarray, rng, n_boot: int) -> dict:
    """`mats` is one confusion matrix per show. Resample shows with replacement; 95% percentile interval of each statistic."""
    pick = rng.integers(len(mats), size=(n_boot, len(mats)))
    pooled = mats[pick].sum(axis=1)
    k = np.array([qwk(m) for m in pooled])
    a = np.array([agreement(m) for m in pooled])
    degenerate = int(sum(1 for m in pooled if m.sum() and _chance(m) == 0))
    lo, hi = np.percentile(k, [2.5, 97.5]), np.percentile(a, [2.5, 97.5])
    return {"qwk_ci95": [round(float(lo[0]), 4), round(float(lo[1]), 4)],
            "agreement_ci95": [round(float(hi[0]), 4), round(float(hi[1]), 4)], "degenerate_resamples": degenerate}


def stats(mats: np.ndarray, rng, n_boot: int) -> dict:
    m = mats.sum(axis=0)
    return {"shows": len(mats), "bits": int(m.sum()), "qwk": round(qwk(m), 4), "agreement": round(agreement(m), 4),
            **bootstrap(mats, rng, n_boot)}


def majority_matrix(mats: np.ndarray) -> np.ndarray:
    """What 'no skill' predicts: every held-out bit gets the most common rating. Ties go to the lower level."""
    rated = mats.sum(axis=(0, 2))
    out = np.zeros_like(mats)
    out[:, :, int(np.argmax(rated))] = mats.sum(axis=2)
    return out


def load_show(show: str) -> dict:
    rows = read_session(SESSIONS_DIR / f"{show}.jsonl")
    feats = face.bit_features(rows)
    levels = face.bit_levels(rows)
    pairs, no_features, no_rating = [], 0, 0
    for bit, f in sorted(feats["bits"].items()):
        if f is None:
            no_features += 1
        elif bit not in levels:
            no_rating += 1
        else:
            pairs.append((bit, f, levels[bit]))
    start = next(r for r in rows if r["event"] == "show_start")
    readout = bool(start.get("smile_readout")) or any(r["event"] == "view" and r["lines"] for r in rows)
    return {"pairs": pairs, "bits": len(feats["bits"]), "no_features": no_features, "no_rating": no_rating,
            "readout": readout, "baseline": feats["baseline"]["source"], "fallbacks": feats["fallbacks"]}


def leave_one_out(data: dict[str, dict]) -> dict[str, tuple[list[int], list[int], list[int], face.FaceMap]]:
    """show -> (bit ids, rated, predicted, the map fitted on the other shows). A show is never in its own training fold."""
    out = {}
    for held in data:
        train = [(f, level) for s, d in data.items() if s != held for _, f, level in d["pairs"]]
        fmap = face.fit_map(train)
        pairs = data[held]["pairs"]
        out[held] = ([b for b, _, _ in pairs], [level for _, _, level in pairs], [fmap.predict(f) for _, f, _ in pairs], fmap)
    return out


def run(shows, seed, n_boot, kappa_min, agree_min, first_n, key) -> dict:
    """`key` is `digest(...)` and only keys the cache; the show list and the bar are the other params."""
    data = {s: load_show(s) for s in shows}
    folds = leave_one_out(data)
    mats = np.array([confusion(r, p) for _, r, p, _ in folds.values()])
    rng = np.random.default_rng(seed)
    pooled = stats(mats, rng, n_boot)
    first = stats(mats[:first_n], np.random.default_rng(seed), n_boot)
    base = majority_matrix(mats)
    majority_level = int(np.argmax(mats.sum(axis=(0, 2))))
    baseline = {"level": majority_level, **stats(base, np.random.default_rng(seed), n_boot)}
    m = mats.sum(axis=0)

    gate_k, gate_a = pooled["qwk_ci95"][0] >= kappa_min, pooled["agreement_ci95"][0] >= agree_min
    per_show = {s: {"bits": int(x.sum()), "qwk": round(qwk(x), 4), "agreement": round(agreement(x), 4)} for s, x in zip(shows, mats)}

    by_bit = {}
    for s, (bits, rated, predicted, _) in folds.items():
        for b, r, p in zip(bits, rated, predicted):
            e = by_bit.setdefault(b, {"bits": 0, "agree": 0})
            e["bits"] += 1
            e["agree"] += (r >= 1) == (p >= 1)
    by_position = {str(b): {**e, "agreement": round(e["agree"] / e["bits"], 4)} for b, e in sorted(by_bit.items())}

    readout = {}
    for name, on in (("readout_on", True), ("readout_off", False)):
        sel = [i for i, s in enumerate(shows) if data[s]["readout"] == on]
        mm = mats[sel].sum(axis=0) if sel else np.zeros((LEVELS, LEVELS), dtype=np.int64)
        readout[name] = {"shows": len(sel), "bits": int(mm.sum()), "agreement": round(agreement(mm), 4)}

    rated_n, predicted_n = m.sum(axis=1), m.sum(axis=0)
    return {
        "bar": {"kappa_min": kappa_min, "agree_min": agree_min, "first_n_shows": first_n},
        "gate": {"qwk_low": pooled["qwk_ci95"][0], "agreement_low": pooled["agreement_ci95"][0],
                 "qwk_pass": bool(gate_k), "agreement_pass": bool(gate_a), "passes": bool(gate_k and gate_a)},
        "pooled": pooled, "first_shows": first, "majority_baseline": baseline,
        "confusion": m.tolist(), "rated_counts": rated_n.tolist(), "predicted_counts": predicted_n.tolist(),
        "level_2": {"rated": int(rated_n[2]), "predicted": int(predicted_n[2]), "rated_2_predicted_2": int(m[2, 2])},
        "level_3": {"rated": int(rated_n[3]), "predicted": int(predicted_n[3])},
        "per_show": per_show, "by_position": by_position, "smile_readout": readout,
        "drops": {s: {"bits": d["bits"], "no_features": d["no_features"], "no_rating": d["no_rating"],
                      "baseline": d["baseline"], "fallbacks": d["fallbacks"]} for s, d in data.items()},
        "fold_maps": {s: {"n_train": sum(len(data[o]["pairs"]) for o in data if o != s), **f.to_dict()} for s, (_, _, _, f) in folds.items()},
        "constants": {"seed": seed, "n_boot": n_boot, "levels": LEVELS},
    }


def params(shows=SHOWS) -> dict:
    return {"shows": list(shows), "seed": SEED, "n_boot": N_BOOT, "kappa_min": KAPPA_MIN, "agree_min": AGREE_MIN,
            "first_n": FIRST_N, "key": digest(shows)}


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
        sys.exit("a session log is missing under data/sessions")
    res = cache.run_or_load(NAME, run, rerun=a.record, **p) if a.record else run(**p)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
