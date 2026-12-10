"""Exp 54's analysis on a made-up check log: the bars, the dropped second, the pose signs, the jaw spread."""
import json

import numpy as np
import pytest

from sim import face_check as fc

SMILE = {"neutral": 0.01, "slight_smile": 0.4, "talking": 0.01}


def write_check(path, talking_smile=0.01):
    rows = [{"event": "check_start", "check": {"version": 1, "hold_s": 5, "drop_s": 1, "rounds": 2}, "git_sha": "x"}]
    t = 1000.0
    for rnd in (1, 2):
        for cue in fc.CUES:
            rows.append({"event": "cue", "cue": cue, "round": rnd, "t0": t, "t1": t + 5})
            for i in range(51):
                s = SMILE.get(cue, 0.0)
                if cue == "talking":
                    s = talking_smile
                if cue == "neutral":
                    s += 0.0001 * i  # a spread, so the 95th percentile is above the median
                if cue == "slight_smile" and i < 10:
                    s = 0.0  # inside the dropped second; zero here, so counting it would break the 100% below
                rows.append({"event": "face", "present": True, "t": t + i / 10, **{f: 0.0 for f in fc.FEATURES},
                             "smile": s, "yaw": {"head_left": 20.0, "head_right": -30.0}.get(cue, 0.0),
                             "pitch": {"head_up": -20.0, "head_down": 25.0}.get(cue, 5.0)})
            t += 7
    rows.append({"event": "face", "present": False, "t": t, **{f: 0.0 for f in fc.FEATURES}})
    path.write_text("\n".join(json.dumps({"schema": 2, "session": "a", "at": 1.0, **r}) for r in rows) + "\n", encoding="utf-8")


@pytest.fixture
def check_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(fc, "CHECKS_DIR", tmp_path)
    return tmp_path


def test_bars_pose_and_dropped_second(check_dir):
    write_check(check_dir / "a.jsonl")
    r = fc.analyse("a", None, 95, 0.9, 0.1)
    assert r["absent_rows"] == 1 and r["drop_s"] == 1
    a, b = r["bars"]["a"], r["bars"]["b"]
    assert a["windows"] == 82 and a["share"] == 1.0 and a["passes"]   # the 10 zero rows at the start sit inside the dropped second
    assert b["share"] == 0.0 and b["passes"]
    assert r["pose"]["yaw"]["diff"] == {"head_left": 20.0, "head_right": -30.0} and r["pose"]["yaw"]["passes"]
    assert r["pose"]["pitch"]["diff"] == {"head_up": -25.0, "head_down": 20.0} and r["pose"]["pitch"]["passes"]
    assert a["ci95_block"][0] <= a["share"] <= a["ci95_block"][1]


def test_talking_above_the_line_fails_bar_b(check_dir):
    write_check(check_dir / "a.jsonl", talking_smile=0.5)
    r = fc.analyse("a", None, 95, 0.9, 0.1)
    assert r["bars"]["b"]["share"] == 1.0 and not r["bars"]["b"]["passes"]


def test_rolling_std_is_zero_for_a_still_jaw_and_positive_for_a_moving_one():
    t = np.arange(0, 3, 0.1)
    assert fc.rolling_std(t, np.full(len(t), 0.3)).max() < 1e-9
    assert fc.rolling_std(t, np.where(np.arange(len(t)) % 2, 0.5, 0.0)).min() > fc.JAW_STD


def test_record_holds_aggregates_only(check_dir):
    write_check(check_dir / "a.jsonl")
    r = fc.analyse("a", None, 95, 0.9, 0.1)

    def longest(x):
        if isinstance(x, list):
            return max([len(x)] + [longest(i) for i in x])
        return max([longest(v) for v in x.values()], default=0) if isinstance(x, dict) else 0

    assert longest(r) <= 20
    assert len(r["smile_bins"]["talking"]["1"]) == 14
    assert set(r["smile_spread"]["talking"]) == {"n", "above_line", "p5", "p25", "p50", "p75", "p95"}
