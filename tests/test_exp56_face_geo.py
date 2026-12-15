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
    assert smile["bars"]["a"]["passes"] and not smile["bars"]["b"]["passes"] and smile["bars"]["b"]["share"] == 1.0
    assert lift["passes_both"] and lift["bars"]["b"]["share"] == 0.0
    assert {k: v for k, v in r["passes_both_in_every_run"].items() if k != "lift_upper"} == {"smile": False, "geo_lift": True, "geo_width": True}
    talk = r["runs"]["a"]["paired"]["talking_smile_minus_geo_lift"]
    assert talk["diff"] == 1.0 and talk["ci95_block"][0] > 0


def test_head_turn_shift_shows_foreshortened_width(check_dir):
    write_check(check_dir / "a.jsonl")
    shift = fg.run(["a"], 95, 0.9, 0.1, "k")["runs"]["a"]["scores"]["geo_width"]["head_turn_shift"]
    assert shift["head_left"] < -0.05


def test_a_check_without_geo_ratios_is_refused(check_dir):
    write_check(check_dir / "a.jsonl", geo=False)
    with pytest.raises(ValueError, match="D-147"):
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
