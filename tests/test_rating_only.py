"""D-145: a show that asks only for the whole-bit rating, and the face setup it logs."""
import asyncio
import dataclasses
import json
import pathlib
import sys
import types

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from app.director import bit_reward, load_director  # noqa: E402
from app.log import SessionLog, read_session  # noqa: E402
from app.pauses import Pauses  # noqa: E402
from app.predict import predict_mode  # noqa: E402
from app.protocol import ProtocolError, parse  # noqa: E402
from app.rooms import REACTION, RealClock, SimRoom  # noqa: E402
from app.show import UniformSelector, run_show  # noqa: E402
from sim.env import Context  # noqa: E402
from sim.policies import LinUCB, prior_means  # noqa: E402
from test_bit_label import ENV, Rater, fresh, go  # noqa: E402
from test_headless_show import CTX  # noqa: E402
from test_predict_next import SpyGen, SpyLog, Filter, FakePlayer, FakeVoice, FAST, CTX as GEN_CTX  # noqa: E402


class NoLineWindow(Rater):
    async def reaction(self, bit, joke, timeout):
        raise AssertionError("a rating-only show opened a line window")

    async def hold(self, bit, joke, seconds, clock):
        raise AssertionError("a rating-only show held for a line press")


def start_msg(**extra):
    return parse({"text": json.dumps({"type": "start", "context": CTX, "room": "live", "operator": "me", **extra})})


def test_no_line_window_no_reaction_rows_and_a_fixed_gap_after_every_line(tmp_path):
    rows = go(tmp_path, NoLineWindow([3], [2]), rate_lines=False)
    assert "reaction" not in {r["event"] for r in rows}
    gaps = [r for r in rows if r["event"] == "gap"]
    assert len(gaps) == 10 and {r["planned_hold_s"] for r in gaps} == {REACTION.line_gap_s}
    assert all(r["actual_gap_s"] == pytest.approx(REACTION.line_gap_s) for r in gaps)
    assert [r["rate_lines"] for r in rows if r["event"] == "show_start"] == [False]


def test_a_rated_show_is_unchanged_and_logs_rate_lines_true(tmp_path):
    rows = go(tmp_path, Rater([2], [2]))
    assert {r["planned_hold_s"] for r in rows if r["event"] == "gap"} == {REACTION.holds[2]}
    assert rows[0]["rate_lines"] is True and "face" not in rows[0]


def test_the_bit_rating_is_still_asked_after_the_last_line_and_is_the_reward(tmp_path):
    src = NoLineWindow([3], [3, 1])
    rows = go(tmp_path, src, rate_lines=False)
    assert src.asked == [(0, REACTION.bit_label_timeout_s), (1, REACTION.bit_label_timeout_s)]
    ends = [r for r in rows if r["event"] == "bit_end"]
    assert [r["reward"] for r in ends] == [1.0, pytest.approx(1 / 3)]
    assert {r["reward_from"] for r in ends} == {"bit_label"} and ends[0]["n_labels"] == 0
    assert [bit_reward(rows, r["bit"]) for r in ends] == [1.0, pytest.approx(1 / 3)]
    load_director([rows], seed=1)  # replay reads a log with no line levels


def test_a_rating_timeout_is_still_no_update_without_line_levels(tmp_path):
    rows = go(tmp_path, NoLineWindow([3], [None]), rate_lines=False)
    assert [r["reward"] for r in rows if r["event"] == "bit_end"] == [None, None]


def test_the_next_mode_guess_without_line_levels_is_the_untaught_guess():
    obs = {"t": 0, "n_bits": 8, "context": Context(**CTX), "last_mode": None}
    inner = LinUCB(prior_means(ENV, "uniform"))
    assert predict_mode(inner, obs, 0, [None] * 5, n_bits=8) == predict_mode(inner, obs, 0, [], n_bits=8, learn=False)


def test_a_guessing_show_runs_through_with_no_line_levels(tmp_path):
    voice, events = FakeVoice(), []
    log = SpyLog(tmp_path, events)
    config = dataclasses.replace(FAST, line_gap_s=0.01)
    asyncio.run(run_show(fresh(3), "sim", GEN_CTX, generator=SpyGen(events), safety=Filter(), selector=UniformSelector(0),
                         tts=voice, player=FakePlayer(voice, seconds=0.02), source=SimRoom(GEN_CTX, 0),
                         clock=RealClock(), log=log, n_bits=3, config=config, predict=True, explore_seed=1,
                         rate_lines=False))
    rows = read_session(log.path)
    assert "reaction" not in {r["event"] for r in rows}
    assert len([r for r in rows if r["event"] == "bit_end"]) == 3
    assert rows[-1]["status"] == "finished"


def test_a_pause_in_the_gap_freezes_it():
    async def run():
        clock, pauses = RealClock(), Pauses()
        began = clock.now()
        done = asyncio.ensure_future(pauses.sleep(0.2, clock))
        await asyncio.sleep(0.05)
        pauses.pause(clock.now())
        await asyncio.sleep(0.3)
        assert not done.done()
        pauses.resume(clock.now())
        await asyncio.wait_for(done, 1)
        assert clock.now() - began >= 0.5 - 0.02  # 0.05 before the pause, 0.3 paused, 0.15 left
    asyncio.run(run())


def test_start_defaults_keep_todays_behaviour_and_the_new_fields_are_checked():
    m = start_msg()
    assert m["rate_lines"] is True and m["face"] == {"requested": False, "delegate": None}
    m = start_msg(rate_lines=False, face=True, face_delegate="GPU")
    assert m["rate_lines"] is False and m["face"] == {"requested": True, "delegate": "GPU"}
    for bad in ({"rate_lines": "no"}, {"rate_lines": 0}, {"face": 1}, {"face_delegate": "TPU"}):
        with pytest.raises(ProtocolError):
            start_msg(**bad)


def test_face_status_is_a_short_string_and_nothing_else():
    ok = parse({"text": json.dumps({"type": "face_status", "state": "failed", "reason": "x" * 500})})
    assert ok == {"type": "face_status", "state": "failed", "reason": "x" * 200}
    assert parse({"text": json.dumps({"type": "face_status", "state": "stopped"})})["reason"] is None
    with pytest.raises(ProtocolError):
        parse({"text": json.dumps({"type": "face_status", "state": "ok", "reason": None})})


def test_show_start_logs_the_face_setup_and_an_old_log_without_it_still_loads(tmp_path):
    face = {"requested": True, "delegate": "CPU", "failed": "no camera"}
    rows = go(tmp_path / "a", NoLineWindow([3], [3]), n_bits=1, rate_lines=False, face=face)
    assert rows[0]["face"] == face
    log = SessionLog(tmp_path / "c")
    legacy = {k: v for k, v in rows[0].items() if k not in ("face", "rate_lines", "schema", "session", "at", "event")}
    log.write("show_start", **legacy)
    assert "rate_lines" not in read_session(log.path)[0]
    with pytest.raises(ValueError):
        log.write("show_start", **legacy, rate_lines="yes")
    with pytest.raises(ValueError):
        log.write("show_start", **legacy, face={"requested": "yes", "delegate": "CPU"})


def _live(running, tmp_path):
    import importlib
    main = pytest.importorskip("fastapi") and importlib.import_module("app.main")
    live = types.SimpleNamespace(running=running, log=SessionLog(tmp_path), face_early=None, view_early=None)

    def send(state, reason=None):
        main._log_face_status(live, parse({"text": json.dumps({"type": "face_status", "state": state, "reason": reason})}))
    return main, live, send


def test_a_face_failure_during_a_show_is_a_row(tmp_path):
    _, live, send = _live(True, tmp_path)
    send("stopped", "GPU lost")
    (row,) = read_session(live.log.path)
    assert (row["event"], row["state"], row["reason"]) == ("face_status", "stopped", "GPU lost")


def test_a_failure_before_the_log_exists_goes_into_show_start_once(tmp_path):
    main, live, send = _live(False, tmp_path)
    send("failed", "Permission denied")
    assert not live.log.path.exists()
    face = main._face_setup(live, {"requested": True, "delegate": "GPU"})
    assert face == {"requested": True, "delegate": "GPU", "failed": "Permission denied"}
    assert main._face_setup(live, {"requested": True, "delegate": "GPU"}) == {"requested": True, "delegate": "GPU"}


def test_smile_readout_is_a_bool_off_by_default_and_logged_in_show_start(tmp_path):
    assert start_msg()["smile_readout"] is False
    assert start_msg(face=True, smile_readout=True)["smile_readout"] is True
    for bad in ("yes", 1, None):
        with pytest.raises(ProtocolError):
            start_msg(smile_readout=bad)
    assert go(tmp_path / "a", NoLineWindow([3], [3]), n_bits=1, rate_lines=False)[0]["smile_readout"] is False
    rows = go(tmp_path / "b", NoLineWindow([3], [3]), n_bits=1, rate_lines=False, smile_readout=True)
    assert rows[0]["smile_readout"] is True
    legacy = {k: v for k, v in rows[0].items() if k not in ("smile_readout", "schema", "session", "at", "event")}
    log = SessionLog(tmp_path / "c")
    log.write("show_start", **legacy)  # a log written before the field existed
    assert "smile_readout" not in read_session(log.path)[0]
    with pytest.raises(ValueError):
        log.write("show_start", **legacy, smile_readout="yes")


def test_show_learnt_is_a_bool_off_by_default():
    assert start_msg()["show_learnt"] is False
    assert start_msg(show_learnt=True)["show_learnt"] is True
    for bad in ("yes", 1, None):
        with pytest.raises(ProtocolError):
            start_msg(show_learnt=bad)


def test_view_is_a_bool_and_nothing_else():
    assert parse({"text": json.dumps({"type": "view", "lines": True})}) == {"type": "view", "lines": True}
    for bad in ({"lines": "yes"}, {"lines": 1}, {}, {"lines": True, "extra": 1}):
        with pytest.raises(ProtocolError):
            parse({"text": json.dumps({"type": "view", **bad})})


def test_a_view_flip_is_a_row_during_a_show_and_ignored_outside(tmp_path):
    main, live, _ = _live(True, tmp_path)
    main._log_view(live, {"type": "view", "lines": True})
    (row,) = read_session(live.log.path)
    assert (row["event"], row["lines"]) == ("view", True) and isinstance(row["at"], float)
    main, idle, _ = _live(False, tmp_path / "idle")
    main._log_view(idle, {"type": "view", "lines": True})
    assert not idle.log.path.exists()
    with pytest.raises(ValueError):
        live.log.write("view", lines="yes")


def test_a_view_flip_before_the_log_exists_goes_into_show_start(tmp_path):
    main, idle, _ = _live(False, tmp_path)
    face_on = {"smile_readout": False, "face": {"requested": True, "delegate": "CPU"}}
    assert main._view_setup(idle, face_on) is False  # no flip: the state sent with start
    main._log_view(idle, {"type": "view", "lines": True})  # flipped while the show sets up
    assert not idle.log.path.exists()
    assert main._view_setup(idle, face_on) is True
    assert main._view_setup(idle, face_on) is False  # used once
    main._log_view(idle, {"type": "view", "lines": True})
    assert main._view_setup(idle, {**face_on, "face": {"requested": False, "delegate": None}}) is False  # no face, no score
