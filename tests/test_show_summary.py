"""D-145 addendum: show_end.learnt (what the director learnt tonight) and the end message built from the log."""
import asyncio
import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from app.log import SessionLog, read_session  # noqa: E402
from app.show import UniformSelector, run_show  # noqa: E402
from app.summary import end_summary  # noqa: E402
from sim.env import Context  # noqa: E402
from test_bit_label import Rater, fresh, go  # noqa: E402
from test_headless_show import CTX, FakeClock, FakeGenerator, FakePlayer, FakeTTS, PassAll  # noqa: E402
from test_session_log import VALID  # noqa: E402

MODES = fresh().inner.A.shape[0]


def end_row(rows):
    return next(r for r in rows if r["event"] == "show_end")


def test_learnt_has_every_mode_a_before_and_an_after_and_the_reference_room(tmp_path):
    rows = go(tmp_path, Rater([0, 0, 0, 0, 3], [3]))
    learnt = end_row(rows)["learnt"]
    assert len(learnt["modes"]) == MODES == 6
    assert learnt["ref"] == {"t": 0, "n_bits": 2, "context": CTX, "last_mode": None, "last_reward": None}
    assert all(set(m) == {"mode", "before", "after", "bits", "learned"} for m in learnt["modes"])
    assert sum(m["bits"] for m in learnt["modes"]) == 2
    json.dumps(learnt)


@pytest.mark.parametrize("level, direction", [(3, 1), (0, -1)])
def test_a_rated_bit_moves_only_its_own_mode_toward_the_rating(tmp_path, level, direction):
    rows = go(tmp_path, Rater([0, 0, 0, 0, 0], [level]), n_bits=1)
    played = next(r["action"] for r in rows if r["event"] == "bit_decision")
    for m in end_row(rows)["learnt"]["modes"]:
        if m["mode"] == played:
            assert (m["after"] - m["before"]) * direction > 0
            assert (m["bits"], m["learned"]) == (1, 1)
        else:
            assert m["after"] == m["before"] and (m["bits"], m["learned"]) == (0, 0)


def test_before_is_the_director_as_loaded_and_excludes_the_exploration_bonus(tmp_path):
    d = fresh()
    obs = {"t": 0, "n_bits": 1, "context": Context(**CTX),
           "last_mode": None, "last_reward": None}
    mean = d.inner.scores(obs)[:, 0]
    rows = go(tmp_path, Rater([0] * 5, [None]), d, n_bits=1)
    got = [m["before"] for m in end_row(rows)["learnt"]["modes"]]
    assert got == pytest.approx(list(mean))
    assert d.inner.scores(obs)[0, 1] > 0  # a bonus exists, and is not in the number


def test_an_unrated_bit_counts_as_tried_but_not_learned_and_moves_nothing(tmp_path):
    rows = go(tmp_path, Rater([0] * 5, [None]), n_bits=1)
    modes = end_row(rows)["learnt"]["modes"]
    assert sum(m["bits"] for m in modes) == 1 and sum(m["learned"] for m in modes) == 0
    assert all(m["before"] == m["after"] for m in modes)


def test_an_aborted_show_logs_what_it_learnt_so_far(tmp_path):
    class Crashes(FakePlayer):
        n = 0

        async def play(self, wav, text, **meta):
            Crashes.n += 1
            if Crashes.n == 12:
                raise RuntimeError("player died")
            await super().play(wav, text)
    clock, log = FakeClock(), SessionLog(tmp_path)
    with pytest.raises(RuntimeError):
        asyncio.run(run_show(fresh(), "live", CTX, generator=FakeGenerator(), safety=PassAll(), selector=UniformSelector(0),
                             tts=FakeTTS(), player=Crashes(clock), source=Rater([0] * 5, [3]), clock=clock, log=log))
    end = end_row(read_session(log.path))
    assert end["status"] == "aborted" and sum(m["learned"] for m in end["learnt"]["modes"]) == 2


def test_show_end_validates_with_and_without_learnt(tmp_path):
    log = SessionLog(tmp_path)
    log.write("show_end", **VALID["show_end"])
    log.write("show_end", **VALID["show_end"], learnt={"ref": {}, "modes": [
        {"mode": "cynic", "before": 0.5, "after": 0.6, "bits": 1, "learned": 1}]})
    assert len(read_session(log.path)) == 2


@pytest.mark.parametrize("bad", [{"ref": {}}, {"ref": {}, "modes": []},
                                 {"ref": {}, "modes": [{"mode": "cynic", "before": 0.5, "after": 0.6, "bits": 1}]},
                                 {"ref": {}, "modes": [{"mode": "cynic", "before": "x", "after": 0.6, "bits": 1, "learned": 1}]}])
def test_a_malformed_learnt_is_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        SessionLog(tmp_path).write("show_end", status="finished", learnt=bad)


def test_the_end_message_carries_learnt_and_each_bits_mode_and_rating(tmp_path):
    rows = go(tmp_path, Rater([0] * 5, [3, None]))
    msg = end_summary(rows)
    assert msg["learnt"] == end_row(rows)["learnt"]
    modes = [r["action"] for r in rows if r["event"] == "bit_decision"]
    assert msg["bits"] == [{"bit": 0, "mode": modes[0], "level": 3, "key": "W"},
                           {"bit": 1, "mode": modes[1], "level": None, "key": None}]
    json.dumps(msg)


def test_an_old_log_has_bits_but_no_learnt():
    rows = [{"event": "bit_decision", "bit": 0, "action": "cynic"}, {"event": "bit_end", "bit": 0},
            {"event": "bit_label", "bit": 0, "source": "button", "level": 2, "key": "K"},
            {"event": "show_end", "status": "finished"}]
    assert end_summary(rows) == {"bits": [{"bit": 0, "mode": "cynic", "level": 2, "key": "K"}]}
    assert end_summary([]) == {}


def test_show_start_validates_show_learnt_only_as_a_bool(tmp_path):
    log = SessionLog(tmp_path)
    log.write("show_start", **{**VALID["show_start"], "show_learnt": True})
    log.write("show_start", **VALID["show_start"])
    with pytest.raises(ValueError):
        log.write("show_start", **{**VALID["show_start"], "show_learnt": "yes"})
