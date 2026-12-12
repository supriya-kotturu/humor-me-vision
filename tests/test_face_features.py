"""D-145 addendum 2026-12-11: face features and the level map, on synthetic rows only (no real log, no real ratings)."""
import json
import pathlib
import sys

import numpy as np
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))

from app import face  # noqa: E402

T0 = 1000.0


def row(t, smile=0.0, squint=0.1, jaw=0.0, present=True, at=None):
    return {"event": "face", "t": t, "at": t if at is None else at, "present": present, "smile": smile,
            "squint": squint, "jaw": jaw}


def stream(start, values, **kw):
    """One face row every 0.1 s from `start`; each value is a smile, or a dict of row fields."""
    return [row(start + i / 10, **(v if isinstance(v, dict) else {"smile": v}), **kw) for i, v in enumerate(values)]


def show_start():
    return {"event": "show_start", "at": T0}


def played(bit, start, end):
    return {"event": "joke_played", "bit": bit, "audio_start_at": start, "audio_end_at": end}


def neutral(n=200, smile=0.0, squint=0.1):
    return stream(T0, [{"smile": smile, "squint": squint}] * n)


def one_bit(values, **kw):
    """A neutral first 20 s, then one bit whose audio is 1100..1101, so its window is 1100..1104."""
    return [show_start(), *neutral(), played(1, 1100.0, 1101.0), *stream(1100.0, values, **kw)]


def feats(rows, bit=1):
    return face.bit_features(rows)["bits"][bit]


# --- baseline ---

def test_baseline_is_the_median_of_the_first_20_s():
    rows = [show_start(), *neutral(200, smile=0.04, squint=0.12), *stream(T0 + 20, [0.9] * 100)]
    b = face.baseline(rows)
    assert (b["smile"], b["squint"], b["source"], b["why"]) == (0.04, 0.12, "first_20s", [])
    assert b["window_rows"] == b["window_present"] == 200


def test_baseline_falls_back_on_low_presence():
    window = [row(T0 + i / 10, 0.5 if i % 2 else 0.0, present=bool(i % 2)) for i in range(200)]
    rows = [show_start(), *window, *stream(T0 + 20, [0.05] * 400)]
    b = face.baseline(rows)
    assert b["source"] == "show_median" and "low_presence" in b["why"]
    assert b["smile"] == pytest.approx(0.05)  # 100 rows at 0.5 and 400 at 0.05


def test_baseline_falls_back_when_the_show_starts_mid_smile():
    rows = [show_start(), *neutral(200, smile=0.3), *stream(T0 + 20, [0.05] * 400)]
    b = face.baseline(rows)
    assert (b["source"], b["why"], b["smile"]) == ("show_median", ["high_smile"], pytest.approx(0.05))


def test_baseline_falls_back_on_too_few_present_rows():
    rows = [show_start(), *neutral(15, smile=0.0), *stream(T0 + 20, [0.06] * 100)]
    b = face.baseline(rows)
    assert (b["source"], b["why"], b["smile"]) == ("show_median", ["few_rows"], pytest.approx(0.06))


def test_baseline_ignores_absent_rows():
    absent = [row(T0 + 19 + i / 10, 0.9, present=False) for i in range(10)]
    b = face.baseline([show_start(), *neutral(190, smile=0.04), *absent])
    assert b["window_present"] == 190 and b["smile"] == 0.04 and b["source"] == "first_20s"


# --- timing and the bit window ---

def test_clock_fallback_to_at_is_counted():
    skewed = [row(1100.0 + i / 10 - 50, 0.4, at=1100.0 + i / 10) for i in range(5)]  # browser clock 50 s off
    near = [row(1100.5 + i / 10, 0.4, at=1100.5 + i / 10 + 1.5) for i in range(5)]    # 1.5 s lag: trusted
    rows = [show_start(), *neutral(), played(1, 1100.0, 1101.0), *skewed, *near]
    out = face.bit_features(rows)
    assert out["fallbacks"] == 5
    assert out["bits"][1]["present_share"] == 1.0 and out["bits"][1]["mean"] == pytest.approx(0.4)


def test_bit_window_runs_from_first_start_to_last_end_plus_3_s():
    rows = [show_start(), *neutral(), played(1, 1100.0, 1101.0), played(1, 1102.0, 1105.0),
            row(1099.9, 0.0), *stream(1100.0, [0.4] * 81), row(1108.1, 0.0)]  # window is 1100.0 .. 1108.0
    f = feats(rows)
    assert f["mean"] == pytest.approx(0.4) and f["above_share"] == 1.0


def test_absent_rows_never_enter_a_feature():
    absent = [row(1100.0 + i / 10, 0.95, jaw=0.9, present=False) for i in range(32, 40)]  # 8 of 40 rows are absent
    f = feats(one_bit([0.3] * 32) + absent)
    assert f["mean"] == pytest.approx(0.3) and f["present_share"] == pytest.approx(0.8)
    assert f["laugh_s"] == 0.0


# --- features on constructed streams ---

def test_mean_above_share_and_baseline_correction():
    rows = [show_start(), *neutral(200, smile=0.1), played(1, 1100.0, 1101.0), *stream(1100.0, [0.1] * 20 + [0.5] * 20)]
    f = feats(rows)
    assert f["mean"] == pytest.approx(0.2) and f["above_share"] == 0.5  # raw 0.1 is baseline 0: not above the line


def test_peak_is_the_95th_percentile_not_the_max():
    f = feats(one_bit([i * 0.01 for i in range(40)]))
    assert f["peak"] == pytest.approx(0.01 * 37.05) and f["peak"] < 0.39


def test_onsets_are_debounced():
    # opens below (armed); smile; 0.4 s below (no re-arm); smile; 0.6 s below (re-armed); smile
    f = feats(one_bit([0.0] * 2 + [0.5] * 3 + [0.0] * 4 + [0.5] * 3 + [0.0] * 6 + [0.5] * 3 + [0.0] * 10))
    assert f["onsets"] == 2


def test_a_window_that_opens_above_the_line_counts_no_onset_for_it():
    f = feats(one_bit([0.5] * 3 + [0.0] * 7 + [0.5] * 3 + [0.0] * 10))
    assert f["onsets"] == 1


def test_duchenne_share_counts_rows_above_the_line_with_squint_over_baseline_plus_margin():
    vals = [{"smile": 0.5, "squint": 0.2}] * 2 + [{"smile": 0.5, "squint": 0.12}] * 2 + [{"smile": 0.0, "squint": 0.9}] * 36
    assert feats(one_bit(vals))["duchenne_share"] == 0.5
    assert feats(one_bit([0.0] * 40))["duchenne_share"] == 0.0


def test_neighbour_delta_first_middle_last_and_alone():
    def show(levels):
        rows = [show_start(), *neutral()]
        for i, level in enumerate(levels):
            start = 1100.0 + 10 * i
            rows += [played(i + 1, start, start + 1.0), *stream(start, [level] * 40)]
        return face.bit_features(rows)["bits"]
    d = {b: f["neighbour_delta"] for b, f in show([0.2, 0.4, 0.9]).items()}
    assert d == {1: pytest.approx(-0.2), 2: pytest.approx(-0.15), 3: pytest.approx(0.5)}
    assert show([0.3])[1]["neighbour_delta"] == 0.0


def test_neighbour_delta_skips_a_neighbour_without_features():
    rows = [show_start(), *neutral(), played(1, 1100.0, 1101.0), *stream(1100.0, [0.2] * 40),
            played(2, 1110.0, 1111.0), played(3, 1120.0, 1121.0), *stream(1120.0, [0.6] * 40)]  # bit 2 has no rows
    bits = face.bit_features(rows)["bits"]
    assert bits[2] is None and bits[1]["neighbour_delta"] == 0.0 and bits[3]["neighbour_delta"] == 0.0


def test_laugh_s_longest_run_and_a_gap_breaks_it():
    laugh = {"smile": 0.9, "jaw": 0.3}
    vals = [laugh] * 15 + [{"smile": 0.9, "jaw": 0.1}] + [laugh] * 8 + [0.0] * 16
    assert feats(one_bit(vals))["laugh_s"] == pytest.approx(1.5)
    vals = [laugh] * 10 + [{"smile": 0.9, "jaw": 0.3, "present": False}] + [laugh] * 12 + [0.0] * 17
    assert feats(one_bit(vals))["laugh_s"] == pytest.approx(1.2)
    # the test is on raw values: a baseline of 0.5 must not turn smile 0.7 into 0.2
    rows = [show_start(), *neutral(200, smile=0.1), played(1, 1100.0, 1101.0), *stream(1100.0, [{"smile": 0.6, "jaw": 0.2}] * 40)]
    assert feats(rows)["laugh_s"] == pytest.approx(4.0)


def test_a_bit_with_less_than_70_percent_face_has_no_features():
    on = [{"smile": 0.3}] * 28
    off = [{"smile": 0.0, "present": False}] * 12
    assert feats(one_bit(on + off)) is not None  # exactly 0.7
    assert feats(one_bit(on[:27] + off + [{"smile": 0.0, "present": False}])) is None


def test_a_show_with_no_face_at_all_gives_none_for_every_bit():
    rows = [show_start(), played(1, 1100.0, 1101.0)]
    assert face.bit_features(rows)["bits"] == {1: None}


# --- pauses ---

def pause(at):
    return {"event": "pause", "paused_at": at}


def resume(at):
    return {"event": "resume", "resumed_at": at}


def test_a_pause_inside_a_bit_window_removes_its_rows_from_every_feature():
    rows = one_bit([0.0] * 20 + [0.9] * 10 + [0.0] * 11)  # rows 1102.0 .. 1102.9 are the 0.9 stretch
    base = feats(rows)
    assert base["above_share"] == pytest.approx(10 / 41)
    paused = feats(rows + [pause(1101.95), resume(1103.0)])
    assert paused["above_share"] == 0.0 and paused["present_share"] == 1.0 and paused["mean"] == 0.0
    # absent rows inside the pause don't lower present_share either
    gone = [row(1102.0 + i / 10, 0.0, present=False) for i in range(10)]
    assert feats(rows + gone + [pause(1101.95), resume(1103.0)])["present_share"] == 1.0


def test_a_pause_in_the_first_20_s_leaves_the_baseline_alone():
    window = neutral(100, smile=0.04) + stream(T0 + 10, [0.9] * 100)  # the high half is paused
    b = face.baseline([show_start(), pause(T0 + 9.95), resume(T0 + 20.5), *window])
    assert b["smile"] == 0.04 and b["source"] == "first_20s" and b["window_rows"] == 100


def test_an_unmatched_pause_runs_to_the_end():
    f = feats(one_bit([0.0] * 20 + [0.9] * 21) + [pause(1102.0)])
    assert f["mean"] == 0.0 and f["present_share"] == 1.0
    assert face.bit_features([show_start(), *neutral(), pause(T0 + 25), played(1, 1100.0, 1101.0),
                              *stream(1100.0, [0.5] * 40)])["bits"][1] is None


def test_duplicate_and_overlapping_pause_rows_do_not_crash():
    rows = one_bit([0.0] * 20 + [0.9] * 21) + [pause(1102.0), pause(1102.5), resume(1103.0), resume(1103.5)]
    assert feats(rows)["above_share"] == pytest.approx(11 / 31)  # the first pause and first resume win


# --- labels and reward ---

def test_bit_levels_last_button_wins_and_null_is_left_out():
    def label(bit, source, level):
        return {"event": "bit_label", "bit": bit, "source": source, "level": level}
    rows = [label(1, "button", 0), label(1, "button", 2), label(1, "detector", 3), label(2, "button", None),
            label(3, "detector", 1)]
    assert face.bit_levels(rows) == {1: 2, 3: 1}
    assert face.reward(2) == pytest.approx(2 / 3) and face.reward(None) is None


# --- the map ---

def make(mean, laugh_s=0.0, noise=0.0):
    return {"mean": mean, "peak": mean * 2 + noise, "above_share": min(1.0, mean * 3), "onsets": 1, "duchenne_share": 0.5,
            "present_share": 0.95, "neighbour_delta": noise - 0.5 * mean, "laugh_s": laugh_s}


def planted(n=30):
    rng = np.random.default_rng(0)
    return [(make(m + rng.normal(0, 0.01), noise=rng.normal(0, 0.01)), level)
            for level, m in ((0, 0.02), (1, 0.15), (2, 0.4)) for _ in range(n)]


def test_fitted_map_recovers_a_planted_pattern():
    data = planted()
    m = face.fit_map(data)
    assert all(m.predict(f) == level for f, level in data)


def test_level_3_comes_from_the_laugh_rule_not_the_fit():
    m = face.fit_map(planted())
    assert m.predict(make(0.02, laugh_s=2.0)) == 3
    assert m.predict(make(0.02, laugh_s=1.9)) == 0
    assert max(m.predict(f) for f, _ in planted()) == 2  # never fitted to 3


def test_a_level_3_rating_trains_as_2():
    m = face.fit_map([(f, 3 if level == 2 else level) for f, level in planted()])
    assert m.predict(make(0.4)) == 2


def test_monotone_guard():
    def m(b1, b2):
        z = [0.0] * len(face.FEATURES)
        return face.FaceMap(z, [1.0] * len(z), {"ge1": z, "ge2": z}, {"ge1": b1, "ge2": b2})
    f = make(0.1)
    assert m(-5, 5).predict(f) == 1   # P(>=2) high, P(>=1) low: 1, not 0 or 2
    assert m(5, -5).predict(f) == 1
    assert m(-5, -5).predict(f) == 0 and m(5, 5).predict(f) == 2


def test_none_features_give_none_and_are_skipped_in_fit():
    m = face.fit_map([(None, 1), *planted()])
    assert m.predict(None) is None


def test_fit_is_deterministic_and_round_trips():
    a, b = face.fit_map(planted()), face.fit_map(planted())
    assert a.to_dict() == b.to_dict()
    back = face.FaceMap.from_dict(json.loads(json.dumps(a.to_dict())))
    assert back.to_dict() == a.to_dict()
    assert all(back.predict(f) == a.predict(f) for f, _ in planted())


def test_a_missing_class_gives_a_constant_not_a_crash():
    m = face.fit_map([(f, level) for f, level in planted() if level < 2])
    assert {m.predict(f) for f, _ in planted()} <= {0, 1}
