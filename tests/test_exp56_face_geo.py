"""Exp 56's detector comparison on a made-up check where MediaPipe reads talking as a smile and geo_lift does not."""
import json

import pytest

from sim import face_check as fc
from sim import face_geo as fg

# per cue: (smile, geo_lift, geo_width, geo_open)
VALUES = {"neutral": (0.01, 0.00, 0.40, 0.01), "slight_smile": (0.4, 0.03, 0.45, 0.01), "talking": (0.3, 0.00, 0.40, 0.05),
          "head_left": (0.01, 0.00, 0.30, 0.01)}


def write_check(path, geo=True):
    rows = [{"event": "check_start", "check": {"version": 1, "hold_s": 5, "drop_s": 1, "rounds": 2}, "git_sha": "x"}]
    t = 1000.0
    for rnd in (1, 2):
        for cue in fc.CUES:
            rows.append({"event": "cue", "cue": cue, "round": rnd, "t0": t, "t1": t + 5})
            smile, lift, width, open_ = VALUES.get(cue, VALUES["neutral"])
            for i in range(51):
                jitter = 0.0001 * i if cue == "neutral" else 0.0  # a spread, so the 95th percentile sits above the median
                row = {"event": "face", "present": True, "t": t + i / 10, **{f: 0.0 for f in fc.FEATURES},
                       "smile": smile + jitter, "jaw": open_}
                if geo:
                    row.update(geo_lift=lift + jitter, geo_width=width + jitter, geo_open=open_)
                rows.append(row)
            t += 7
    path.write_text("\n".join(json.dumps({"schema": 2, "session": "a", "at": 1.0, **r}) for r in rows) + "\n", encoding="utf-8")


@pytest.fixture
def check_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(fc, "CHECKS_DIR", tmp_path)
    return tmp_path


def test_geo_lift_passes_where_mediapipe_reads_talking_as_a_smile(check_dir):
    write_check(check_dir / "a.jsonl")
    r = fg.run(["a"], 95, 0.9, 0.1, "k")
    smile, lift = r["runs"]["a"]["scores"]["smile"], r["runs"]["a"]["scores"]["geo_lift"]
    assert smile["bars"]["a"]["outcome"] == "met" and smile["bars"]["b"]["outcome"] == "missed" and smile["bars"]["b"]["share"] == 1.0
    assert lift["outcome"] == "met" and lift["bars"]["b"]["share"] == 0.0
    assert {k: v for k, v in r["outcome"].items() if k != "lift_upper"} == {"smile": "missed", "geo_lift": "met", "geo_width": "met"}
    talk = r["runs"]["a"]["paired"]["talking_smile_minus_geo_lift"]
    assert talk["diff"] == 1.0 and talk["ci95_block"][0] > 0


def test_outcome_reads_the_interval_not_the_point():
    assert fg.outcome([0.92, 1.0], 0.9, at_least=True) == "met"
    assert fg.outcome([0.78, 1.0], 0.9, at_least=True) == "inconclusive"   # point 92% would have "passed"
    assert fg.outcome([0.5, 0.85], 0.9, at_least=True) == "missed"
    assert fg.outcome([0.0, 0.08], 0.1, at_least=False) == "met"
    assert fg.outcome([0.01, 0.14], 0.1, at_least=False) == "inconclusive"
    assert fg.outcome([0.2, 0.5], 0.1, at_least=False) == "missed"
    assert fg.combine(["met", "inconclusive"]) == "inconclusive" and fg.combine(["met", "missed", "inconclusive"]) == "missed"


def test_per_round_shares_average_to_the_pooled_share(check_dir):
    write_check(check_dir / "a.jsonl")
    for v in fg.run(["a"], 95, 0.9, 0.1, "k")["runs"]["a"]["scores"].values():
        for b in v["bars"].values():
            assert abs(sum(b["per_round"].values()) / 2 - b["share"]) < 1e-3


def test_paired_diff_is_the_observed_difference(check_dir):
    write_check(check_dir / "a.jsonl")
    run = fg.run(["a"], 95, 0.9, 0.1, "k")["runs"]["a"]
    sc, p = run["scores"], run["paired"]
    assert p["talking_smile_minus_geo_width"]["diff"] == round(sc["smile"]["bars"]["b"]["share"] - sc["geo_width"]["bars"]["b"]["share"], 3)


def test_the_neutral_line_is_resampled(check_dir):
    # one high neutral second out of 8 sets the line; a resample that misses it (about 1 in 3) drops the line below talking,
    # so the talking interval must widen. With the line held fixed it would be exactly [0, 0].
    write_check(check_dir / "a.jsonl")
    rows = [json.loads(line) for line in (check_dir / "a.jsonl").read_text(encoding="utf-8").splitlines()]
    cue = None
    for r in rows:
        if r["event"] == "cue":
            cue = r
        elif r["event"] == "face" and r["present"] and cue is not None:
            if cue["cue"] == "neutral":
                r["smile"] = 0.2 if cue["round"] == 1 and 1 <= r["t"] - cue["t0"] < 2 else 0.0
            if cue["cue"] == "talking":
                r["smile"] = 0.1
    (check_dir / "a.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    b = fg.run(["a"], 95, 0.9, 0.1, "k")["runs"]["a"]["scores"]["smile"]["bars"]["b"]
    assert b["share"] == 0.0 and b["ci95_block"] == [0.0, 1.0] and b["outcome"] == "inconclusive"


def test_head_turn_shift_shows_foreshortened_width(check_dir):
    write_check(check_dir / "a.jsonl")
    shift = fg.run(["a"], 95, 0.9, 0.1, "k")["runs"]["a"]["scores"]["geo_width"]["head_turn_shift"]
    assert shift["head_left"] < -0.05


def test_a_check_without_geo_ratios_is_refused(check_dir):
    write_check(check_dir / "a.jsonl", geo=False)
    with pytest.raises(ValueError, match="D-147"):
        fg.analyse("a", 95, 0.9, 0.1)


def test_a_check_with_some_rows_lacking_geo_is_refused_not_a_keyerror(check_dir):
    write_check(check_dir / "a.jsonl")
    lines = (check_dir / "a.jsonl").read_text(encoding="utf-8").splitlines()
    last = json.loads(lines[-2])
    for k in ("geo_lift", "geo_width", "geo_open"):
        last.pop(k, None)
    lines[-2] = json.dumps(last)
    (check_dir / "a.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="geo_lift"):
        fg.analyse("a", 95, 0.9, 0.1)


def test_record_holds_aggregates_only(check_dir):
    write_check(check_dir / "a.jsonl")
    r = fg.run(["a"], 95, 0.9, 0.1, "k")

    def longest(x):
        if isinstance(x, list):
            return max([len(x)] + [longest(i) for i in x])
        return max([longest(v) for v in x.values()], default=0) if isinstance(x, dict) else 0

    assert longest(r) <= 20


def test_lift_upper_removes_half_the_opening(check_dir):
    write_check(check_dir / "a.jsonl")
    cols = fg._cols(fc.load_check("a")["face"])
    assert abs(cols["lift_upper"] - (cols["geo_lift"] - cols["geo_open"] / 2)).max() < 1e-12
