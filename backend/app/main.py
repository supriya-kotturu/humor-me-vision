import asyncio
import contextlib
import logging
import os
import pathlib
import secrets
import time
import types
from typing import NamedTuple

from fastapi import Depends, FastAPI, Header, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.bank import BankGenerator
from app.cache import build_pool
from app.material import used_topics
from app.director import load_director
from app.face_check import router as face_check_router
from app import demo, llm, tonight, writers
from app.generate import DEMO_BRIDGES, FILTER_RETRIES, FILTER_TIMING, llm_stack, warm_up
from app.live import AnnouncedSim, BankOnlySafety, ButtonSource, WebSocketPlayer, git_sha, load_sessions
from app.log import SESSIONS, SessionLog, read_session
from app.pauses import Pauses
from app.predict import enabled as predict_enabled
from app.protocol import FaceBudget, FaceError, ProtocolError, check_pause, parse
from app.recording import Recorder
from app.rooms import REACTION, RealClock
from app.show import UniformSelector, run_show
from app.summary import end_summary

log = logging.getLogger(__name__)


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    demo.require_secret()
    if demo.enabled():
        demo.limits()
        writers.offered()  # a typo in these or JOKE_WRITERS stops the boot, not a visitor's show
        # load the voices now, or the first visitor waits for them
        urls = demo.writer_urls()
        stages[:] = [Stage(i, await asyncio.to_thread(load_voice), urls[i] if urls else None) for i in range(demo.at_once())]
        for stage in stages:
            await asyncio.to_thread(stage.voice.synthesize, "Ready.")
    yield


app = FastAPI(title="humor-me", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000").split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(face_check_router, dependencies=[Depends(demo.hide)])
news_lock = asyncio.Lock()  # visitors who arrive before the day's news is cached share one paid fetch
news_empty: tuple[float, dict] | None = None  # (when, result) of a fetch that found nothing, which is not cached on disk
NEWS_RETRY_S = 600  # so a bad day costs a fetch every 10 minutes at most, not one per page view (judgment call)
stages: list["Stage"] = []  # the demo's free ones
tts_engine = None  # loading Kokoro takes seconds, so the first show pays for it, not server start
sessions_dir = pathlib.Path(os.environ.get("SESSIONS_DIR") or SESSIONS)  # where this show's log goes
# Read-only earlier shows the director learns from on top of sessions_dir: the hosted demo starts from the laptop's.
seed_dir = pathlib.Path(os.environ["DIRECTOR_SEED_DIR"]) if os.environ.get("DIRECTOR_SEED_DIR") else None
reaction_config = REACTION
HEALTH_MIN = 0.99
AUDIO_WAIT_S = 15.0  # the operator may be answering the browser's microphone prompt
CHECKER_DOWN = "The robot can't check its jokes right now, so there is no show. Please try again later."
NEWS_FAILED = "Some of today's news could not be fetched."


class Stage(NamedTuple):
    """What one demo show has to itself, so shows running together do not slow each other down (D-151)."""
    number: int
    voice: object
    writer_url: str | None


def load_voice():
    from app.tts import KokoroTTS, SerialTTS

    return SerialTTS(KokoroTTS())


def get_tts():
    global tts_engine
    if tts_engine is None:
        tts_engine = load_voice()
    return tts_engine


def past_sessions() -> list[list[dict]]:
    """Every earlier show, for the director and the topics already used. With a seed (the demo) that is the seed plus the
    visitors' shows, without our own checks; one corrupt visitor log must not close the demo for everyone."""
    if seed_dir is None:
        return load_sessions(sessions_dir)
    hosted = load_sessions(sessions_dir, skip_corrupt=True)
    return load_sessions(seed_dir) + [rows for rows in hosted if not rows[0]["operator"].endswith("-test")]


def make_stack(room: str, writer: str | None = None, prompt: str | None = None):
    """(generator, safety, fallback, bridge lines). `JOKE_SOURCE=llm` brings the real model and filter; otherwise the
    bank alone, which needs no key or quota (and is what the tests run)."""
    if llm.setting("JOKE_SOURCE", "bank") == "llm":
        return llm_stack(room, writer, prompt)
    return BankGenerator(), BankOnlySafety(), None, None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def tonight_clients():
    """(client for the headline gists, client for the safety check): both the safety-check model (Claude Haiku, D-100)."""
    def one():
        return llm.from_env(FILTER_TIMING[0], role="safety_check", retries=FILTER_RETRIES, deadline_s=FILTER_TIMING[1])
    return one(), one()


def tonight_build() -> dict:
    """Today's fetch, from the cache when there is one. Blocking: call it off the event loop."""
    return tonight.load_or_build(lambda: tonight.build(tonight.http_get, *tonight_clients()), refresh=False)


def tonight_vet(payload: dict) -> "tonight.TonightContext | None":
    """The approved payload checked again against today's cached fetch and the safety check. Blocking."""
    _, safety_client = tonight_clients()
    cached = tonight.load_or_build(lambda: {"market": None, "gists": []})  # never fetches here: only today's own cache
    return tonight.make_context(payload, cached, safety_client)


def tonight_check_facts(facts: list[str]) -> list[dict]:
    """The safety verdict for each typed line, so the operator sees a rejection before the show. Blocking."""
    lines = [f for f in (tonight.clean_fact(x) for x in facts) if f][:tonight.MAX_TONIGHT_FACTS]
    try:
        _, client = tonight_clients()
    except Exception:  # no key or model: fail closed
        client = None
    verdicts = tonight.vet(lines, client)
    return [{"text": t, "ok": v.ok, "reason": v.reason} for t, v in verdicts.items()]


@app.get("/writers")
async def get_writers() -> dict:
    """The joke writers the operator can pick for the next show, and which are installed in Ollama (D-127)."""
    if demo.enabled():
        return demo.writer_listing()
    return await asyncio.to_thread(writers.listing)


async def _news(visitor: bool) -> dict:
    global news_empty
    if visitor and news_empty and time.monotonic() - news_empty[0] < NEWS_RETRY_S:
        return news_empty[1]
    result = await asyncio.to_thread(tonight_build)
    news_empty = None if result["market"] or result["gists"] else (time.monotonic(), result)
    return result


@app.get("/shows-left")
async def shows_left(x_demo_token: str | None = Header(None)) -> dict:
    """What the demo's Start button is about to use up; without a good token, the plain link's count. `free`: how many of the
    `at_once` shows could start right now."""
    if not demo.enabled():
        return {}
    label = demo.TRIAL if demo.token_refusal(x_demo_token) else x_demo_token.split(".")[0]
    return demo.shows_left(label, sessions_dir) | {"free": demo.free(), "at_once": demo.at_once()}


@app.get("/tonight")
async def get_tonight(refresh: bool = False, x_demo_token: str | None = Header(None)) -> dict:
    """Tonight's market line and gists for the pre-show panel (D-119). `enabled` false means the panel stays hidden."""
    visitor = demo.enabled()
    # a fetch costs money (Claude calls): only for a token holder, who cannot force a second one in a day
    if not tonight.enabled() or (visitor and demo.token_refusal(x_demo_token)):
        return {"enabled": False}
    refresh = refresh and not visitor
    try:
        if refresh:
            result = await asyncio.to_thread(
                tonight.load_or_build, lambda: tonight.build(tonight.http_get, *tonight_clients()), refresh=True)
        else:
            async with news_lock:
                result = await _news(visitor)
    except Exception as e:  # noqa: BLE001 - no key or a dead provider: the show runs without tonight's context
        log.warning("tonight fetch failed: %s", e)
        return {"enabled": True, "market": None, "gists": [],
                "errors": [NEWS_FAILED if visitor else f"{type(e).__name__}: {e}"[:200]]}
    errors = result["errors"]
    if visitor and errors:  # exception text, which may name internal URLs or paths
        log.warning("tonight fetch was partial: %s", errors)
        errors = [NEWS_FAILED]
    return {"enabled": True, "date": result["date"], "market": result["market"], "gists": result["gists"],
            "people": result.get("people", {}), "report": result["report"], "errors": errors}


@app.post("/tonight/check", dependencies=[Depends(demo.hide)])  # paid, and no show limit covers it: a visitor's line is checked at Start
async def check_tonight(body: dict) -> dict:
    facts = body.get("facts")
    if not tonight.enabled() or not isinstance(facts, list):
        return {"verdicts": []}
    return {"verdicts": await asyncio.to_thread(tonight_check_facts, [f for f in facts if isinstance(f, str)])}


async def _release(ws: WebSocket, live: types.SimpleNamespace, reason: str | None = None) -> None:
    """End the recording, once: later frames are dropped without comment, and the browser is told to stop its mic."""
    recorder, live.recorder = live.recorder, None
    if recorder is None:
        return
    live.late = True
    recorder.close()
    if reason:  # the browser's notice is transient; the server log keeps why a consented show went unrecorded
        log.warning("recording ended: %s", reason)
    with contextlib.suppress(Exception):
        await ws.send_json({"type": "record_stop", "reason": reason})


async def _open_recorder(ws: WebSocket, live: types.SimpleNamespace, log: SessionLog) -> dict:
    """The show waits for the first audio frame so `start_at` is known before `show_start` is written."""
    recorder = live.recorder = Recorder(log.path.with_suffix(".wav"))
    await ws.send_json({"type": "record"})
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(recorder.started.wait(), AUDIO_WAIT_S)
    if recorder.start_at is None:
        await _release(ws, live, recorder.reason or "no microphone audio arrived")
        return {"consent": True, "path": None, "start_at": None}
    return {"consent": True, "path": recorder.path.name, "start_at": recorder.start_at}


def _note_health(live: types.SimpleNamespace, msg: dict) -> None:
    """The browser's own accounting, diagnostics only (not in the session log). Capture below 99% means the microphone
    track skipped time (the file has silence there); capture time below 99% of wall time means frames are stuck in the
    browser or on the way, which the server's coverage check would also see."""
    live.health = msg
    if msg["elapsed_s"] > 0 and msg["produced_s"] / msg["elapsed_s"] < HEALTH_MIN:
        log.warning("microphone delivered %.1f s of audio in %.1f s of capture time (%.0f%%), %.0f ms filled with "
                    "silence, device rate %s Hz", msg["produced_s"], msg["elapsed_s"],
                    100 * msg["produced_s"] / msg["elapsed_s"], msg["gap_ms"], msg["rate"])
    if msg["wall_s"] > 0 and msg["elapsed_s"] / msg["wall_s"] < HEALTH_MIN:
        log.warning("capture time %.1f s in %.1f s of wall time (%.0f%%): audio is held up in the browser",
                    msg["elapsed_s"], msg["wall_s"], 100 * msg["elapsed_s"] / msg["wall_s"])


async def _audio_frame(ws: WebSocket, live: types.SimpleNamespace, data: bytes) -> None:
    recorder = live.recorder
    if recorder is None:
        if not live.late:  # a frame in flight when the recording ended is not an error
            await ws.send_json({"type": "error", "message": "audio refused: no recording was agreed for this show"})
        return
    try:
        await asyncio.to_thread(recorder.write, data)  # disk writes must not stall the show's clock
        if recorder.start_at is not None:
            recorder.started.set()  # here, not in the thread: asyncio.Event is not thread-safe
    except ValueError as e:
        await ws.send_json({"type": "error", "message": str(e)})
    except OSError as e:  # a full disk or a file locked by a sync tool must not end the show
        log.warning("recording stopped: %s", e)
        if live.recorder is recorder:
            await _release(ws, live, "the recording stopped: the disk refused the audio")


def _rows_of(live: types.SimpleNamespace) -> list[dict]:
    """The current show's log rows, [] when it never wrote a file. Blocking: call it off the event loop."""
    path = live.log.path if live.log is not None else None
    return read_session(path) if path is not None and path.exists() else []


def _ended(rows: list[dict]) -> bool:
    """A show can be rated once its log holds `show_end` (so also `show_start`): a rating row in a log with no
    `show_start` would make the next start's replay fail."""
    return any(r["event"] == "show_end" for r in rows)


def _cause(e: Exception) -> str:
    """What a failed save tells the browser. A visitor gets no detail, which may name a path on the server."""
    log.warning("save failed", exc_info=e)
    return "please try again" if demo.enabled() else str(e)


async def _rate(ws: WebSocket, live: types.SimpleNamespace, value: int) -> None:
    """Append the room's rating to the show that just ended. The file itself is asked, not a flag. A failure to read
    or write is an `error` that leaves the socket open, so the operator can retry or skip."""
    try:
        rows = await asyncio.to_thread(_rows_of, live)
        if not _ended(rows):
            refusal = "rating refused: no finished show to rate"
        elif any(r["event"] == "rating" for r in rows):
            refusal = "rating refused: this show was already rated"
        else:
            await asyncio.to_thread(live.log.write, "rating", value=value)
            await ws.send_json({"type": "rating_saved", "value": value})
            return
    except (ValueError, OSError) as e:
        refusal = f"couldn't save the rating: {_cause(e)}"
    await ws.send_json({"type": "error", "message": refusal})


async def _pause(ws: WebSocket, live: types.SimpleNamespace, kind: str) -> None:
    """Write the pause or resume row on the show's clock, so it lines up with `audio_start_at` and the recording. A show
    is running from just before `show_start` is written to the moment `run_show` returns or raises, so a pause during
    the microphone prompt or after `show_end` is refused. While paused the show holds: no line starts, and the reaction
    window and the hold stop their timers (`app.pauses`). Refusals carry `about: "pause"` so the browser undoes only
    its own pause."""
    try:
        check_pause(kind, running=live.running, paused=live.pauses.paused)
        now = live.clock.now()
        live.log.write(kind, **{"paused_at" if kind == "pause" else "resumed_at": now})
        (live.pauses.pause if kind == "pause" else live.pauses.resume)(now)  # after the write: a failed row changes nothing
        await ws.send_json({"type": "pause_state", "paused": kind == "pause"})
    except ProtocolError as e:
        await ws.send_json({"type": "error", "about": "pause", "message": str(e)})
    except OSError as e:
        await ws.send_json({"type": "error", "about": "pause", "message": f"{kind} not saved: {_cause(e)}"})


def _log_face(live: types.SimpleNamespace, msg: dict) -> None:
    """One cheap append, no reply: at ~10 a second an error message per row would only add noise."""
    if not live.running:
        return
    if not live.face_budget.take():
        if live.face_budget.dropped == 1:
            log.warning("face rows arriving faster than %g a second; dropping the excess", live.face_budget.rate)
        return
    try:
        live.log.write("face", **{k: v for k, v in msg.items() if k != "type"})
    except (ValueError, OSError):
        log.warning("face row dropped", exc_info=True)


def _view_setup(live: types.SimpleNamespace, msg: dict) -> bool:
    """`show_start.smile_readout`: the Lines switch at Start, or where it was flipped to before the log existed."""
    early, live.view_early = getattr(live, "view_early", None), None
    return msg["smile_readout"] if early is None else msg["face"]["requested"] and early


def _face_setup(live: types.SimpleNamespace, face: dict) -> dict:
    """The `show_start.face` field. A failure reported before the log existed (the camera opens at launch) goes in as
    `failed`; later ones are `face_status` rows."""
    early, live.face_early = live.face_early, None
    return {**face, **({"failed": early} if early else {})}


def _log_face_status(live: types.SimpleNamespace, msg: dict) -> None:
    if not live.running:
        live.face_early = msg["reason"] or msg["state"]
        return
    try:
        live.log.write("face_status", state=msg["state"], reason=msg["reason"])
    except (ValueError, OSError):
        log.warning("face_status row dropped", exc_info=True)


def _log_view(live: types.SimpleNamespace, msg: dict) -> None:
    if not live.running:
        # A flip while the show is still setting up (seconds after Start) must not be lost: show_start takes it.
        live.view_early = msg["lines"]
        return
    try:
        live.log.write("view", lines=msg["lines"])
    except (ValueError, OSError):
        log.warning("view row dropped", exc_info=True)


def _leave(stage: Stage | None) -> None:
    if stage:
        stages.append(stage)
    demo.release()


async def _show(ws: WebSocket, msg: dict, played: asyncio.Queue, live: types.SimpleNamespace, stage: Stage | None = None) -> None:
    seed = secrets.randbits(32)  # the director's seed, logged as policy.seed; selector and sim draw their own
    try:
        sessions, sha, tts = await asyncio.gather(asyncio.to_thread(past_sessions),
                                                  asyncio.to_thread(git_sha), asyncio.to_thread(lambda: stage.voice if stage else get_tts()))
        director = load_director(sessions, seed=seed)
        # Before the microphone and the log: a writer that cannot load stops the show here, not after show_start
        # with every bit on the bank.
        writer = prompt = pick_rule = None
        if writers.enabled():
            writer = writers.resolve(msg.get("writer"))  # ValueError: the show fails here with the reason
            prompt = writers.resolve_prompt(msg.get("prompt"))
            pick_rule = writers.resolve_pick(msg.get("distinct"))
            if not demo.enabled():  # a demo writer's GPU fits two, and Ollama drops an idle one for a third
                await asyncio.to_thread(writers.unload_others, writer)
        else:
            for field in ("writer", "prompt", "distinct"):
                if msg.get(field) is not None:
                    log.info("ignored %s %s: the joke writer is not a local model", field, msg[field])
        generator, safety, fallback, bridge_lines = make_stack(msg["room"], writer, prompt)
        if stage and stage.writer_url and getattr(generator, "client", None):
            generator.client.base_url = stage.writer_url
        if demo.enabled() and bridge_lines:
            bridge_lines = list(DEMO_BRIDGES)
        if demo.enabled() and (ping := getattr(safety, "ping", None)):
            try:
                await asyncio.to_thread(ping)
            except llm.LLMError as e:  # with the checker down every new line is rejected: a whole show of stock jokes
                log.warning("show refused: the safety check does not answer (%s)", e)
                await ws.send_json({"type": "error", "about": "start", "message": CHECKER_DOWN})
                return
        if material := getattr(generator, "material", None):
            material.set_history(used_topics(sessions))  # D-117: a topic no earlier show used
        if tonight.enabled() and msg.get("tonight") and (set_tonight := getattr(generator, "set_tonight", None)):
            try:  # D-119: a failed check means no tonight context, never a failed show
                if ctx := await asyncio.to_thread(tonight_vet, msg["tonight"]):
                    if demo.enabled():  # the laptop keeps the fixed headline bits its shows were tested with
                        ctx.spread(msg["bits"])
                    set_tonight(ctx)
                    if hasattr(safety, "allow_caps"):
                        safety.allow_caps = ctx.allow_caps
                        safety.allow_people = ctx.allow_people
                else:  # approved items that are not in today's fetch (a new day) or failed the second check
                    log.warning("tonight context dropped: nothing the operator approved survived the check at start")
            except Exception:  # noqa: BLE001
                log.warning("tonight context dropped: the check failed", exc_info=True)
        # no cached jokes for a visitor: they come from other writers, and the demo compares two
        pool = await asyncio.to_thread(build_pool, bridge_lines, [] if demo.enabled() else sessions)
        warm_s = await asyncio.to_thread(warm_up, generator)
        if warm_s is not None:
            log.info("writer %s loaded in %.1f s", generator.client.model, warm_s)
        # The operator sees which model writes tonight's lines; a stack with no local model shows its generator id.
        await ws.send_json({"type": "writer", "model": getattr(getattr(generator, "client", None), "model", None)
                            or generator.generator_id})
        clock = live.clock = RealClock()
        show_log = live.log = SessionLog(sessions_dir)
        audio = await _open_recorder(ws, live, show_log) if msg["consent"] else None
        if msg["room"] == "live":
            source = live.source = ButtonSource(ws.send_json, clock, live.pauses)
        else:
            source = AnnouncedSim(ws.send_json, msg["context"], secrets.randbits(32))
        live.running = True  # cleared with no await in between when run_show returns or raises, so a pause after show_end is refused
        try:
            async with asyncio.timeout(demo.MAX_SHOW_S if demo.enabled() else None):
                await run_show(director, msg["room"], msg["context"], generator=generator, safety=safety,
                               selector=UniformSelector(secrets.randbits(32)), tts=tts,
                               player=WebSocketPlayer(ws.send_json, ws.send_bytes, played), source=source,
                               clock=clock, log=show_log, pauses=live.pauses, explore_seed=seed, operator=msg["operator"],
                               audio=audio, git_sha=sha, config=reaction_config, fallback=fallback,
                               bridge_lines=bridge_lines, cached=pool.bits, cache_info=pool,
                               predict=predict_enabled(), pick_rule=pick_rule, audience=msg["audience"],
                               rate_lines=msg["rate_lines"], smile_readout=_view_setup(live, msg), show_learnt=msg["show_learnt"], face=_face_setup(live, msg["face"]),
                               n_bits=msg["bits"])
        finally:
            live.running = False
        status = "finished"
    except Exception as e:  # cancellation is not caught: a closed socket has nobody to tell
        log.exception("show failed")
        status = "aborted"
        with contextlib.suppress(Exception):
            # a visitor is not shown the exception, which may name internal URLs or paths
            await ws.send_json({"type": "error", "message": "The show stopped early. Please try again." if demo.enabled()
                                else f"show failed: {e}"})
    finally:
        live.source = None
        await _release(ws, live)
    try:
        rows = await asyncio.to_thread(_rows_of, live)
        ratable = _ended(rows)  # false when the show died before it wrote a log
    except (ValueError, OSError):
        rows, ratable = [], False
    with contextlib.suppress(Exception):
        await ws.send_json({"type": "show_end", "status": status, "ratable": ratable, **(end_summary(rows) if msg["show_learnt"] else {})})


@app.websocket("/ws")
async def session(ws: WebSocket) -> None:
    await ws.accept()
    played: asyncio.Queue = asyncio.Queue()
    live = types.SimpleNamespace(source=None, recorder=None, late=False, health=None, log=None,
                                 clock=None, pauses=Pauses(), running=False,
                                 face_budget=FaceBudget(), face_asked=False, face_early=None, view_early=None)  # late: audio was asked for and ended
    show = None
    try:
        while True:  # keeps running while the show does, so keys and "played" are heard
            frame = await ws.receive()
            if frame["type"] == "websocket.disconnect":
                break
            if frame.get("bytes") is not None:  # binary is only ever audio; every control message is a text frame
                await _audio_frame(ws, live, frame["bytes"])
                continue
            try:
                msg = parse(frame)
                if msg["type"] == "start" and show is not None and not show.done():
                    raise ProtocolError("a show is already running")
            except FaceError as e:
                live.face_budget.rejected += 1
                if live.face_budget.rejected == 1:
                    log.warning("face row rejected, further rejects this show are counted only: %s", e)
                continue
            except ProtocolError as e:
                await ws.send_json({"type": "error", "message": str(e)})
                continue
            if msg["type"] == "played":
                played.put_nowait(msg)
            elif msg["type"] == "audio_health":
                _note_health(live, msg)
            elif msg["type"] == "audio_start":
                if live.recorder is not None:
                    live.recorder.hint_start(msg["wall_ms"] / 1000)
            elif msg["type"] == "audio_failed":
                if live.recorder is not None and live.recorder.start_at is None:
                    live.recorder.abandon(msg["reason"])
                else:  # it failed after audio began: the file so far stays, the show goes on
                    await _release(ws, live, msg["reason"])
            elif msg["type"] in ("pause", "resume"):
                await _pause(ws, live, msg["type"])
            elif msg["type"] in ("face", "face_status") and demo.enabled() and not live.face_asked:
                continue  # a visitor who did not turn smile tracking on has nothing from the camera logged
            elif msg["type"] == "face":
                _log_face(live, msg)
            elif msg["type"] == "face_status":
                _log_face_status(live, msg)
            elif msg["type"] == "view":
                _log_view(live, msg)
            elif msg["type"] == "rating":
                await _rate(ws, live, msg["value"])
            elif msg["type"] == "bit_label":
                if live.source is None:
                    log.info("ignored bit rating %s: no live show", msg["key"])
                else:
                    live.source.press(msg["bit"], None, msg["key"])
            elif msg["type"] == "reaction":
                if live.source is None:
                    log.info("ignored press %s: no live show", msg["key"])
                else:
                    live.source.press(msg["bit"], msg["joke"], msg["key"])
            else:
                code = msg.pop("code", None)
                if demo.enabled():
                    if refusal := demo.claim(code, msg.get("writer"), msg.get("prompt"), logs=sessions_dir):
                        await ws.send_json({"type": "error", "about": "start", "message": refusal})
                        continue
                    msg = demo.override(msg, code)
                live.face_asked = msg["face"]["requested"]
                live.late = False
                live.log = None  # the previous show can no longer be rated
                live.clock, live.pauses = None, Pauses()
                live.face_budget = FaceBudget()  # per show, so a later show's flood still warns
                stage = None
                if demo.enabled() and stages:
                    stages.remove(stage := min(stages))  # the lowest number, whose GPU is the likeliest to be awake
                show = asyncio.create_task(_show(ws, msg, played, live, stage))
                if demo.enabled():  # a callback, not a finally in _show: a task cancelled before it starts has no body
                    show.add_done_callback(lambda _, stage=stage: _leave(stage))
    except WebSocketDisconnect:
        pass
    finally:
        if live.recorder is not None:
            live.recorder.close()
        if show is not None:
            show.cancel()  # run_show writes show_end: aborted on the way out
            await asyncio.gather(show, return_exceptions=True)
