"""Exp 53's machinery on made-up bits: the kappa arithmetic, the leave-one-show-out split, the bootstrap, the record."""
import json
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))

from app import face  # noqa: E402
from sim import face_reward as fr  # noqa: E402


def test_qwk_matches_a_hand_computed_example():
    # rated 0,1,2,3 against predicted 0,1,2,2: observed weighted disagreement 1/9, chance 8/9, kappa 1 - 1/8
    m = fr.confusion([0, 1, 2, 3], [0, 1, 2, 2])
    assert abs(fr.qwk(m) - 0.875) < 1e-12
    assert fr.qwk(fr.confusion([0, 1, 2, 3, 1], [0, 1, 2, 3, 1])) == 1.0
    assert abs(fr.qwk(fr.confusion([0, 0, 1, 1], [1, 1, 0, 0])) - (-1.0)) < 1e-12


def test_qwk_with_no_spread_is_zero_not_one():
    assert fr.qwk(fr.confusion([0, 0, 0], [0, 0, 0])) == 0.0
    assert fr.qwk(fr.confusion([0, 1, 2], [1, 1, 1])) == 0.0  # a constant predictor has no skill
    assert fr.qwk(np.zeros((4, 4), dtype=np.int64)) == 0.0


def test_agreement_is_laugh_against_no_laugh_so_a_1_for_a_3_still_agrees():
    m = fr.confusion([0, 1, 3, 2, 0], [0, 3, 1, 0, 1])
    assert fr.agreement(m) == 3 / 5  # bits 1, 2 and 3 agree on laugh; bits 4 and 5 do not


def synthetic(n_shows=10, per_show=6, seed=0):
    rng = np.random.default_rng(seed)
    data = {}
    for s in range(n_shows):
        pairs = []
        for b in range(1, per_show + 1):
            level = int(rng.choice([0, 0, 1, 2]))
            f = {name: float(rng.normal(0.1 * level, 0.1)) for name in face.FEATURES}
            f.update(laugh_s=0.0, present_share=1.0, onsets=int(level), tag=(s, b))
            pairs.append((b, f, level))
        data[f"s{s}"] = {"pairs": pairs, "bits": per_show + 1, "no_features": 1, "no_rating": 0, "readout": s % 2 == 0,
                         "baseline": "first_20s", "fallbacks": 0}
    return data


def test_no_show_is_in_its_own_training_fold(monkeypatch):
    data = synthetic()
    seen = []
    real = face.fit_map

    def spy(examples):
        seen.append({f["tag"][0] for f, _ in examples})
        return real(examples)

    monkeypatch.setattr(face, "fit_map", spy)
    folds = fr.leave_one_out(data)
    assert len(seen) == len(data) == len(folds)
    for i, trained_on in enumerate(seen):
        assert i not in trained_on and len(trained_on) == len(data) - 1
    assert all(len(bits) == len(rated) == len(pred) for bits, rated, pred, _ in folds.values())


def test_bootstrap_is_deterministic_for_a_seed_and_moves_with_it():
    rng = np.random.default_rng(1)
    mats = np.array([fr.confusion(rng.integers(0, 3, 8), rng.integers(0, 3, 8)) for _ in range(10)])
    a = fr.bootstrap(mats, np.random.default_rng(53), 500)
    assert a == fr.bootstrap(mats, np.random.default_rng(53), 500)
    assert a != fr.bootstrap(mats, np.random.default_rng(54), 500)
    assert a["qwk_ci95"][0] <= a["qwk_ci95"][1] and a["agreement_ci95"][0] <= a["agreement_ci95"][1]


def test_majority_baseline_has_no_skill():
    mats = np.array([fr.confusion([0, 0, 1], [0, 1, 1]), fr.confusion([0, 2, 0], [2, 2, 0])])
    base = fr.majority_matrix(mats)
    assert base.sum() == mats.sum() and fr.qwk(base.sum(axis=0)) == 0.0
    assert fr.agreement(base.sum(axis=0)) == 4 / 6  # four of six bits are rated 0 ("no laugh")


def test_run_gate_follows_its_bar_and_the_record_holds_aggregates_only(monkeypatch):
    data = synthetic()
    monkeypatch.setattr(fr, "load_show", lambda s: data[s])
    res = fr.run(list(data), 53, 300, 0.6, 0.8, 5, "k")
    again = fr.run(list(data), 53, 300, 0.6, 0.8, 5, "k")
    assert res == again
    g = res["gate"]
    assert g["passes"] == (g["qwk_low"] >= 0.6 and g["agreement_low"] >= 0.8)
    assert res["pooled"]["bits"] == 60 and res["first_shows"]["shows"] == 5 and sum(map(sum, res["confusion"])) == 60
    assert not fr.run(list(data), 53, 300, 0.99999, 0.8, 5, "k")["gate"]["passes"] or g["passes"]

    def longest(x):
        if isinstance(x, list):
            return max([len(x)] + [longest(i) for i in x])
        return max([longest(v) for v in x.values()], default=0) if isinstance(x, dict) else 0

    assert longest(res) <= 20
    text = json.dumps(res)
    assert "tag" not in text and "text" not in text and "joke" not in text
