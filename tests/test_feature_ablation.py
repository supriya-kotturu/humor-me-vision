"""Exp 55's machinery: the subset fit equals Exp 53's on all 8 features, uses only the chosen ones, the bootstrap is paired
and deterministic, and the record is aggregates only."""
import json
import pathlib
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))

from app import face  # noqa: E402
from sim import face_reward as fr  # noqa: E402
from sim import feature_ablation as fa  # noqa: E402
from tests.test_face_reward import synthetic  # noqa: E402


def test_full_subset_gives_exactly_face_fit_map_predictions():
    data = synthetic(seed=3)
    for held in ("s0", "s5"):
        train = [(f, lv) for s, d in data.items() if s != held for _, f, lv in d["pairs"]]
        ref, sub = face.fit_map(train), fa.fit_subset(train, face.FEATURES)
        assert np.allclose(sub.mean, ref.mean) and np.allclose(sub.std, ref.std)
        assert np.array_equal(sub.coef["ge1"], ref.coef["ge1"]) and sub.bias == ref.bias
        assert [sub.predict(f) for _, f, _ in data[held]["pairs"]] == [ref.predict(f) for _, f, _ in data[held]["pairs"]]


def test_a_subset_fit_reads_only_its_features():
    data = synthetic(seed=4)
    train = [(f, lv) for d in data.values() for _, f, lv in d["pairs"]]
    only = {n: fa.fit_subset(train, (n,)) for n in face.FEATURES}
    assert all(m.names == [n] and len(m.mean) == 1 and len(m.coef["ge1"]) == 1 for n, m in only.items())
    probe = dict(train[0][0])
    base = only["mean"].predict(probe)
    scrambled = {k: (v * 100 if k != "mean" and k != "laugh_s" else v) for k, v in probe.items() if k != "tag"}
    assert only["mean"].predict(scrambled) == base  # features outside the subset are never read
    drop = fa.fit_subset(train, tuple(n for n in face.FEATURES if n != "peak"))
    assert "peak" not in drop.names and len(drop.names) == 7


def test_level3_rule_survives_dropping_laugh_s_and_can_be_switched_off():
    data = synthetic(seed=5)
    train = [(f, lv) for d in data.values() for _, f, lv in d["pairs"]]
    f = dict(train[0][0], laugh_s=2.5)
    assert fa.fit_subset(train, ("mean", "peak")).predict(f) == 3
    assert fa.fit_subset(train, face.FEATURES, level3=False).predict(f) in (0, 1, 2)


def test_variants_are_full_nolevel3_eight_drops_eight_onlys():
    v = fa.variants()
    assert len(v) == 18 and v[fa.FULL] == (face.FEATURES, True) and v["no_level3"] == (face.FEATURES, False)
    assert all(len(v[f"drop:{n}"][0]) == 7 and n not in v[f"drop:{n}"][0] for n in face.FEATURES)
    assert all(v[f"only:{n}"][0] == (n,) for n in face.FEATURES)


def _mats(seed):
    rng = np.random.default_rng(seed)
    return np.array([fr.confusion(rng.integers(0, 3, 8), rng.integers(0, 3, 8)) for _ in range(10)])


def test_paired_bootstrap_is_deterministic_paired_and_zero_for_the_reference():
    mats = {fa.FULL: _mats(1), "x": _mats(2)}
    a = fa.paired_bootstrap(mats, np.random.default_rng(55), 400)
    assert a == fa.paired_bootstrap(mats, np.random.default_rng(55), 400)
    assert a != fa.paired_bootstrap(mats, np.random.default_rng(56), 400)
    assert a[fa.FULL]["d_qwk"] == 0 and a[fa.FULL]["d_qwk_ci95"] == [0, 0]
    # paired: the change's CI is not the difference of the two CIs' ends; a variant equal to the reference has change 0
    same = fa.paired_bootstrap({fa.FULL: mats[fa.FULL], "y": mats[fa.FULL].copy()}, np.random.default_rng(1), 200)
    assert same["y"]["d_qwk_ci95"] == [0, 0] and same["y"]["d_agreement_ci95"] == [0, 0]
    assert a["x"]["d_qwk"] == round(a["x"]["qwk"] - a[fa.FULL]["qwk"], 3) or abs(a["x"]["d_qwk"] - (a["x"]["qwk"] - a[fa.FULL]["qwk"])) < 2e-4


def test_run_record_is_aggregates_only(monkeypatch):
    data = synthetic()
    monkeypatch.setattr(fr, "load_show", lambda s: data[s])
    res = fa.run(list(data), 55, 200, "k")
    assert res == fa.run(list(data), 55, 200, "k")
    assert set(res["drop_one"]) == set(res["only_one"]) == set(face.FEATURES) and res["bits"] == 60

    def longest(x):
        if isinstance(x, list):
            return max([len(x)] + [longest(i) for i in x])
        return max([longest(v) for v in x.values()], default=0) if isinstance(x, dict) else 0

    assert longest(res) <= 20
    text = json.dumps(res)
    assert "tag" not in text and "text" not in text and "joke" not in text


@pytest.mark.skipif(fr.digest(fr.SHOWS) == "missing", reason="needs the 10 local session logs")
def test_full_features_reproduce_exp_53_on_the_real_logs():
    data = {s: fr.load_show(s) for s in fr.SHOWS}
    m = fa.held_out_matrices(data, face.FEATURES, True).sum(axis=0)
    assert round(fr.qwk(m), 3) == 0.548 and int(m[0, 0] + m[1:, 1:].sum()) == 56 and int(m.sum()) == 80
    ref = np.array(json.loads((fr.ROOT / "reports/metrics/face_reward.json").read_text(encoding="utf-8"))["results"]["confusion"])
    assert np.array_equal(m, ref)


def test_the_committed_record_agrees_with_exp_53():
    res = fa.stored()
    exp53 = fr.stored()
    assert res and exp53
    assert res["full"]["qwk"] == exp53["pooled"]["qwk"] and round(res["full"]["qwk"], 3) == 0.548 and res["full"]["agree_bits"] == 56
    assert res["majority"]["agree_bits"] == 46
