"""Client-to-server websocket messages, validated before anything else sees them (backend/README.md lists both ways)."""
import json
import math
import time

from app.log import FACE_GEO, FACE_T_MAX, KEY_LEVELS
from app.tonight import MAX_FACT_CHARS, MAX_GIST_CHARS, MAX_GISTS, MAX_TONIGHT_FACTS
from sim.env import AGES, ENERGIES, VENUES

MAX_BITS = 8  # a full show, and the default


class ProtocolError(ValueError):
    pass


class FaceError(ProtocolError):
    """A bad face row. Kept apart because at 10 a second one error reply per row would flood the browser."""


def _int(msg: dict, field: str) -> int:
    value = msg.get(field)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ProtocolError(f"{field} must be a non-negative integer")
    return value


FACE_FIELDS = {"type", "t", "smile", "squint", "jaw", "present"}
# D-146: optional, so rows from before the widening still parse.
FACE_SCORES_V2 = ("brow_down", "frown", "press", "blink", "gaze_away")
FACE_ANGLES_V2 = ("yaw", "pitch")
FACE_OPTIONAL = set(FACE_SCORES_V2) | set(FACE_ANGLES_V2) | set(FACE_GEO)


def _face(msg: dict) -> dict:
    """D-145: numbers only. The exact field set is the guard against an image or any free text riding along."""
    if not FACE_FIELDS <= set(msg) <= FACE_FIELDS | FACE_OPTIONAL:
        raise FaceError(f"face takes {sorted(FACE_FIELDS - {'type'})} and optionally {sorted(FACE_OPTIONAL)}")
    if not isinstance(msg["present"], bool):
        raise FaceError("present must be a boolean")
    out = {"type": "face", "present": msg["present"]}
    bounds = [("t", 0, FACE_T_MAX), ("smile", 0, 1.0), ("squint", 0, 1.0), ("jaw", 0, 1.0)]
    bounds += [(f, 0, 1.0) for f in FACE_SCORES_V2] + [(f, -90.0, 90.0) for f in FACE_ANGLES_V2]
    bounds += [(f, *FACE_GEO[f]) for f in FACE_GEO]
    for field, low, top in bounds:
        if field not in msg:
            continue
        value = msg[field]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= top:
            raise FaceError(f"{field} must be a finite number from {low:g} to {top:g}")
        out[field] = float(value)
    if not out["present"] and any(out[k] for k in out if k not in ("type", "t", "present")):
        raise FaceError("face features must be 0 when no face is present")
    return out


class FaceBudget:
    """Token bucket for face rows: 20 a second steady (twice the browser's 10 Hz), with room for 50 at once so the
    backlog after an event-loop stall is kept rather than dropped. Only a client sending far too fast loses rows."""

    def __init__(self, rate: float = 20.0, burst: float = 50.0, clock=time.monotonic):
        self.rate, self.burst, self.clock = rate, burst, clock
        self.tokens, self.last, self.dropped, self.rejected = burst, clock(), 0, 0

    def take(self) -> bool:
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
        self.last = now
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        self.dropped += 1
        return False


def _texts(value, field: str, most: int, longest: int) -> list[str]:
    if not isinstance(value, list) or len(value) > most or not all(isinstance(t, str) and len(t) <= longest for t in value):
        raise ProtocolError(f"tonight.{field} must be a list of at most {most} strings of at most {longest} characters")
    return [t.strip() for t in value if t.strip()]


def parse_tonight(raw) -> dict | None:
    """The operator's approved context ({facts, market, gists}), or None when the message carries none. Shape only: the
    server checks the content (app.tonight.make_context)."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ProtocolError("tonight must be an object")
    market = raw.get("market")
    if market is not None and not (isinstance(market, str) and len(market) <= 160):
        raise ProtocolError("tonight.market must be a string of at most 160 characters or null")
    return {"facts": _texts(raw.get("facts", []), "facts", MAX_TONIGHT_FACTS, MAX_FACT_CHARS), "market": market,
            "gists": _texts(raw.get("gists", []), "gists", MAX_GISTS, MAX_GIST_CHARS)}


def check_pause(kind: str, *, running: bool, paused: bool) -> None:
    """Order rules for `pause` and `resume`, given the session's state. Raises ProtocolError; the show goes on."""
    if not running:
        raise ProtocolError(f"{kind} refused: no show is running")
    if kind == "pause" and paused:
        raise ProtocolError("pause refused: the show is already paused")
    if kind == "resume" and not paused:
        raise ProtocolError("resume refused: the show is not paused")


def parse(frame: dict) -> dict:
    """The ASGI websocket frame in, a checked message out. Raises ProtocolError; the connection stays open."""
    text = frame.get("text")
    if text is None:
        raise ProtocolError("expected a text frame")
    try:
        msg = json.loads(text)
    except ValueError:
        raise ProtocolError("not valid JSON") from None
    if not isinstance(msg, dict):
        raise ProtocolError("message must be a JSON object")
    kind = msg.get("type")
    if kind == "played":
        return {"type": kind}
    if kind in ("pause", "resume"):  # order is checked by `check_pause`: it needs the show's state
        return {"type": kind}
    if kind == "audio_health":
        health = {}
        for field in ("produced_s", "elapsed_s", "gap_ms", "wall_s", "rate"):
            value = msg.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1e9:
                raise ProtocolError(f"{field} must be a non-negative number")
            health[field] = value
        return {"type": kind, **health}
    if kind == "audio_start":  # when the first sample was captured, by the capture clock (epoch ms)
        wall_ms = msg.get("wall_ms")
        if isinstance(wall_ms, bool) or not isinstance(wall_ms, (int, float)) or not 0 < wall_ms < 1e14:
            raise ProtocolError("wall_ms must be a positive number")
        return {"type": kind, "wall_ms": wall_ms}
    if kind == "audio_failed":
        reason = msg.get("reason")
        return {"type": kind, "reason": reason[:200] if isinstance(reason, str) and reason.strip() else None}
    if kind == "reaction":
        key = msg.get("key")
        if not isinstance(key, str) or key not in KEY_LEVELS:
            raise ProtocolError(f"key must be one of {tuple(KEY_LEVELS)}")
        return {"type": kind, "bit": _int(msg, "bit"), "joke": _int(msg, "joke"), "key": key}
    if kind == "bit_label":  # D-136: the whole-bit rating, the same keys as a line's reaction
        key = msg.get("key")
        if not isinstance(key, str) or key not in KEY_LEVELS:
            raise ProtocolError(f"key must be one of {tuple(KEY_LEVELS)}")
        return {"type": kind, "bit": _int(msg, "bit"), "key": key}
    if kind == "face":
        return _face(msg)
    if kind == "face_status":  # D-145: why capture failed or stopped, after `start`, so it cannot ride the start message
        reason = msg.get("reason")
        if msg.get("state") not in ("failed", "stopped"):
            raise ProtocolError("state must be 'failed' or 'stopped'")
        return {"type": kind, "state": msg["state"], "reason": reason[:200] if isinstance(reason, str) and reason.strip() else None}
    if kind == "view":  # D-145: whether the operator can see the lines, and so their smile score; logged when it flips
        if set(msg) != {"type", "lines"} or not isinstance(msg["lines"], bool):
            raise ProtocolError("view takes exactly lines: true or false")
        return {"type": kind, "lines": msg["lines"]}
    if kind == "rating":
        value = msg.get("value")
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 5:
            raise ProtocolError("value must be an integer from 1 to 5")
        return {"type": kind, "value": value}
    if kind == "start":
        context = msg.get("context")
        if not isinstance(context, dict):
            raise ProtocolError("context must be an object")
        for field, allowed in (("venue", VENUES), ("energy", ENERGIES), ("age", AGES)):
            if context.get(field) not in allowed:
                raise ProtocolError(f"context.{field} must be one of {allowed}")
        if msg.get("room") not in ("sim", "live"):
            raise ProtocolError("room must be 'sim' or 'live'")
        operator = msg.get("operator")
        if not isinstance(operator, str) or not operator.strip():
            raise ProtocolError("operator must be a non-empty string")
        consent = msg.get("consent", False)
        if not isinstance(consent, bool):
            raise ProtocolError("consent must be true or false")
        writer = msg.get("writer")
        if writer is not None and not (isinstance(writer, str) and 0 < len(writer) <= 64):
            raise ProtocolError("writer must be a non-empty string of at most 64 characters")
        prompt, pick = msg.get("prompt"), msg.get("distinct")
        if prompt is not None and not (isinstance(prompt, str) and 0 < len(prompt) <= 32):
            raise ProtocolError("prompt must be a non-empty string of at most 32 characters")
        if pick is not None and not isinstance(pick, bool):
            raise ProtocolError("distinct must be true or false")
        audience = msg.get("audience", "self")
        if audience not in ("self", "room"):
            raise ProtocolError("audience must be 'self' or 'room'")
        rate_lines, face = msg.get("rate_lines", True), msg.get("face", False)
        if not isinstance(rate_lines, bool):
            raise ProtocolError("rate_lines must be true or false")
        if not isinstance(face, bool):
            raise ProtocolError("face must be true or false")
        smile_readout = msg.get("smile_readout", False)
        if not isinstance(smile_readout, bool):
            raise ProtocolError("smile_readout must be true or false")
        show_learnt = msg.get("show_learnt", False)
        if not isinstance(show_learnt, bool):
            raise ProtocolError("show_learnt must be true or false")
        bits = msg.get("bits", MAX_BITS)
        if not isinstance(bits, int) or isinstance(bits, bool) or not 1 <= bits <= MAX_BITS:
            raise ProtocolError(f"bits must be an integer from 1 to {MAX_BITS}")
        delegate = msg.get("face_delegate", "CPU")
        if delegate not in ("CPU", "GPU"):
            raise ProtocolError("face_delegate must be 'CPU' or 'GPU'")
        code = msg.get("code")  # demo mode's token. A junk one is dropped, so it is refused as a wrong token
        return {"type": kind, **({"code": code} if isinstance(code, str) else {}), "context": {f: context[f] for f in ("venue", "energy", "age")}, "room": msg["room"],
                "operator": operator, "audience": audience, "bits": bits, "consent": consent, "rate_lines": rate_lines,
                "smile_readout": smile_readout, "show_learnt": show_learnt,
                "face": {"requested": face, "delegate": delegate if face else None}, **({} if writer is None else {"writer": writer}),
                **({} if prompt is None else {"prompt": prompt}), **({} if pick is None else {"distinct": pick}),
                **({} if (tonight := parse_tonight(msg.get("tonight"))) is None else {"tonight": tonight})}
    raise ProtocolError(f"unknown message type {kind!r}")
