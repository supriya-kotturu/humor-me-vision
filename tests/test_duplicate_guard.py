"""The duplicate-opener guard: a thread whose opening line repeats one the room already heard this show is set aside
(live show 4fdaa9aab355: the writer copied bit 1's opener from premises_already_told into bits 3, 4 and 7)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))

from app import distinct, generate  # noqa: E402
from app.show import UniformSelector, _pick_thread  # noqa: E402

GYM = "I’m a robot, so I don’t understand why humans keep asking me to explain gym memberships."
GYM_STRAIGHT = "I'm a robot, so I don't understand why humans keep asking me to explain gym memberships."
NEW = "I tried to learn what 'per diem' means and now I bill my charger by the hour."


def five(opener):
    return [opener] + [f"and then tag {i}" for i in range(4)]


def batches_of(openers):
    threads = [five(o) for o in openers]
    return [generate.Batch("p", "x", [t[j] for t in threads]) for j in range(5)]


HEARD = distinct.heard_openers([five(GYM)])
ALL = [[0, 1, 2]] * 5


def test_a_repeated_opener_is_set_aside_even_with_straight_quotes():
    batches = batches_of([GYM_STRAIGHT, NEW, GYM_STRAIGHT])
    for seed in range(30):
        assert _pick_thread(batches, ALL, UniformSelector(seed), heard=HEARD) == (1, [1])


def test_a_fresh_thread_with_one_rejected_line_beats_a_full_repeat():
    batches = batches_of([GYM, NEW, GYM])
    partial = [[0, 1, 2]] * 4 + [[0, 2]]  # thread 1 lost its closer to the safety check; a line is borrowed for it
    assert _pick_thread(batches, partial, UniformSelector(0), heard=HEARD) == (1, [1])


def test_when_every_thread_repeats_the_pick_is_unchanged():
    batches = batches_of([GYM, GYM_STRAIGHT, GYM])
    picks = {_pick_thread(batches, ALL, UniformSelector(s), heard=HEARD)[0] for s in range(60)}
    assert picks == {0, 1, 2}


def test_with_nothing_heard_the_pick_stream_is_exactly_as_before():
    batches = batches_of([GYM, NEW, GYM])
    for seed in range(50):
        assert _pick_thread(batches, ALL, UniformSelector(seed)) == _pick_thread(batches, ALL, UniformSelector(seed), heard=frozenset())


def test_only_a_word_for_word_repeat_counts():
    assert distinct.line_key(GYM) == distinct.line_key(GYM_STRAIGHT) == distinct.line_key("  i'm A ROBOT so I don't understand why humans keep asking me to explain gym memberships ")
    assert distinct.line_key(GYM) != distinct.line_key("I'm a robot, so I don't understand why humans wear holiday sweaters.")
    assert distinct.heard_openers([]) == frozenset() and distinct.heard_openers([[]]) == frozenset()
