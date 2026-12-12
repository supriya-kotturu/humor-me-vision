"""How much a thread repeats what the show already played (D-129): the tie-break of the distinct pick, and the opener
rule Exp 43 counts with. Pure and deterministic, so the logged pick probability stays exact (invariant 6)."""
import os
import re

UNIFORM = "uniform"
DISTINCT = "distinct-v1"
OPENER_GUARD = "repeat-opener-v1"  # logged in show_start: the duplicate guard ran (absent in a log written before it)
OPENER_WORDS = 3
OPENER_PENALTY = 2.0  # above any Jaccard (max 1): a repeated opener outweighs any amount of shared content

# Judgment call, not measured: a short list of words that carry no subject; the score only has to rank threads.
STOP = frozenset("""a an the and or but if so of to in on at by for with from as is are was were be been am i i'm i've
i'd i'll it it's its my me we our you your they them this that these those there here not no do does did just got get
have has had will would can could than then too very up out about into over what when who how all any some more""".split())


def pick_rule(environ=None) -> str:
    """The PICK setting: uniform unless DISTINCT_PICK is 1, true, yes or on."""
    value = (os.environ if environ is None else environ).get("DISTINCT_PICK", "0").strip().lower()
    return DISTINCT if value in ("1", "true", "yes", "on") else UNIFORM


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def opener_key(line: str) -> tuple[str, ...]:
    """The first three lowercase words of a line: two bits that share it open the same way."""
    return tuple(_words(line)[:OPENER_WORDS])


def line_key(line: str) -> tuple[str, ...]:
    """A whole line as lowercase words, curly apostrophes straightened: two lines with the same key say the same thing."""
    return tuple(_words(line.replace("\u2019", "'").replace("\u2018", "'")))


def heard_openers(played: list[list[str]]) -> frozenset[tuple[str, ...]]:
    """The opening lines of these bits as `line_key`s. A line with no words has an empty key and is left out: two such
    lines (an empty or symbols-only reply) are not the same line."""
    return frozenset(k for lines in played if lines and (k := line_key(lines[0])))


def content_words(lines: list[str]) -> frozenset[str]:
    return frozenset(w for line in lines for w in _words(line) if w not in STOP)


def overlap(lines: list[str], played: list[list[str]]) -> float:
    """0 when nothing was played. Else OPENER_PENALTY if the opener repeats an earlier played opener, plus the largest
    content-word Jaccard against any one earlier played bit."""
    if not played or not lines:
        return 0.0
    key, words = opener_key(lines[0]), content_words(lines)
    score = OPENER_PENALTY if key and any(p and opener_key(p[0]) == key for p in played) else 0.0
    best = 0.0
    for p in played:
        other = content_words(p)
        if words | other:
            best = max(best, len(words & other) / len(words | other))
    return round(score + best, 6)


def opener_repeats(openers: list[str]) -> int:
    """Bits after the first whose opener shares its first three words with an earlier bit's opener (Exp 43's number)."""
    seen: set[tuple[str, ...]] = set()
    n = 0
    for line in openers:
        key = opener_key(line)
        n += bool(key) and key in seen
        seen.add(key)
    return n
