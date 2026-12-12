"""D-145: the browser's face features are accepted as numbers only, logged as `face` rows, and never reach replay."""
import importlib
import json
import math
import pathlib
import sys
import types

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))

from app.director import finished_bits, load_director  # noqa: E402
from app.log import SessionLog, read_session, validate  # noqa: E402
from app.log import FACE_T_MAX  # noqa: E402
from app.protocol import FaceBudget, FaceError, ProtocolError, parse  # noqa: E402
from sim import acceptance, show_ledger  # noqa: E402
from tests.test_replay import clock, same, show  # noqa: E402,F401

FACE = {"type": "face", "t": 1765200000.25, "smile": 0.4, "squint": 0.2, "jaw": 0.1, "present": True}
FIELDS = ("t", "smile", "squint", "jaw", "present")
V2 = {"brow_down": 0.1, "frown": 0.0, "press": 0.2, "blink": 0.05, "gaze_away": 0.3, "yaw": -12.5, "pitch": 4.0}


def _parse(msg):
    return parse({"type": "websocket.receive", "text": json.dumps(msg)})


def test_a_valid_face_message_is_accepted_as_floats():
    assert _parse(FACE) == FACE
    assert _parse({**FACE, "t": 3, "smile": 1, "squint": 0, "jaw": 0}) == {**FACE, "t": 3.0, "smile": 1.0, "squint": 0.0, "jaw": 0.0}
    assert _parse({**FACE, "smile": 0, "squint": 0, "jaw": 0, "present": False})["present"] is False


def test_the_v2_features_are_accepted_and_the_old_row_still_is():
    assert _parse({**FACE, **V2}) == {**FACE, **V2}
    assert _parse({**FACE, "yaw": 90, "pitch": -90})["yaw"] == 90.0
    assert _parse({**FACE, "brow_down": 0.5})["brow_down"] == 0.5  # each is optional on its own


@pytest.mark.parametrize("bad", [
    {**FACE, "brow_down": 1.01}, {**FACE, "gaze_away": -0.1}, {**FACE, "yaw": 90.1}, {**FACE, "pitch": -91},
    {**FACE, "yaw": "5"}, {**FACE, "blink": True}, {**FACE, "yaw": math.nan}, {**FACE, "frame": "AAAA"},
    {**FACE, "smile": 0.0, "squint": 0.0, "jaw": 0.0, "present": False, "yaw": 5.0},
    {**FACE, "smile": 0.0, "squint": 0.0, "jaw": 0.0, "present": False, "blink": 0.1},
])
def test_a_bad_v2_face_message_is_refused(bad):
    with pytest.raises(ProtocolError):
        _parse(bad)


def test_a_v2_row_is_logged_valid_and_small(tmp_path):
    send, log = _handler(True, tmp_path)
    send({**FACE, **V2})
    (row,) = read_session(log.path)
    assert {k: row[k] for k in V2} == V2
    assert len(json.dumps({**FACE, **V2, "t": 1765200000.123456, "smile": 0.123456789012345})) < 400


def test_the_log_refuses_a_v2_row_out_of_range(tmp_path):
    log = SessionLog(tmp_path)
    for bad in ({"yaw": 91.0}, {"brow_down": 1.5}, {"pitch": "x"}):
        with pytest.raises(ValueError, match="face"):
            log.write("face", t=1.0, smile=0.5, squint=0.0, jaw=0.0, present=True, **{**V2, **bad})
    assert not log.path.exists()


@pytest.mark.parametrize("bad", [
    {**FACE, "frame": "data:image/jpeg;base64,AAAA"},  # an extra field, image-like
    {k: v for k, v in FACE.items() if k != "jaw"},
    {**FACE, "smile": "0.4"},
    {**FACE, "smile": "data:image/png;base64,AAAA"},
    {**FACE, "jaw": True},
    {**FACE, "present": 1},
    {**FACE, "squint": 1.01},
    {**FACE, "smile": -0.1},
    {**FACE, "t": -1},
    {**FACE, "smile": 0.0, "squint": 0.0, "jaw": 0.3, "present": False},
])
def test_a_bad_face_message_is_refused(bad):
    with pytest.raises(ProtocolError):
        _parse(bad)


@pytest.mark.parametrize("field", ["t", "smile", "squint", "jaw"])
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_a_non_finite_number_is_refused(field, value):
    with pytest.raises(ProtocolError):  # json.dumps writes NaN and Infinity, and json.loads reads them back
        _parse({**FACE, field: value})


def _handler(running, tmp_path):
    main = pytest.importorskip("fastapi") and importlib.import_module("app.main")
    live = types.SimpleNamespace(running=running, log=SessionLog(tmp_path), face_budget=FaceBudget())
    return (lambda msg: main._log_face(live, _parse(msg))), live.log


def test_a_face_message_is_logged_with_exactly_its_fields_while_a_show_runs(tmp_path):
    send, log = _handler(True, tmp_path)
    send(FACE)
    (row,) = read_session(log.path)
    assert row["event"] == "face" and row["schema"] == 2
    assert set(row) == {"schema", "session", "at", "event", *FIELDS}
    assert {k: row[k] for k in FIELDS} == {k: FACE[k] for k in FIELDS}


def test_a_face_message_outside_a_show_is_ignored(tmp_path):
    send, log = _handler(False, tmp_path)
    send(FACE)
    assert not log.path.exists()


def test_the_log_refuses_a_face_row_the_protocol_would_have_refused(tmp_path):
    log = SessionLog(tmp_path)
    with pytest.raises(ValueError, match="face"):
        log.write("face", t=1.0, smile=0.5, squint=0.0, jaw=0.0, present=False)
    with pytest.raises(ValueError, match="face"):
        log.write("face", t=1.0, smile=2.0, squint=0.0, jaw=0.0, present=True)
    assert not log.path.exists()


def test_replay_and_the_reports_ignore_face_rows(tmp_path, clock):
    rows = show(tmp_path, [("cynic", [3, 2, 3, 3, 1]), ("absurdist", [1, 2, 0, 3, 3])])
    face = [{"schema": 2, "session": rows[0]["session"], "at": 1.0 + i, "event": "face", "t": i / 10, "smile": 0.5,
             "squint": 0.1, "jaw": 0.0, "present": True} for i in range(30)]
    padded = rows[:1] + face[:15] + rows[1:4] + face[15:] + rows[4:]
    path = tmp_path / "padded.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in padded))
    assert read_session(path) == padded  # a v2 log with face rows reads
    assert same(load_director([rows]), load_director([padded]))
    assert finished_bits([rows]) == finished_bits([padded])
    assert acceptance.bit_levels(rows) == acceptance.bit_levels(padded)
    assert show_ledger.show_row("s", rows) == show_ledger.show_row("s", padded)
    plain = acceptance.show_report(rows[0]["session"], tmp_path)
    assert {**acceptance.show_report("padded", tmp_path), "session": plain["session"]} == plain


def test_a_schema_1_log_has_no_face_rows(tmp_path):
    row = {"schema": 1, "session": "s", "at": 1.0, "event": "face", "t": 1.0, "smile": 0.0, "squint": 0.0, "jaw": 0.0,
           "present": False}
    path = tmp_path / "v1.jsonl"
    path.write_text(json.dumps(row) + "\n")
    with pytest.raises(ValueError, match="face"):
        read_session(path)


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_the_budget_keeps_a_steady_10_hz_stream():
    clock = _Clock()
    budget = FaceBudget(clock=clock)
    kept = 0
    for _ in range(600):  # a minute at 10 Hz
        clock.now += 0.1
        kept += budget.take()
    assert kept == 600 and budget.dropped == 0


def test_the_budget_keeps_a_stall_backlog_but_drops_a_flood():
    clock = _Clock()
    budget = FaceBudget(clock=clock)
    clock.now += 3.0  # a 3 s stall: 30 queued rows arrive at once
    assert all(budget.take() for _ in range(30))
    flood = sum(budget.take() for _ in range(1000))  # then a runaway client, all in the same instant
    assert flood == 20 and budget.dropped == 980  # only what was left of the burst


def test_a_flood_is_cut_to_the_steady_rate(tmp_path):
    send, log = _handler(True, tmp_path)
    for _ in range(200):
        send(FACE)
    assert len(read_session(log.path)) <= 51


def test_a_millisecond_timestamp_is_refused_as_a_unit_bug():
    with pytest.raises(FaceError):  # Date.now() without the /1000
        _parse({**FACE, "t": 1765200000250})


def test_protocol_and_log_agree_on_the_time_bound(tmp_path):
    log = SessionLog(tmp_path)
    at_cap = {k: v for k, v in {**FACE, "t": FACE_T_MAX}.items() if k != "type"}
    assert _parse({**FACE, "t": FACE_T_MAX})["t"] == FACE_T_MAX
    log.write("face", **at_cap)  # accepted by one, accepted by the other
    with pytest.raises(FaceError):
        _parse({**FACE, "t": FACE_T_MAX * 1.01})
    with pytest.raises(ValueError):
        log.write("face", **{**at_cap, "t": FACE_T_MAX * 1.01})


def test_a_bad_face_row_is_a_face_error_so_the_socket_sends_no_reply():
    with pytest.raises(FaceError):
        _parse({**FACE, "smile": 2})


def test_the_first_live_show_with_cheek_rows_still_reads(tmp_path):
    rows = [{"schema": 2, "session": "s", "at": 2.0, "event": "face", "t": 1.0, "smile": 0.1, "cheek": 0.0, "jaw": 0.0,
             "present": True}]
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(r) + chr(10) for r in rows), encoding="utf-8")
    assert read_session(path)[0]["cheek"] == 0.0


@pytest.mark.parametrize("eyes", [{}, {"squint": 0.1, "cheek": 0.1}])
def test_a_face_row_needs_exactly_one_eye_field(tmp_path, eyes):
    with pytest.raises(ValueError):
        SessionLog(tmp_path).write("face", t=1.0, smile=0.1, jaw=0.0, present=True, **eyes)


def test_the_browser_may_not_send_the_old_cheek_field():
    with pytest.raises(FaceError):
        _parse({**{k: v for k, v in FACE.items() if k != "squint"}, "cheek": 0.2})


GEO = {"geo_width": 0.42, "geo_lift": 0.03, "geo_open": 0.05}


def test_the_geometric_smile_fields_are_accepted_and_each_is_optional():
    assert _parse({**FACE, **GEO}) == {**FACE, **GEO}
    assert _parse({**FACE, "geo_lift": -0.5})["geo_lift"] == -0.5
    assert _parse({**FACE, "geo_open": 1, "geo_width": 2})["geo_width"] == 2.0
    assert _parse(FACE) == FACE  # a row from before D-147 still validates


@pytest.mark.parametrize("bad", [
    {**FACE, "geo_width": 2.01}, {**FACE, "geo_width": -0.1}, {**FACE, "geo_lift": 0.51}, {**FACE, "geo_lift": -0.51},
    {**FACE, "geo_open": 1.01}, {**FACE, "geo_open": -0.01}, {**FACE, "geo_lift": "0.1"}, {**FACE, "geo_open": True},
    {**FACE, "geo_lift": math.nan}, {**FACE, "geo_width": math.inf},
])
def test_a_bad_geometric_smile_message_is_refused(bad):
    with pytest.raises(ProtocolError):
        _parse(bad)


def test_an_absent_face_must_send_exact_zeros_for_the_geometric_smile():
    absent = {**FACE, "smile": 0.0, "squint": 0.0, "jaw": 0.0, "present": False}
    assert _parse({**absent, "geo_width": 0, "geo_lift": 0, "geo_open": 0})["geo_lift"] == 0.0
    for bad in ({"geo_width": 0.4}, {"geo_lift": -0.01}, {"geo_open": 0.1}):
        with pytest.raises(ProtocolError):
            _parse({**absent, **bad})
        with pytest.raises(ValueError, match="face"):
            validate({"schema": 2, "session": "s", "at": 1.0, "event": "face", "t": 1.0, "smile": 0.0, "squint": 0.0,
                      "jaw": 0.0, "present": False, **bad})


def test_a_geometric_smile_row_is_logged_valid_and_small(tmp_path):
    send, log = _handler(True, tmp_path)
    send({**FACE, **V2, **GEO})
    (row,) = read_session(log.path)
    assert {k: row[k] for k in GEO} == GEO
    full = {**FACE, **V2, **GEO, "t": 1765200000.123456, "smile": 0.123456789012345, "geo_lift": -0.0123456789012345}
    assert len(json.dumps(full)) < 500  # well under the 2 MB face-check body over 6000 rows


def test_the_log_refuses_a_geometric_smile_out_of_range(tmp_path):
    log = SessionLog(tmp_path)
    for bad in ({"geo_width": 2.5}, {"geo_lift": 0.6}, {"geo_open": -0.1}, {"geo_lift": "x"}):
        with pytest.raises(ValueError, match="face"):
            log.write("face", t=1.0, smile=0.5, squint=0.0, jaw=0.0, present=True, **{**GEO, **bad})
    assert not log.path.exists()
