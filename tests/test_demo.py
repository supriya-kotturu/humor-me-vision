"""Demo mode: the signed token, how many shows run at once, what the server overrides, what the director learns from, and the seed export."""
import asyncio
import datetime
import json
import logging
import pathlib
import sys
import tempfile
import time
import types
import urllib.request

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from app import demo, generate, llm, safety, tonight  # noqa: E402
from app.log import SessionLog, read_session  # noqa: E402
from scripts import demo_token  # noqa: E402
from scripts.export_seed import export  # noqa: E402
from test_bit_label import Rater, go  # noqa: E402
from test_show_loop import FAST, FakeTTS, main, press, pump, start  # noqa: E402

SECRET, NOW = "0123456789abcdef" * 4, 1_800_000_000
with pytest.MonkeyPatch.context() as _env:
    _env.setenv("DEMO_SECRET", SECRET)
    TOKEN = demo.make_token("prof-1", 0)
STOPPED = "The show stopped early. Please try again."
BASE, FUNNIER, TRAINED = "qwen3:4b-instruct", "humor-qwen3-B", "humor-qwen3-S2e1D2"


@pytest.fixture
def server(monkeypatch, tmp_path):
    seed, logs = tmp_path / "seed", tmp_path / "logs"
    go(seed, Rater([3], [3]))  # one earlier live show for the director to learn from
    (tmp_path / "blocklist.txt").write_text("zzzplaceholder\n", encoding="utf-8")  # visitors get a live room
    monkeypatch.setattr(safety, "BLOCKLIST_LOCAL", tmp_path / "blocklist.txt")
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("DEMO_SECRET", SECRET)
    monkeypatch.delenv("JOKE_WRITERS", raising=False)
    monkeypatch.delenv("JOKE_WRITER_MODEL", raising=False)
    monkeypatch.setattr(demo, "_on_stage", 0)
    monkeypatch.setattr(main, "get_tts", FakeTTS)
    monkeypatch.setattr(main, "load_voice", FakeTTS)
    monkeypatch.setattr(main, "stages", [])
    monkeypatch.setattr(main, "seed_dir", seed)
    monkeypatch.setattr(main, "sessions_dir", logs)
    monkeypatch.setattr(main, "reaction_config", FAST)
    return seed, logs


def connect():
    return TestClient(main.app).websocket_connect("/ws")


def begin(code=TOKEN, room="live", **extra):
    return {**start(room), **({} if code is None else {"code": code}), **extra}


def refused(ws, msg):
    ws.send_json(msg)
    reply = ws.receive_json()
    assert (reply["type"], reply["about"]) == ("error", "start")
    return reply["message"]


def watch(ws):
    """Pump to the end of a live show, answering every joke so no window has to time out."""
    return pump(ws, on_open=lambda m: press(ws, m, "K"))


def played(ws):
    assert watch(ws)[-1]["status"] == "finished"


def test_a_wrong_or_missing_token_is_refused_and_the_socket_stays_open(server):
    with connect() as ws:
        for code in (None, "nope", "\ud800", 7):
            assert "not right" in refused(ws, {**begin(None), "code": code})
        assert "expired" in refused(ws, begin(demo.make_token("prof-1", 1)))
        ws.send_json(begin())
        played(ws)


def test_a_second_show_is_refused_while_one_runs_and_a_dropped_socket_frees_the_slot(server):
    with connect() as first:
        first.send_json(begin())
        pump(first, stop=lambda m: m["type"] == "writer")  # running: it now waits for a "played" that never comes
        with connect() as second:
            assert "on stage" in refused(second, begin())
    with connect() as third:
        third.send_json(begin())
        played(third)


@pytest.mark.parametrize("fails", [False, True])
def test_the_slot_is_free_after_a_show_that_finished_or_failed(server, monkeypatch, fails):
    def broken(*args):
        raise ValueError("no writer")

    with monkeypatch.context() as m, connect() as ws:
        if fails:
            m.setattr(main, "make_stack", broken)
        ws.send_json(begin())
        seen = watch(ws)
    assert seen[-1]["status"] == ("aborted" if fails else "finished")
    assert [x["message"] for x in seen if x["type"] == "error"] == ([STOPPED] if fails else [])
    with connect() as ws:
        ws.send_json(begin())
        played(ws)


def test_a_visitor_picks_how_many_bits_are_played_and_each_headline_gets_one(server, monkeypatch):
    class Generator(main.BankGenerator):
        def set_tonight(self, ctx):
            given.append(ctx)

    given, ctx = [], tonight.TonightContext([], None, ["a", "b", "c"])
    monkeypatch.setattr(main, "tonight_vet", lambda approved: ctx)
    monkeypatch.setattr(main.tonight, "enabled", lambda: True)
    monkeypatch.setattr(main, "make_stack", lambda *_: (Generator(), main.BankOnlySafety(), None, None))
    with connect() as ws:
        ws.send_json(begin(bits=3, tonight={"facts": [], "market": None, "gists": ["a", "b", "c"]}))
        played(ws)
    assert given == [ctx] and ctx.headline_bits == {0, 1, 2}
    (path,) = server[1].glob("*.jsonl")
    assert sum(r["event"] == "bit_end" for r in read_session(path)) == 3


def test_visitors_teach_the_next_show_but_our_own_checks_and_corrupt_logs_do_not(server, monkeypatch):
    seed, logs = server
    learnt_from = []
    real = main.load_director
    monkeypatch.setattr(main, "load_director", lambda s, **k: learnt_from.append(len(s)) or real(s, **k))
    for code in (TOKEN, demo.make_token("deploy-test", 0), TOKEN):
        with connect() as ws:
            ws.send_json(begin(code, bits=1))
            played(ws)
    assert learnt_from == [1, 2, 2]  # the seed; then the visitor's show too; the check adds nothing
    (logs / "corrupt.jsonl").write_text("not json\n{}\n", encoding="utf-8")
    assert len(main.past_sessions()) == 3 and len(list(seed.iterdir())) == 1


def test_a_dead_safety_check_refuses_the_show_instead_of_playing_only_stock_jokes(server, monkeypatch):
    def rejected(*args, **kwargs):
        raise llm.LLMError("http 401", 401)

    checker = generate.LiveSafety(types.SimpleNamespace(chat=rejected))
    with monkeypatch.context() as m, connect() as ws:
        m.setattr(main, "make_stack", lambda *_: (main.BankGenerator(), checker, None, None))
        assert refused(ws, begin()) == main.CHECKER_DOWN
    assert not server[1].exists() or not list(server[1].glob("*.jsonl"))  # no show, so no log
    with connect() as ws:  # and the slot is free
        ws.send_json(begin())
        played(ws)


def test_a_show_that_outlives_the_limit_is_stopped_and_frees_the_slot(server, monkeypatch):
    _, logs = server
    with monkeypatch.context() as m, connect() as ws:
        m.setattr(demo, "MAX_SHOW_S", 0.2)
        ws.send_json(begin())
        seen = []
        while not seen or seen[-1]["type"] != "show_end":  # never sends "played", as a paused or frozen tab would not
            frame = ws.receive()
            if frame.get("text"):
                seen.append(json.loads(frame["text"]))
    assert (seen[-1]["status"], seen[-1]["ratable"]) == ("aborted", True)
    assert [x["message"] for x in seen if x["type"] == "error"] == [STOPPED]
    (path,) = logs.glob("*.jsonl")
    assert (read_session(path)[-1]["event"], read_session(path)[-1]["status"]) == ("show_end", "aborted")
    with connect() as ws:
        ws.send_json(begin())
        played(ws)


def test_a_visitors_show_is_8_live_bits_from_the_seed_and_records_nothing_not_asked_for(server, monkeypatch, caplog):
    seed, logs = server
    before = {p.name: p.read_bytes() for p in seed.iterdir()}
    read, real = [], main.load_sessions
    monkeypatch.setattr(main, "load_sessions", lambda d, **k: read.append(d) or real(d, **k))
    cached_from, build = [], main.build_pool
    monkeypatch.setattr(main, "build_pool", lambda lines, sessions: cached_from.append(sessions) or build(lines, sessions))
    caplog.set_level(logging.DEBUG)
    with connect() as ws:
        ws.send_json(begin(operator="Alice", consent=True))
        ws.send_json({"type": "face_status", "state": "failed", "reason": "denied"})
        seen = pump(ws, stop=lambda m: m["type"] == "line")
        ws.send_json({"type": "face", "t": 1.0, "smile": 0.5, "squint": 0, "jaw": 0, "present": True})  # mid-show
        seen += watch(ws)
    (path,) = logs.glob("*.jsonl")  # the log and no recording
    rows = read_session(path)
    assert not any(m["type"] == "record" for m in seen)
    assert rows[0]["room"] == "live" and rows[0]["operator"] == "prof-1" and rows[0]["audio"]["consent"] is False
    assert rows[0]["face"] == {"requested": False, "delegate": None}
    assert not {"face", "face_status"} & {r["event"] for r in rows}
    assert sum(r["event"] == "bit_end" for r in rows) == 8
    assert cached_from == [[]]  # no joke from an earlier show is played to a visitor
    assert set(read) == {seed, logs} and {p.name: p.read_bytes() for p in seed.iterdir()} == before
    for private in (TOKEN.rsplit(".", 1)[1], SECRET):  # the signature is in every form of the token
        assert private not in caplog.text and private not in path.read_text(encoding="utf-8")
    assert [r.getMessage() for r in caplog.records if "prof-1" in r.getMessage()] == ["demo show started for token prof-1"]


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setenv("DEMO_SECRET", SECRET)
    monkeypatch.setattr(demo, "_on_stage", 0)
    monkeypatch.setattr(demo, "now", lambda: NOW)


def said(token):
    with tempfile.TemporaryDirectory() as logs:  # its own, so no call counts toward another's limits
        reply = demo.claim(token, logs=pathlib.Path(logs))
    demo.release()
    return reply


def test_only_a_signed_unexpired_token_is_accepted(clock, monkeypatch):
    live, gone = demo.make_token("guest", NOW + 86400), demo.make_token("guest", NOW - 1)
    assert said(live) is None and said(demo.make_token("prof-1", 0)) is None
    assert "expired" in said(gone)

    label, expires, signature = gone.split(".")
    forged = [f"{label}.{NOW + 10}.{signature}", f"{label}.0.{signature}", f"prof-1.{live.split('.', 1)[1]}",
              f"{label}.{int(expires) - 1}.{signature}",  # tampered and expired: not ours, so not told it expired
              f"{live}.x", f"{label}.{signature}", f"{label}.soon.{signature}", f"Guest.0.{signature}",
              f"{label}.0.{'é' * 64}", "\ud800.0.x", "", None]
    assert {said(token) for token in forged} == {"That demo token is not right."}

    monkeypatch.setenv("DEMO_SECRET", f" {SECRET}\n")
    assert said(live) is None
    monkeypatch.setenv("DEMO_SECRET", SECRET[::-1])
    assert "not right" in said(live)


def test_the_script_makes_a_token_the_server_accepts(clock, monkeypatch, capsys):
    monkeypatch.setattr(demo_token, "time", lambda: NOW)
    demo_token.main(["prof-1", "--url", "https://demo.example/"])
    token, expires, link = capsys.readouterr().out.splitlines()
    assert token.split(".")[:2] == ["prof-1", str(NOW + 7 * 86400)] and said(token) is None
    assert link == f"https://demo.example/#code={token}"
    assert time.strftime("%Y-%m-%d %H:%M", time.localtime(NOW + 7 * 86400)) in expires
    demo_token.main(["prof-1", "--never"])
    token, expires = capsys.readouterr().out.splitlines()
    assert token == TOKEN and expires == "expires: never"

    for bad in (["prof-1", "--never", "--days", "7"], ["prof-1", "--days", "0"], ["Prof Smith"]):
        with pytest.raises(SystemExit):
            demo_token.main(bad)
    monkeypatch.delenv("DEMO_SECRET")
    with pytest.raises(SystemExit, match="DEMO_SECRET"):
        demo_token.main(["prof-1"])


def test_face_numbers_are_logged_for_a_visitor_who_turned_smile_tracking_on(server):
    _, logs = server
    with connect() as ws:
        ws.send_json(begin(face=True))
        seen = pump(ws, stop=lambda m: m["type"] == "line")
        ws.send_json({"type": "face", "t": 1.0, "smile": 0.5, "squint": 0, "jaw": 0, "present": True})
        seen += watch(ws)
    (path,) = logs.glob("*.jsonl")
    rows = read_session(path)
    assert rows[0]["face"]["requested"] is True
    assert [r["smile"] for r in rows if r["event"] == "face"] == [0.5]


def test_the_override_keeps_the_visitors_show_options_and_forces_the_rest():
    chosen = {"tonight": {"facts": ["x"]}, "prompt": "gen-v6", "distinct": True, "face": {"requested": True, "delegate": "CPU"}}
    out = demo.override({**chosen, "room": "sim", "consent": True, "operator": "Alice"}, TOKEN)
    assert out == {**chosen, "room": "live", "consent": False, "operator": "prof-1"}


@pytest.fixture
def news(server, monkeypatch, tmp_path):
    """The news panel switched on, with its cache in a tmp folder and no way to the network."""
    monkeypatch.setenv("TONIGHT", "1")
    monkeypatch.setattr(tonight, "DATA", tmp_path / "tonight")
    built = []
    monkeypatch.setattr(main, "tonight_clients", lambda: built.append("client") or (None, None))
    monkeypatch.setattr(tonight, "http_get", lambda url: built.append(url))
    return built


def ask_news(token):
    headers = {} if token is None else {"X-Demo-Token": token}
    return TestClient(main.app).get("/tonight?refresh=true", headers=headers).json()


def cache_today(errors):
    path = tonight.cache_path(datetime.date.today().isoformat())
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"date": "d", "market": None, "gists": ["a gist"], "report": {}, "errors": errors}),
                    encoding="utf-8")


def test_news_needs_a_token_before_anything_is_spent(news, monkeypatch):
    cache_today([])
    for token in (None, "nope", demo.make_token("prof-1", 1)):
        assert ask_news(token) == {"enabled": False}
    assert news == []


def test_a_visitor_cannot_refetch_the_news_or_read_why_it_failed(news, caplog):
    cache_today(["market: URLError: http://internal/path"])
    listing = ask_news(TOKEN)
    assert listing["gists"] == ["a gist"] and listing["errors"] == [main.NEWS_FAILED]
    assert news == [] and "http://internal/path" in caplog.text


def test_a_visitor_is_not_shown_the_exception_behind_a_failure(news, monkeypatch):
    def no_key():
        raise RuntimeError("/data/secret")

    monkeypatch.setattr(main, "tonight_build", no_key)
    assert ask_news(TOKEN)["errors"] == [main.NEWS_FAILED]


def test_a_visitor_sees_how_many_shows_are_left(server, monkeypatch):
    def left(token):
        return TestClient(main.app).get("/shows-left", headers={"X-Demo-Token": token}).json()

    for name, value in (("FREE_SHOWS_PER_DAY", "1"), ("SHOWS_PER_DAY", "3"), ("SHOWS_PER_TOKEN", "5")):
        monkeypatch.setenv(name, value)
    free = demo.make_token(demo.TRIAL, 0)
    room = {"free": 1, "at_once": 1}
    plain = {"today": 1, "token": None, "per_token": 5, **room}
    assert (left(free), left("nope"), left(TOKEN)) == (plain, plain, {"today": 3, "token": 5, "per_token": 5, **room})
    for token in (free, TOKEN):
        assert demo.claim(token, logs=server[1]) is None
        demo.release()
    assert (left(free), left(TOKEN)) == ({**plain, "today": 0}, {"today": 1, "token": 4, "per_token": 5, **room})
    monkeypatch.delenv("DEMO_MODE")
    assert left(TOKEN) == {}


def test_a_start_abandoned_while_the_robot_wakes_still_counts(server, monkeypatch):
    monkeypatch.setenv("SHOWS_PER_DAY", "1")
    monkeypatch.setattr(main, "make_stack", lambda *_: (_ for _ in ()).throw(ValueError("no writer")))
    with connect() as ws:
        ws.send_json(begin())
        assert pump(ws)[-1]["status"] == "aborted"
        assert not list(server[1].glob("*.jsonl")) and refused(ws, begin()) == demo.FULL


def test_a_fetch_that_found_no_news_is_not_repeated_at_once(news, monkeypatch):
    builds = []
    monkeypatch.setattr(main, "news_empty", None)
    monkeypatch.setattr(tonight, "build", lambda *_: builds.append(1) or {
        "date": "d", "market": None, "gists": [], "report": {}, "errors": []})
    ask_news(TOKEN), ask_news(TOKEN)
    assert builds == [1]
    monkeypatch.setattr(main, "NEWS_RETRY_S", 0)
    ask_news(TOKEN)
    assert builds == [1, 1]


def test_the_laptop_keeps_its_own_filler_headline_bits_and_start(server, monkeypatch):
    class Generator(main.BankGenerator):
        def set_tonight(self, ctx):
            pass

    class Safety(main.BankOnlySafety):
        def ping(self):
            raise llm.LLMError("down")  # on the laptop the bank covers for a dead checker

    ctx, filler, build = tonight.TonightContext([], None, ["a", "b", "c"]), [], main.build_pool
    monkeypatch.delenv("DEMO_MODE")
    monkeypatch.setattr(main, "tonight_vet", lambda approved: ctx)
    monkeypatch.setattr(main.tonight, "enabled", lambda: True)
    monkeypatch.setattr(main, "make_stack", lambda *_: (Generator(), Safety(), None, list(generate.BRIDGES)))
    monkeypatch.setattr(main, "build_pool", lambda lines, sessions: filler.append(lines) or build(lines, sessions))
    with connect() as ws:
        ws.send_json(begin(tonight={"facts": [], "market": None, "gists": ["a", "b", "c"]}))
        played(ws)
    assert filler == [list(generate.BRIDGES)] and ctx.headline_bits is None


def test_visitors_who_arrive_together_share_one_news_fetch(news, monkeypatch):
    builds = []

    def build(*_):
        builds.append(1)
        time.sleep(0.05)  # a fetch still running when the others arrive
        return {"date": "d", "market": None, "gists": ["a gist"], "report": {}, "errors": []}
    monkeypatch.setattr(tonight, "build", build)

    async def together():
        return await asyncio.gather(*(main.get_tonight(x_demo_token=TOKEN) for _ in range(5)))
    assert [r["gists"] for r in asyncio.run(together())] == [["a gist"]] * 5 and builds == [1]


def test_the_plain_link_the_whole_demo_and_each_token_have_their_own_limit(server, monkeypatch):
    for name, value in (("FREE_SHOWS_PER_DAY", "1"), ("SHOWS_PER_DAY", "3"), ("SHOWS_PER_TOKEN", "2")):
        monkeypatch.setenv(name, value)
    free, prof, other = (demo.make_token(label, 0) for label in (demo.TRIAL, "prof-1", "prof-2"))
    with connect() as ws:
        def show(token):
            ws.send_json(begin(token, bits=1))
            played(ws)

        show(free)
        assert refused(ws, begin(free)) == demo.FULL  # the link's day; a token still plays
        show(prof)
        show(prof)
        assert refused(ws, begin(prof)) == demo.SPENT  # the token's life
        assert refused(ws, begin(other)) == demo.FULL  # everyone's day
    assert all("reach out" in message for message in (demo.FULL, demo.SPENT))  # the screen offers its request form on this
    monkeypatch.setattr(demo, "now", lambda: time.time() + 86401)
    for token, refusal in ((free, None), (other, None), (prof, demo.SPENT)):  # a new day renews all but a spent token
        assert demo.claim(token, logs=server[1]) == refusal
        demo.release()


@pytest.fixture
def two_writers(server, monkeypatch):
    for name, value in (("JOKE_SOURCE", "llm"), ("JOKE_WRITER_PROVIDER", "ollama"),
                        ("JOKE_WRITERS", f"{BASE},{FUNNIER},{TRAINED}"), ("JOKE_WRITER_MODEL", FUNNIER)):
        monkeypatch.setenv(name, value)


def test_a_visitor_sees_the_writers_and_styles_without_waking_ollama(two_writers, monkeypatch):
    asked = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: asked.append(a))
    got = TestClient(main.app).get("/writers").json()
    assert got == {"enabled": True, "default": FUNNIER, **main.writers.prompt_fields(), "writers": [
        {"model": FUNNIER, "label": "Trained to be funnier", "installed": True},
        {"model": TRAINED, "label": "Trained on everyday topics, then to be funnier", "installed": True},
        {"model": BASE, "label": "Before training", "installed": True}]}
    assert asked == [] and got["prompts"] and {"default_prompt", "distinct_default"} <= got.keys()
    monkeypatch.setenv("JOKE_WRITERS", BASE)
    assert TestClient(main.app).get("/writers").json()["enabled"] is False


def test_a_visitors_choices_reach_the_show_and_an_unoffered_one_never_takes_the_stage(two_writers, monkeypatch):
    chosen = []
    monkeypatch.setattr(main.writers, "unload_others", lambda writer: [])

    def stack(room, writer, prompt):
        chosen.append((writer, prompt))
        return main.BankGenerator(), main.BankOnlySafety(), None, None

    monkeypatch.setattr(main, "make_stack", stack)
    with connect() as ws:
        for junk in ({"writer": "humor-qwen3-C"}, {"prompt": "gen-v9"}):
            assert "not on offer" in refused(ws, begin(**junk))
        assert demo._on_stage == 0
        ws.send_json(begin(writer=BASE, prompt="gen-v4"))
        played(ws)
    assert chosen == [(BASE, "gen-v4")]


def test_demo_mode_hides_what_would_cost_money_or_record(server, monkeypatch):
    monkeypatch.setenv("TONIGHT", "1")
    client = TestClient(main.app)
    assert client.get("/writers").json()["enabled"] is False
    assert client.get("/tonight").json() == {"enabled": False}
    assert client.post("/tonight/check", json={"facts": ["it is raining"]}).status_code == 404
    assert client.post("/face-check", json={}).status_code == 404


@pytest.mark.parametrize("save", [lambda ws, live: main._rate(ws, live, 3), lambda ws, live: main._pause(ws, live, "pause")])
def test_a_failed_save_names_no_server_path(server, monkeypatch, save):
    def full(*_, **__):
        raise OSError(28, "No space left on device", "/data/sessions/a.jsonl")
    sent = []

    async def send_json(msg):
        sent.append(msg)
    monkeypatch.setattr(main, "_rows_of", lambda live: [{"event": "show_end"}])
    live = types.SimpleNamespace(running=True, pauses=types.SimpleNamespace(paused=False), log=types.SimpleNamespace(write=full),
                                 clock=types.SimpleNamespace(now=lambda: 1.0))
    asyncio.run(save(types.SimpleNamespace(send_json=send_json), live))
    assert [m["type"] for m in sent] == ["error"] and "/data" not in sent[0]["message"]


def test_two_visitors_play_together_each_on_their_own_voice_and_writer_and_a_third_waits(server, monkeypatch):
    urls, used = ["http://w1/v1", "http://w2/v1"], []
    monkeypatch.setenv("WRITER_URLS", ",".join(urls))
    ready = [main.Stage(i, FakeTTS(), url) for i, url in enumerate(urls)]
    monkeypatch.setattr(main, "stages", list(ready))

    def stack(*_):
        generator = main.BankGenerator()
        generator.client = types.SimpleNamespace(base_url="http://shared/v1", model=FUNNIER, local=False)
        return generator, main.BankOnlySafety(), None, None
    run = main.run_show
    monkeypatch.setattr(main, "make_stack", stack)
    monkeypatch.setattr(main, "run_show", lambda *a, **kw: used.append((kw["tts"], kw["generator"].client.base_url)) or run(*a, **kw))
    with connect() as one, connect() as two, connect() as three:
        for ws in (one, two):
            ws.send_json(begin(bits=1))
            assert ws.receive_json()["type"] == "writer"
        assert main.stages == [] and "on stage" in refused(three, begin(bits=1))
        assert TestClient(main.app).get("/shows-left").json().items() >= {"free": 0, "at_once": 2}.items()
        played(one), played(two)
    assert used == [(stage.voice, stage.writer_url) for stage in ready]
    assert demo._on_stage == 0 and sorted(main.stages) == ready
    assert len(list(server[1].glob("*.jsonl"))) == 2


def test_a_typo_in_a_limit_stops_the_boot(server, monkeypatch):
    monkeypatch.setenv("SHOWS_PER_DAY", "fifteen")
    with pytest.raises(ValueError, match="fifteen"), TestClient(main.app):
        pass


def test_boot_needs_a_long_secret_and_loads_the_voice(server, monkeypatch):
    loaded = []
    monkeypatch.setattr(main, "load_voice", lambda: loaded.append(1) or FakeTTS())
    monkeypatch.setenv("WRITER_URLS", "http://w1/v1,http://w2/v1,http://w3/v1")
    monkeypatch.setenv("SHOWS_AT_ONCE", "2")
    with TestClient(main.app):
        assert loaded == [1, 1] and [s.writer_url for s in main.stages] == ["http://w1/v1", "http://w2/v1"]
    with monkeypatch.context() as m:
        m.setenv("JOKE_WRITERS", "qwen9")
        with pytest.raises(ValueError, match="qwen9"), TestClient(main.app):
            pass
    monkeypatch.setenv("DEMO_SECRET", SECRET[:31])
    with pytest.raises(RuntimeError, match="DEMO_SECRET"), TestClient(main.app):
        pass


def test_the_seed_export_drops_what_is_personal_and_teaches_the_same(tmp_path):
    source, out = tmp_path / "source", tmp_path / "out"
    fact = "Zoë's thesis is due"
    rows = go(source, Rater([3], [3, 1]), operator="Alice", face={"requested": True, "delegate": "CPU"})
    log = SessionLog(source)
    log.path = next(source.iterdir())
    log.session_id = rows[0]["session"]
    log.write("face", t=1.0, smile=0.5, squint=0.0, jaw=0.0, present=True)
    log.write("tonight", facts=[fact], market=None, gists=[], report={})
    log.write("candidates", bit=0, joke=0, prompt_id="p", prompt=json.dumps({"facts": [fact]}),
              generator_id="g", items=[])
    original = log.path.read_bytes()

    assert export(source, out) == 1
    text = (out / log.path.name).read_text(encoding="utf-8")
    assert "Alice" not in text and "thesis" not in text
    copy = read_session(out / log.path.name)
    assert "face" not in copy[0] and not {"face", "candidates"} & {r["event"] for r in copy}
    assert log.path.read_bytes() == original
    with pytest.raises(SystemExit):
        export(source, source)
