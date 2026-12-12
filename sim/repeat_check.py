"""Exp 43 (D-129): does telling the writer what the show already used (gen-v6) plus picking the most different thread
(distinct pick) stop a show repeating its openers and themes?

Usage (Ollama up as for Exp 27, `ANTHROPIC_API_KEY` set for the safety check and the theme judge; the user runs it):
    python -m sim.repeat_check run [--env-file backend/.env]   # write 10 shows x 8 bits per arm -> reports/metrics/repeat_check.json
    python -m sim.repeat_check review    # you check 10 of the judge's theme labels (y/n), arm hidden
    python -m sim.repeat_check vote      # you pick the funnier of 10 blind A/B bits (same show, same bit), or tie
    python -m sim.repeat_check score     # recompute the numbers with your answers in (the judge's answers are cached)

Offline, no audience: each show is 8 bits through the real `ThreadGenerator` and the show's own `_pick_thread`, on the
live writer (`generate.writer_client()`) with the live safety check. The same seeded modes, venue, energy and age per show
index in both arms (paired). Arm A is today (gen-v5, uniform pick); arm B is D-129 (gen-v6, distinct pick). Nothing from
audience.yaml is used: the room's laughs are not in play, only what the writer writes.

Primary number: opener repeats per show, bits 2..8 whose first three words match an earlier bit's, as a share of 7.
Secondary, no bar: theme repeats (Claude Haiku, per pair of bits, cached; you spot-check 10 labels). Generated text lives
only under `data/repeat_check/` (gitignored); the record holds counts and rates, no joke text.

Bars, proposed before any data (the user confirms them in the PR): see BARS and `verdict`.
"""
import argparse
import hashlib
import json
import os
import pathlib
import random
import sys
import time

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import distinct, generate, llm  # noqa: E402
from app.show import UniformSelector, _pick_thread  # noqa: E402
from sim import cache  # noqa: E402
from sim import compare_generators as cg  # noqa: E402
from sim.blind import plain  # noqa: E402
from sim.env import AGES, ENERGIES, VENUES  # noqa: E402

NAME = "repeat_check"
SEED = "exp43"
N_SHOWS = 10
N_BITS = 8
ARMS = {"A": {"prompt": "gen-v5", "pick": distinct.UNIFORM}, "B": {"prompt": "gen-v6", "pick": distinct.DISTINCT}}
N_BOOT = 10_000
BOOT_SEED = 43
REVIEW_N = 10
VOTE_N = 10
DATA = ROOT / "data" / "repeat_check"
# Judgment calls, not measured: 2/8 is about a third of what the live and sim shows showed (7 of 8 and 6 of 8 opened alike).
BARS = {"opener_share_max": 2 / 8, "bit_budget_s": generate.GENERATOR_TIMING[1], "lost_to_time_max": 0.05, "vote_min": 5}
TIME_LOSS = ("outlived", "no time", "Timeout", "timed out", "deadline")  # reason markers of a thread lost to time, not shape

JUDGE_SYSTEM = """You compare two stand-up bits from one show. Decide whether the second bit's main subject repeats the first bit's: the same thing is what each is mostly about, even if the wording and jokes differ.

Reply with JSON only: {"repeat": true} or {"repeat": false}."""
JUDGE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["repeat"],
                "properties": {"repeat": {"type": "boolean"}}}


# --- the shows ---------------------------------------------------------------------------------------------------

def plans(n_shows: int = N_SHOWS, n_bits: int = N_BITS, seed: str = SEED) -> list[dict]:
    """Seeded per show index, not per arm: both arms get the same modes and context, bit for bit."""
    modes = tuple(generate.MODES)
    out = []
    for i in range(n_shows):
        r = random.Random(f"{seed}:{i}")
        out.append({"show": i, "context": {"venue": r.choice(VENUES), "energy": r.choice(ENERGIES), "age": r.choice(AGES)},
                    "modes": [r.choice(modes) for _ in range(n_bits)]})
    return out


def pick_seed(show: int, bit: int) -> int:
    return int(hashlib.sha256(f"{SEED}:pick:{show}:{bit}".encode()).hexdigest()[:8], 16)


def digest(n_shows: int = N_SHOWS, n_bits: int = N_BITS, seed: str = SEED) -> str:
    """What the written bits are made of; a change starts a new run folder."""
    parts = [json.dumps({a: [v["prompt"], generate.PROMPTS[v["prompt"]], v["pick"]] for a, v in ARMS.items()}, sort_keys=True),
             json.dumps(plans(n_shows, n_bits, seed), sort_keys=True), generate.TEENS_RULE,
             json.dumps(generate.MODES, sort_keys=True), json.dumps(generate.COUNTED_REPLY_SCHEMA, sort_keys=True),
             str((generate.K, generate.JOKES, generate.TEMPERATURE)),
             llm.setting("JOKE_WRITER_MODEL") or llm.OLLAMA_MODEL, str(distinct.OPENER_PENALTY), seed]
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()[:8]


def run_dir(n_shows: int = N_SHOWS, n_bits: int = N_BITS, root: pathlib.Path | None = None) -> pathlib.Path:
    return (root or DATA) / f"run-{digest(n_shows, n_bits)}"


def _write(path: pathlib.Path, rec) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec), encoding="utf-8")
    tmp.replace(path)


def _read(path: pathlib.Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def bit_path(directory: pathlib.Path, show: int, arm: str, bit: int) -> pathlib.Path:
    return directory / "bits" / f"s{show:02d}-{arm}-b{bit}.json"


def write_bit(gen, check, plan: dict, arm: str, bit: int) -> dict:
    """One bit through the show's path: the writer's calls, the safety check on every line, then `_pick_thread` with
    the show's own played lines when the arm uses the distinct pick. The thread played is told to the generator.
    Simplification: the thread's own lines are what counts as played, even where a rejected line would be borrowed.
    It models Exp 43's arms, which predate the duplicate guard (D-129 addendum): no `heard` is passed, so these picks
    are the pre-guard rule. A replay of a live show logged with `opener_guard` must drop the `set_aside` items instead."""
    ctx, mode = plan["context"], plan["modes"][bit]
    start = time.perf_counter()
    failure, lost, batches = None, [], []
    try:
        batches = [gen.generate(mode, bit, j, ctx) for j in range(generate.JOKES)]
        lost = list(batches[0].threads_lost)
    except Exception as e:  # noqa: BLE001 - a bit with no thread is a result, not a crash
        failure = type(e).__name__
        lost = list(getattr(e, "threads_lost", [])) or [f"{type(e).__name__}: {e}"[:100]]
    passing: list[list[int]] = []
    if batches:
        if prefetch := getattr(check, "prefetch", None):
            prefetch([t for b in batches for t in b.texts], ctx["age"])
        for b in batches:
            ok = []
            for i, t in enumerate(b.texts):
                try:
                    if check.check(t, ctx["age"]).ok:
                        ok.append(i)
                except Exception:  # noqa: BLE001 - a filter that cannot decide does not pass the line
                    pass
            passing.append(ok)
    wall = time.perf_counter() - start
    rule = ARMS[arm]["pick"]
    played = gen.played_lines() if rule == distinct.DISTINCT else None
    picked = _pick_thread(batches, passing, UniformSelector(pick_seed(plan["show"], bit)), played) if batches else None
    rec = {"show": plan["show"], "arm": arm, "bit": bit, "mode": mode, "wall_s": wall, "lost": lost, "failure": failure,
           "pick_rule": rule, "played": None}
    if picked:
        thread, tied = picked
        lines = [b.texts[thread] for b in batches]
        premise = gen._bits[bit][2][thread]
        gen.played_thread(bit, thread)
        rec["played"] = {"thread": thread, "tied": tied, "premise": premise, "lines": lines}
    return rec


def play_show(client, check, plan: dict, arm: str, directory: pathlib.Path) -> list[dict]:
    """One show of one arm, resumable: a finished bit is read back and its thread put back into the show memory."""
    gen = generate.ThreadGenerator(client, prompt_id=ARMS[arm]["prompt"])
    recs = []
    for bit in range(len(plan["modes"])):
        path = bit_path(directory, plan["show"], arm, bit)
        rec = _read(path)
        if rec is None:
            rec = write_bit(gen, check, plan, arm, bit)
            _write(path, rec)
            print(f"show {plan['show'] + 1}, arm {arm}, bit {bit + 1} of {len(plan['modes'])}: written in {rec['wall_s']:.1f} s", flush=True)
        elif rec["played"]:
            gen.remember(rec["played"]["premise"], rec["played"]["lines"])
        recs.append(rec)
    return recs


def generate_all(client, check, shows: list[dict], directory: pathlib.Path, warm: bool = True) -> dict[tuple[int, str], list[dict]]:
    todo = any(_read(bit_path(directory, p["show"], a, b)) is None for p in shows for a in ARMS for b in range(len(p["modes"])))
    if todo and warm:
        generate.warm_up(generate.ThreadGenerator(client))
    # arms alternate by show index, so a slow stretch of the machine does not fall on one arm
    return {(p["show"], a): play_show(client, check, p, a, directory)
            for p in shows for a in (ARMS if p["show"] % 2 == 0 else reversed(list(ARMS)))}


# --- measuring ---------------------------------------------------------------------------------------------------

def openers(recs: list[dict]) -> list[str]:
    return [r["played"]["lines"][0] for r in recs if r["played"]]


def opener_share(recs: list[dict], n_bits: int = N_BITS) -> float:
    """Repeats as a share of the n_bits - 1 bits that could repeat."""
    return distinct.opener_repeats(openers(recs)) / (n_bits - 1)


def paired_bar(a: np.ndarray, b: np.ndarray, n_boot: int = N_BOOT, seed: int = BOOT_SEED) -> dict:
    """A minus B per show (positive: B repeats less), mean and the bootstrap 95% CI over shows."""
    diffs = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    if len(diffs) < 2:
        return {"n_paired": len(diffs), "mean_diff": None, "ci95": None, "ci_above_zero": False}
    ci = cg.boot_ci(diffs, cg.boot_idx(len(diffs), n_boot, seed))
    return {"n_paired": len(diffs), "mean_diff": float(diffs.mean()), "ci95": ci, "ci_above_zero": ci[0] > 0}


def arm_stats(shows: dict[int, list[dict]], n_bits: int = N_BITS) -> dict:
    flat = [r for recs in shows.values() for r in recs]
    to_time = sum(any(m in x for m in TIME_LOSS) for r in flat for x in r["lost"])
    walls = [r["wall_s"] for r in flat]
    return {"bits": len(flat), "bits_played": sum(bool(r["played"]) for r in flat),
            "bits_to_bank": sum(not r["played"] for r in flat), "threads_lost": sum(len(r["lost"]) for r in flat),
            "threads_lost_to_time": to_time,
            "lost_to_time_share": to_time / (len(flat) * generate.K) if flat else None,
            "bit_p50_s": cg.percentile(walls, 50), "bit_p95_s": cg.percentile(walls, 95),
            "opener_repeats": {str(s): distinct.opener_repeats(openers(r)) for s, r in sorted(shows.items())},
            "opener_share_mean": float(np.mean([opener_share(r, n_bits) for r in shows.values()])) if shows else None}


# --- theme repeats (Claude Haiku, per pair of bits) --------------------------------------------------------------

def judge_digest() -> str:
    return hashlib.sha256("\x00".join([JUDGE_SYSTEM, json.dumps(JUDGE_SCHEMA, sort_keys=True),
                                       *map(str, (cg.SAFETY_PROVIDER, cg.SAFETY_MODEL, cg.SAFETY_THINKING))]).encode()).hexdigest()[:8]


def judge_user(earlier: list[str], later: list[str]) -> str:
    def show(lines: list[str]) -> str:
        return "\n".join(f"{i}. {plain(x)}" for i, x in enumerate(lines, 1))
    return f"First bit:\n{show(earlier)}\n\nSecond bit:\n{show(later)}"


def make_judge_client():
    timeout, deadline = generate.FILTER_TIMING
    return llm.from_env(timeout, role="safety_check", provider=cg.SAFETY_PROVIDER, model=cg.SAFETY_MODEL,
                        retries=generate.FILTER_RETRIES, deadline_s=deadline, thinking=cg.SAFETY_THINKING)


def pair_path(directory: pathlib.Path, earlier: list[str], later: list[str]) -> pathlib.Path:
    h = hashlib.sha256(judge_user(earlier, later).encode()).hexdigest()[:16]
    return directory / "judge_cache" / judge_digest() / f"{h}.json"


def _parse_repeat(reply: str) -> bool:
    v = json.loads(llm.strip_fence(reply))["repeat"]
    if not isinstance(v, bool):
        raise ValueError("repeat is not a boolean")
    return v


def judge_pair(client, earlier: list[str], later: list[str], directory: pathlib.Path) -> bool | None:
    """Whether `later` repeats `earlier`'s subject; None when the judge could not answer (an outage is not cached)."""
    path = pair_path(directory, earlier, later)
    if (hit := _read(path)) is not None:
        return hit["repeat"]
    try:
        v = _parse_repeat(client.chat(JUDGE_SYSTEM, judge_user(earlier, later), json_reply=JUDGE_SCHEMA, validate=_parse_repeat))
    except (llm.LLMError, ValueError, KeyError, TypeError, AttributeError):
        return None
    _write(path, {"repeat": v})
    return v


def theme_repeats(client, recs: list[dict], directory: pathlib.Path) -> dict:
    """Per bit after the first: a repeat when the judge says yes against ANY earlier played bit of the show. A bit is
    `unjudged` when no pair said yes and some pair got no answer."""
    played = [r["played"]["lines"] for r in recs if r["played"]]
    repeats = unjudged = 0
    for i in range(1, len(played)):
        answers = [judge_pair(client, played[j], played[i], directory) for j in range(i)]
        yes = any(a is True for a in answers)
        repeats += yes
        unjudged += not yes and any(a is None for a in answers)
    return {"bits_checked": max(len(played) - 1, 0), "theme_repeats": repeats, "unjudged": unjudged}


# --- your checks: theme labels and the blind funniness vote ------------------------------------------------------

def review_picks(records: dict[tuple[int, str], list[dict]], n: int = REVIEW_N, seed: str = SEED) -> list[dict]:
    """A fixed draw of (earlier, later) bit pairs from one show of one arm; the arm is not shown."""
    pool = []
    for (show, arm), recs in sorted(records.items()):
        played = [r for r in recs if r["played"]]
        for i in range(1, len(played)):
            j = random.Random(f"{seed}:{show}{arm}{i}").randrange(i)
            pool.append({"key": f"{show}-{arm}-{played[i]['bit']}", "show": show, "arm": arm,
                         "later": played[i]["played"]["lines"], "earlier": played[j]["played"]["lines"]})
    random.Random(f"{seed}:review").shuffle(pool)
    return pool[:n]


def vote_items(records: dict[tuple[int, str], list[dict]], n: int = VOTE_N, seed: str = SEED) -> list[dict]:
    """Blind pairs: the same show index and bit, A against B, sides shuffled; only bits both arms played."""
    both = [(s, b) for (s, arm), recs in sorted(records.items()) if arm == "A" and (s, "B") in records
            for b, r in enumerate(recs) if r["played"] and records[(s, "B")][b]["played"]]
    random.Random(f"{seed}:vote").shuffle(both)
    items = []
    for s, b in both[:n]:
        swap = random.Random(f"{seed}:side:{s}:{b}").random() < 0.5
        x, y = ("B", "A") if swap else ("A", "B")
        items.append({"key": f"{s}-{b}", "X": x, "Y": y,
                      "lines": {x: records[(s, x)][b]["played"]["lines"], y: records[(s, y)][b]["played"]["lines"]}})
    return items


def vote_tally(items: list[dict], answers: dict[str, str]) -> dict:
    """answers[key] is "X", "Y" or "tie". The bar: B wins or ties at least BARS['vote_min'] pairs (not clearly worse)."""
    wins = {"A": 0, "B": 0, "tie": 0}
    for it in items:
        a = answers.get(it["key"])
        if a in ("X", "Y"):
            wins[it[a]] += 1
        elif a == "tie":
            wins["tie"] += 1
    answered = sum(wins.values())
    complete = answered == len(items) > 0
    return {"asked": len(items), "answered": answered, "A": wins["A"], "B": wins["B"], "ties": wins["tie"],
            "complete": complete, "passes": (wins["B"] + wins["tie"] >= BARS["vote_min"]) if complete else None}


def review_tally(picks: list[dict], answers: dict[str, str], directory: pathlib.Path) -> dict:
    """You against the judge on the drawn pairs: numbers only. Pairs the judge never answered are not compared."""
    labels = {p["key"]: _read(pair_path(directory, p["earlier"], p["later"])) for p in picks}
    got = [k for k in answers if labels.get(k) is not None]
    return {"asked": len(picks), "answered": len(got), "disagree": sum((answers[k] == "y") != labels[k]["repeat"] for k in got)}


def verdict(res: dict) -> dict:
    """The bars of Exp 43. (a) B's mean opener-repeat share at most 2/8 per show AND the paired CI of A - B above 0;
    (b) no slower: B's p95 bit time inside the 12 s budget and at most 5% of threads lost to time; (c) the funniness
    vote. (a) and (b) both pass and (c) not done: pending-vote; (c) failed: user-decides."""
    b, bar = res["arms"]["B"], res["opener_paired"]
    a_ok = b["opener_share_mean"] is not None and b["opener_share_mean"] <= BARS["opener_share_max"] and bar["ci_above_zero"]
    b_ok = (b["bit_p95_s"] is not None and b["bit_p95_s"] <= BARS["bit_budget_s"]
            and (b["lost_to_time_share"] or 0.0) <= BARS["lost_to_time_max"])
    c = (res.get("vote") or {}).get("passes")
    if not (a_ok and b_ok):
        status = "reject"
    elif c is None:
        status = "pending-vote"
    else:
        status = "adopt" if c else "user-decides"
    return {"a_opener": bool(a_ok), "b_speed": bool(b_ok), "c_vote": c, "status": status}


# --- run and score -----------------------------------------------------------------------------------------------

def votes_path(directory: pathlib.Path) -> pathlib.Path:
    return directory / "votes.json"


def review_path(directory: pathlib.Path) -> pathlib.Path:
    return directory / "review.json"


def score(records: dict[tuple[int, str], list[dict]], theme: dict, directory: pathlib.Path, n_bits: int = N_BITS) -> dict:
    """Counts and rates only: no joke text reaches the record."""
    by_arm = {a: {s: recs for (s, arm), recs in records.items() if arm == a} for a in ARMS}
    shows = sorted(set(by_arm["A"]) & set(by_arm["B"]))
    paired = paired_bar(np.array([opener_share(by_arm["A"][s], n_bits) for s in shows]),
                        np.array([opener_share(by_arm["B"][s], n_bits) for s in shows]))
    res = {"n_shows": len(shows), "n_bits": n_bits, "arms": {a: arm_stats(by_arm[a], n_bits) for a in ARMS},
           "opener_paired": paired, "theme": theme, "bars": BARS,
           "vote": vote_tally(vote_items(records), _read(votes_path(directory)) or {}),
           "review": review_tally(review_picks(records), _read(review_path(directory)) or {}, directory)}
    res["verdict"] = verdict(res)
    return res


def params(n_shows: int = N_SHOWS, n_bits: int = N_BITS) -> dict:
    d = run_dir(n_shows, n_bits)
    answers = hashlib.sha256(b"".join(p.read_bytes() if p.exists() else b"" for p in (votes_path(d), review_path(d)))).hexdigest()[:8]
    return {"n_shows": n_shows, "n_bits": n_bits, "digest_": digest(n_shows, n_bits), "judge_digest_": judge_digest(),
            "answers_digest_": answers}


def judge_themes(judge, records: dict[tuple[int, str], list[dict]], directory: pathlib.Path) -> dict:
    out = {}
    for a in ARMS:
        shows = {}
        for (s, arm), recs in sorted(records.items()):
            if arm == a:
                shows[str(s)] = theme_repeats(judge, recs, directory)
                print(f"theme labels: arm {a}, show {s + 1} done", flush=True)  # every pair of bits: the slow quiet step
        out[a] = {"shows": shows, "theme_repeats": sum(x["theme_repeats"] for x in shows.values()),
                  "bits_checked": sum(x["bits_checked"] for x in shows.values())}
    return out


def run(n_shows: int = N_SHOWS, n_bits: int = N_BITS, **_) -> dict:
    """Writes the missing bits on the live writer, judges theme repeats, scores. The extra keyword arguments are the
    digests that key the record, so a change to the code or your answers reruns it."""
    shows, directory = plans(n_shows, n_bits), run_dir(n_shows, n_bits)
    client = generate.writer_client()
    check = generate.LiveSafety(llm.from_env(generate.FILTER_TIMING[0], role="safety_check", retries=generate.FILTER_RETRIES,
                                             deadline_s=generate.FILTER_TIMING[1]))
    records = generate_all(client, check, shows, directory)
    return score(records, judge_themes(make_judge_client(), records, directory), directory, n_bits)


def load_records(n_shows: int = N_SHOWS, n_bits: int = N_BITS) -> dict[tuple[int, str], list[dict]]:
    d = run_dir(n_shows, n_bits)
    out = {}
    for p in plans(n_shows, n_bits):
        for a in ARMS:
            recs = [_read(bit_path(d, p["show"], a, b)) for b in range(n_bits)]
            if all(recs):
                out[(p["show"], a)] = recs
    return out


def ask(items: list[dict], path: pathlib.Path, prompt: str, options: tuple, show, read=input, out=print) -> int:
    """Asks each item not answered yet, saving after every answer; `q` stops. Returns how many items are answered."""
    answers = _read(path) or {}
    for n, it in enumerate(items, 1):
        if it["key"] in answers:
            continue
        out(f"\n{n} of {len(items)}\n{show(it)}")
        a = read(prompt).strip()
        while a not in options + ("q",):
            a = read(prompt).strip()
        if a == "q":
            break
        answers[it["key"]] = a
        _write(path, answers)
    return sum(it["key"] in answers for it in items)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=("run", "review", "vote", "score"))
    ap.add_argument("--rerun", action="store_true")
    ap.add_argument("--env-file")
    a = ap.parse_args()
    if a.env_file:
        from dotenv import load_dotenv
        load_dotenv(a.env_file, override=True)
    os.environ.setdefault("JOKE_WRITER_PROVIDER", "ollama")
    d = run_dir()
    if a.command == "review":
        picks = review_picks(load_records())
        done = ask(picks, review_path(d), "Does the second bit repeat the first's subject? [y/n/q] ", ("y", "n"),
                   lambda it: judge_user(it["earlier"], it["later"]))
        print(f"{done} of {len(picks)} answered; now `score`.")
        return
    if a.command == "vote":
        items = vote_items(load_records())
        done = ask(items, votes_path(d), "Funnier: X, Y or tie? [X/Y/tie/q] ", ("X", "Y", "tie"),
                   lambda it: "\n".join(f"{k}:\n" + "\n".join(plain(x) for x in it["lines"][it[k]]) + "\n" for k in ("X", "Y")))
        print(f"{done} of {len(items)} answered; now `score`.")
        return
    res = cache.run_or_load(NAME, run, rerun=a.rerun, **params())
    print(json.dumps({"arms": {k: {x: v[x] for x in ("opener_share_mean", "bit_p95_s", "lost_to_time_share")}
                               for k, v in res["arms"].items()},
                      "opener_paired": res["opener_paired"], "verdict": res["verdict"]}, indent=1))


if __name__ == "__main__":
    main()
