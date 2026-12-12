"""Exp 55 (D-145 addendum): which of the face map's 8 features carry the signal? Exploratory, post hoc, decides nothing.

Exp 53 ran once on these 10 shows and failed its gate; that stands. This look at the same data is for the report only and
is not a way to pass the gate: no feature set picked here is adopted, and nothing in `backend/app/face.py` changes.

Usage, with the 10 counted rating-only shows in data/sessions/ (real logs, local only):
    python -m sim.feature_ablation [--record]     # print the result; --record saves reports/metrics/feature_ablation.json

Same data and protocol as Exp 53 (`sim/face_reward.py`, reused as is): leave-one-show-out, quadratic-weighted kappa over
levels 0..3, laugh / no-laugh agreement, bootstrap over shows. Two views: drop one feature and refit (8 runs), or fit one
feature alone (8 runs). Also the full model with the level-3 rule off. Bootstrap: 10,000 resamples of shows, seed 55; one
set of resampled shows is used for every variant and for the full model, so each change is paired.

The fit is `face.fit_map`'s own code path on a column subset (`face._logistic`, same z-scoring, same two cumulative fits,
same cut and guard); with all 8 columns it must give Exp 53's predictions exactly (a test). The level-3 rule (`laugh_s` at
least 2.0 s, over the fitted level) reads the bit's `laugh_s` whatever the subset: it is a rule, not a fitted feature, so
dropping `laugh_s` from the fitted vector leaves the rule as it was. The `no_level3` variant switches the rule off.

Aggregates only come out of this module (a test caps every list at 20 items).
What the numbers lean on: one viewer, one room, 10 shows; nothing here comes from `audience.yaml`.
"""
import argparse
import json
import sys

import numpy as np

from sim import face_reward as fr  # first: it puts backend/ on sys.path
from sim import cache
from app import face  # noqa: E402

NAME = "feature_ablation"
SEED = 55
N_BOOT = 10_000
FULL = "full"


def fit_subset(examples, names, level3=True) -> "SubsetMap":
    """`face.fit_map` on the columns `names` only (kept in `face.FEATURES` order)."""
    cols = [i for i, n in enumerate(face.FEATURES) if n in names]
    pairs = [(f, min(level, 2)) for f, level in examples if f is not None]
    X = np.array([[float(f[face.FEATURES[i]]) for i in cols] for f, _ in pairs])
    levels = np.array([level for _, level in pairs])
    mean, std = X.mean(axis=0), X.std(axis=0)
    std[std == 0] = 1.0
    Z = (X - mean) / std
    coef, bias = {}, {}
    for key, k in (("ge1", 1), ("ge2", 2)):
        coef[key], bias[key] = face._logistic(Z, (levels >= k).astype(float))
    return SubsetMap([face.FEATURES[i] for i in cols], mean, std, coef, bias, level3)


class SubsetMap:
    def __init__(self, names, mean, std, coef, bias, level3):
        self.names, self.mean, self.std, self.coef, self.bias, self.level3 = names, mean, std, coef, bias, level3

    def predict(self, features: dict | None) -> int | None:
        if features is None:
            return None
        if self.level3 and features["laugh_s"] >= face.LAUGH_3_S:
            return 3
        z = (np.array([float(features[n]) for n in self.names]) - self.mean) / self.std
        p = {k: 1 / (1 + np.exp(-(z @ self.coef[k] + self.bias[k]))) for k in ("ge1", "ge2")}
        if p["ge2"] >= face.P_CUT:
            return 2 if p["ge1"] >= face.P_CUT else 1
        return 0 if p["ge1"] < face.P_CUT else 1


def variants() -> dict[str, tuple[tuple[str, ...], bool]]:
    """name -> (fitted features, level-3 rule on)."""
    out = {FULL: (face.FEATURES, True), "no_level3": (face.FEATURES, False)}
    for n in face.FEATURES:
        out[f"drop:{n}"] = (tuple(m for m in face.FEATURES if m != n), True)
    for n in face.FEATURES:
        out[f"only:{n}"] = ((n,), True)
    return out


def held_out_matrices(data: dict[str, dict], names, level3: bool) -> np.ndarray:
    """One confusion matrix per show, each scored by a map fitted on the other shows."""
    mats = []
    for held in data:
        train = [(f, level) for s, d in data.items() if s != held for _, f, level in d["pairs"]]
        fmap = fit_subset(train, names, level3)
        pairs = data[held]["pairs"]
        mats.append(fr.confusion([level for _, _, level in pairs], [fmap.predict(f) for _, f, _ in pairs]))
    return np.array(mats)


def _ci(x) -> list[float]:
    lo, hi = np.percentile(x, [2.5, 97.5])
    return [round(float(lo), 4) + 0.0, round(float(hi), 4) + 0.0]  # + 0.0: no "-0.0" in the record


def paired_bootstrap(mats: dict[str, np.ndarray], rng, n_boot: int, reference: str = FULL) -> dict[str, dict]:
    """Resample shows once; score every variant and the reference on the same resamples. Per variant: kappa and agreement
    with their CIs, and the change from the reference with its CI."""
    n = len(mats[reference])
    pick = rng.integers(n, size=(n_boot, n))
    k, a = {}, {}
    for name, m in mats.items():
        pooled = m[pick].sum(axis=1)
        k[name] = np.array([fr.qwk(x) for x in pooled])
        a[name] = np.array([fr.agreement(x) for x in pooled])
    out = {}
    for name, m in mats.items():
        p = m.sum(axis=0)
        dk, da = k[name] - k[reference], a[name] - a[reference]
        pr = mats[reference].sum(axis=0)
        out[name] = {"qwk": round(fr.qwk(p), 4), "qwk_ci95": _ci(k[name]),
                     "agreement": round(fr.agreement(p), 4), "agree_bits": int(p[0, 0] + p[1:, 1:].sum()),
                     "agreement_ci95": _ci(a[name]),
                     "d_qwk": round(fr.qwk(p) - fr.qwk(pr), 4), "d_qwk_ci95": _ci(dk),
                     "d_agreement": round(fr.agreement(p) - fr.agreement(pr), 4), "d_agreement_ci95": _ci(da),
                     "predicted_3": int(p[:, 3].sum()), "predicted_2": int(p[:, 2].sum())}
    return out


def run(shows, seed, n_boot, key) -> dict:
    """`key` is `fr.digest(...)` and only keys the cache."""
    data = {s: fr.load_show(s) for s in shows}
    mats = {name: held_out_matrices(data, names, l3) for name, (names, l3) in variants().items()}
    mats["majority"] = fr.majority_matrix(mats[FULL])
    res = paired_bootstrap(mats, np.random.default_rng(seed), n_boot)
    return {"bits": int(mats[FULL].sum()), "shows": len(shows), "features": list(face.FEATURES),
            "full": res[FULL], "no_level3": res["no_level3"], "majority": res["majority"],
            "drop_one": {n: res[f"drop:{n}"] for n in face.FEATURES},
            "only_one": {n: res[f"only:{n}"] for n in face.FEATURES},
            "rated_counts": mats[FULL].sum(axis=(0, 2)).tolist(),
            "constants": {"seed": seed, "n_boot": n_boot, "levels": fr.LEVELS}}


def params(shows=fr.SHOWS) -> dict:
    return {"shows": list(shows), "seed": SEED, "n_boot": N_BOOT, "key": fr.digest(shows)}


def stored() -> dict | None:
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
