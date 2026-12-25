"""D-146 addendum: POST /face-check validates a guided face check, then logs it as numbers only."""
import copy
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))
pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from app import face_check  # noqa: E402
from app.log import read_session  # noqa: E402
from app.main import app  # noqa: E402

ROW = {"type": "face", "t": 1765200000.25, "smile": 0.4, "squint": 0.2, "jaw": 0.1, "present": True, "yaw": -3.0}
BODY = {
    "check": {"version": 1, "hold_s": 5, "drop_s": 1, "rounds": 2, "seed": 7, "delegate": "GPU"},
    "cues": [{"cue": "neutral", "round": 1, "t0": 1765200000.0, "t1": 1765200005.0},
             {"cue": "head_up", "round": 2, "t0": 1765200010.0, "t1": 1765200015.0}],
    "rows": [ROW, {**ROW, "t": 1765200000.35}, {**ROW, "t": 1765200000.45}],
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(face_check, "checks_dir", tmp_path)
    return TestClient(app)


def mutated(fn):
    body = copy.deepcopy(BODY)
    fn(body)
    return body


def test_a_good_check_is_logged_in_order(client, tmp_path):
    r = client.post("/face-check", json=BODY)
    assert r.status_code == 200
    out = r.json()
    assert len(out["id"]) == 12 and out["rows"] == 3 and out["cues"] == 2
    rows = read_session(tmp_path / f"{out['id']}.jsonl")
    assert [x["event"] for x in rows] == ["check_start", "cue", "cue", "face", "face", "face"]
    assert rows[0]["check"] == BODY["check"] and rows[0]["session"] == out["id"] and rows[0]["schema"] == 2
    assert rows[1]["cue"] == "neutral" and rows[2]["round"] == 2
    assert rows[3]["t"] == ROW["t"] and "type" not in rows[3] and "at" in rows[3]


CASES = {
    "extra image key on a row": lambda b: b["rows"].append({**ROW, "image": "x"}),
    "frame key on a row": lambda b: b["rows"].append({**ROW, "frame": [1]}),
    "base64 string value": lambda b: b["rows"].append({**ROW, "smile": "iVBORw0KGgoAAAANSUhEUg=="}),
    "nested object": lambda b: b["rows"].append({**ROW, "smile": {"a": 1}}),
    "row out of range": lambda b: b["rows"].append({**ROW, "smile": 2}),
    "row not an object": lambda b: b["rows"].append("data:image/png;base64,AAAA"),
    "extra top-level key": lambda b: b.update(image="x"),
    "extra check key": lambda b: b["check"].update(note="x"),
    "extra cue key": lambda b: b["cues"][0].update(thumb="x"),
    "unknown cue": lambda b: b["cues"][0].update(cue="juggle"),
    "round too high": lambda b: b["cues"][0].update(round=3),
    "t0 equals t1": lambda b: b["cues"][0].update(t1=b["cues"][0]["t0"]),
    "t0 after t1": lambda b: b["cues"][0].update(t0=b["cues"][0]["t1"] + 1),
    "drop not under hold": lambda b: b["check"].update(drop_s=5),
    "rounds too many": lambda b: b["check"].update(rounds=6),
    "bad delegate": lambda b: b["check"].update(delegate="TPU"),
    "bool seed": lambda b: b["check"].update(seed=True),
    "too many rows": lambda b: b.update(rows=[ROW] * (face_check.MAX_ROWS + 1)),
    "too many cues": lambda b: b.update(cues=[BODY["cues"][0]] * (face_check.MAX_CUES + 1)),
    "missing rows": lambda b: b.pop("rows"),
}


@pytest.mark.parametrize("name", CASES)
def test_a_bad_check_is_rejected_and_writes_nothing(client, tmp_path, name):
    r = client.post("/face-check", json=mutated(CASES[name]))
    assert r.status_code == 400 and r.json()["detail"]
    assert list(tmp_path.iterdir()) == []


def test_a_non_finite_time_is_rejected(client, tmp_path):
    raw = '{"check": %s, "cues": [{"cue": "neutral", "round": 1, "t0": 1, "t1": Infinity}], "rows": []}'
    import json
    r = client.post("/face-check", content=raw % json.dumps(BODY["check"]), headers={"content-type": "application/json"})
    assert r.status_code == 400 and list(tmp_path.iterdir()) == []


def test_a_body_over_the_cap_or_not_json_is_rejected(client, tmp_path, monkeypatch):
    monkeypatch.setattr(face_check, "MAX_BYTES", 100)
    assert client.post("/face-check", json=BODY).status_code == 400
    monkeypatch.undo()
    monkeypatch.setattr(face_check, "checks_dir", tmp_path)
    assert client.post("/face-check", content=b"not json").status_code == 400
    assert list(tmp_path.iterdir()) == []


def test_cue_names_are_the_fixed_fourteen():
    assert len(face_check.CUES) == 14 and len(set(face_check.CUES)) == 14
