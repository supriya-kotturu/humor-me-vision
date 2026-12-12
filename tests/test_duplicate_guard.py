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



class RepeatGen:
    """Bit 0: three fresh threads. Bit 1: thread 0 copies the opener the room heard, thread 1's opener fails the safety
    check (it says 'bad'), thread 2 is fresh but loses two tags. Thread 1 (4 passing) is picked and borrows an opener."""
    generator_id = "gen-repeat"

    def __init__(self):
        self.played: list[list[str]] = []
        self.got: dict[int, list[list[str]]] = {}

    def lines(self, bit):
        if bit == 0:
            return [[f"Fresh opener {t} of bit zero."] + [f"tag {t}.{j}" for j in range(1, 5)] for t in range(3)]
        heard = self.played[0][0]
        return [[heard] + [f"copy tag {j}" for j in range(1, 5)],
                ["This bad opener is rejected."] + [f"new tag {j}" for j in range(1, 5)],
                ["A different opener about bandwidth.", "tag one", "bad tag", "bad tag again", "tag four"]]

    def generate(self, mode, bit, joke, context):
        threads = self.got.setdefault(bit, self.lines(bit))
        return generate.Batch("p", f"prompt {bit}", [t[joke] for t in threads])

    def played_thread(self, bit, thread):
        self.played.append(list(self.got[bit][thread]))

    def played_lines(self):
        return list(self.played)


def test_in_a_show_a_borrowed_opener_is_never_the_repeat_while_a_fresh_one_passed(tmp_path):
    from tests.test_generate import Filter, show
    for seed in range(6):
        gen = RepeatGen()
        rows, _ = show(tmp_path / str(seed), gen, Filter(rule=lambda t: "bad" not in t), n_bits=2, seed=seed)
        heard = gen.played[0][0]
        bit1 = [r["text"] for r in rows if r["event"] == "joke_played" and r["bit"] == 1]
        assert bit1[0] == "A different opener about bandwidth." and heard not in bit1
        assert bit1[1:] == ["new tag 1", "new tag 2", "new tag 3", "new tag 4"]  # the rest is thread 1, as picked


def test_without_a_fresh_passing_opener_the_whole_repeat_thread_is_kept():
    # Review finding 1: thread 1 is fresh but its opener and three tags were rejected, so the only passing opener is
    # the repeat. Setting thread 0 aside would play thread 1 with the same repeated opener borrowed: a patchwork.
    batches = batches_of([GYM, NEW])
    passing = [[0], [0, 1], [0], [0], [0]]
    for seed in range(20):
        assert _pick_thread(batches, passing, UniformSelector(seed), heard=HEARD) == (0, [0])


def test_two_openers_without_words_are_not_a_repeat_of_each_other():
    heard = distinct.heard_openers([five("…")])
    assert heard == frozenset()
    batches = batches_of(["", NEW])
    picks = {_pick_thread(batches, ALL[:5], UniformSelector(s), heard=frozenset({()}))[0] for s in range(40)}
    assert picks == {0, 1}  # an empty key is never treated as heard


class BorrowGen:
    """No `played_lines` (like the Gemini writer): the guard must still work, from what the show played.
    Bit 0: thread 0's opener is rejected, so it borrows thread 1's opener X. Bit 1: thread 0 copies X, thread 1 is fresh."""
    generator_id = "gen-borrow"
    X = "My toaster filed a complaint about my small talk."

    def __init__(self):
        self.got: dict[int, list[list[str]]] = {}

    def lines(self, bit):
        if bit == 0:
            return [["This bad opener is rejected."] + [f"a{j}" for j in range(1, 5)],
                    [self.X, "bad b1", "bad b2", "bad b3", "bad b4"]]
        return [[self.X] + [f"copy {j}" for j in range(1, 5)],
                ["A fresh opener about elevator music."] + [f"fresh {j}" for j in range(1, 5)]]

    def generate(self, mode, bit, joke, context):
        threads = self.got.setdefault(bit, self.lines(bit))
        return generate.Batch("p", f"prompt {bit}", [t[joke] for t in threads])


def test_a_borrowed_opener_counts_as_heard_even_for_a_writer_without_played_lines(tmp_path):
    from tests.test_generate import Filter, show
    for seed in range(4):
        rows, _ = show(tmp_path / str(seed), BorrowGen(), Filter(rule=lambda t: "bad" not in t), n_bits=2, seed=seed)
        b0 = [r["text"] for r in rows if r["event"] == "joke_played" and r["bit"] == 0]
        b1 = [r["text"] for r in rows if r["event"] == "joke_played" and r["bit"] == 1]
        assert b0[0] == BorrowGen.X  # bit 0 played thread 0 with thread 1's opener borrowed
        assert BorrowGen.X not in b1 and b1[0] == "A fresh opener about elevator music."


def test_the_log_marks_what_the_guard_set_aside_and_that_it_ran(tmp_path):
    from tests.test_generate import Filter, show
    rows, _ = show(tmp_path, BorrowGen(), Filter(rule=lambda t: "bad" not in t), n_bits=2, seed=0)
    start = next(r for r in rows if r["event"] == "show_start")
    assert start["opener_guard"] == distinct.OPENER_GUARD
    opener_row = next(r for r in rows if r["event"] == "candidates" and r["bit"] == 1 and r["joke"] == 0)
    first = opener_row["items"][0]
    assert first["verdict"] == "pass" and first["set_aside"].startswith("repeat opener")
    assert "set_aside" not in opener_row["items"][1]
    played = next(r for r in rows if r["event"] == "joke_played" and r["bit"] == 1 and r["joke"] == 0)
    # a replay that drops set-aside items sees one passing opener, so the played line had probability 1
    assert played["chosen"] == 1 and played["pick_prob"] == 1.0
