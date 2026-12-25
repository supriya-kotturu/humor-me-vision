"""Demo mode (DEMO_MODE=1): a public link that needs a signed token, a few shows at a time. No audio or video is recorded.
The show log keeps the line a visitor types for the news, and numbers from their face only if they turn smile tracking on.
Settings are read when used, so with DEMO_MODE unset none of this changes anything."""
import hashlib
import hmac
import logging
import os
import pathlib
import re
from time import time as now

from fastapi import HTTPException

from app import writers

LABELS = {"qwen3:4b-instruct": "Before training", "humor-qwen3-B": "Trained to be funnier",  # plain words for visitors
          "humor-qwen3-S2e1D2": "Trained on everyday topics, then to be funnier"}
MAX_SHOW_S = 900  # a paused or silent tab must not hold a slot for ever (judgment call, not measured)
TRIAL = "trial"  # the label of the token built into the public page
CLAIMS = "claims.txt"
SPENT = "This token has no shows left. If you're interested in the project or want to hire its creator, reach out for a new one."
FULL = "That's all the shows for today. If you're interested in the project or want to hire its creator, reach out."
MIN_SECRET_CHARS = 32  # anyone holding a token can guess a weak secret offline
LABEL = r"[a-z0-9-]{1,32}"
TOKEN = re.compile(rf"({LABEL})\.([0-9]{{1,12}})\.([0-9a-f]{{64}})")  # label, expiry (unix s, 0 = never), HMAC
log = logging.getLogger("uvicorn.error")  # nothing configures app.* loggers, so their info lines are never printed
_on_stage = 0  # shows running now


def enabled() -> bool:
    return os.environ.get("DEMO_MODE") == "1"


def _secret() -> str:
    """DEMO_SECRET, or "" when it is missing or too short to use."""
    secret = os.environ.get("DEMO_SECRET", "").strip()  # a pasted newline would refuse every token
    return secret if len(secret) >= MIN_SECRET_CHARS else ""


def require_secret() -> None:
    if enabled() and not _secret():
        raise RuntimeError(f"DEMO_MODE=1 needs a DEMO_SECRET of at least {MIN_SECRET_CHARS} characters")


def _sign(label: str, expires: str, secret: str) -> str:
    return hmac.new(secret.encode(), f"{label}.{expires}".encode(), hashlib.sha256).hexdigest()


def make_token(label: str, expires: int) -> str:
    if not re.fullmatch(LABEL, label):
        raise ValueError(f"the label must match {LABEL}")
    if not (secret := _secret()):
        raise ValueError(f"set DEMO_SECRET to at least {MIN_SECRET_CHARS} characters")
    return f"{label}.{expires}.{_sign(label, str(expires), secret)}"


def hide() -> None:
    """Router dependency: the route does not exist in demo mode."""
    if enabled():
        raise HTTPException(404)


def writer_listing() -> dict:
    """The picker for a visitor. Ollama is not asked what is installed: that would start the paid GPU on every page view."""
    models = writers.offered() if writers.enabled() else ()
    if len(models) < 2:  # nothing to choose
        return {"enabled": False, "default": None, "writers": []}
    return {"enabled": True, "default": writers.default(), **writers.prompt_fields(),
            "writers": [{"model": m, "label": LABELS.get(m, label), "installed": True}
                        for m, label in writers.CHOICES if m in models]}


def token_refusal(token: str | None) -> str | None:
    """None for a token we signed that has not expired, else why not."""
    secret, parts = _secret(), TOKEN.fullmatch(token or "")
    # the signature first: only a token we made is told that it expired
    if not (secret and parts and hmac.compare_digest(parts[3], _sign(parts[1], parts[2], secret))):
        return "That demo token is not right."
    if int(parts[2]) and now() > int(parts[2]):
        return "This demo token has expired. Ask for a new one."
    return None


def _label(token: str) -> str:
    return token.split(".")[0]


def limits() -> tuple[int, int, int]:
    """(shows a day on the plain link, shows a day in all, shows a token gets in its life). The second bounds the bill."""
    return tuple(int(os.environ.get(name) or default) for name, default in
                 (("FREE_SHOWS_PER_DAY", 15), ("SHOWS_PER_DAY", 15), ("SHOWS_PER_TOKEN", 20)))


def writer_urls() -> list[str]:
    return [url for url in os.environ.get("WRITER_URLS", "").split(",") if url]


def at_once() -> int:
    """How many shows can run together: one per writer in WRITER_URLS, or fewer when SHOWS_AT_ONCE says so. Two shows on one
    T4 write slowly enough to come near the 10 s cut-off, and three pass it (D-151)."""
    writers_up = len(writer_urls()) or 1
    return max(1, min(writers_up, int(os.environ.get("SHOWS_AT_ONCE") or writers_up)))


def free() -> int:
    return max(0, at_once() - _on_stage)


def shows_left(label: str, logs: pathlib.Path) -> dict:
    """{"today": shows this token label can still start in the last 24 hours' budget, "token": what is left of its life, or
    None for the plain link, "per_token": what a new one gets}. From claims.txt, where every start is counted, so a restart does not reset it."""
    claims = logs / CLAIMS
    rows = [line.split() for line in claims.read_text(encoding="utf-8").splitlines()] if claims.exists() else []
    rows = [row for row in rows if len(row) == 2]  # a line torn by a crash is no claim
    ever, today = [who for _, who in rows], [who for at, who in rows if float(at) > now() - 86400]
    free, per_day, per_token = limits()
    left = per_day - len(today)
    if label == TRIAL:
        return {"today": max(0, min(left, free - today.count(TRIAL))), "token": None, "per_token": per_token}
    return {"today": max(0, left), "token": max(0, per_token - ever.count(label)), "per_token": per_token}


def claim(token: str | None, writer: str | None = None, prompt: str | None = None,
          *, logs: pathlib.Path) -> str | None:
    """Takes a show slot and returns None, or returns why not. Not async, so nothing can run between the check
    and the claim."""
    global _on_stage
    if refusal := token_refusal(token):
        return refusal
    if writer and writer not in writers.offered():
        return "That joke writer is not on offer."
    if prompt and prompt not in writers.PROMPT_IDS:
        return "That writing style is not on offer."
    if not free():
        return "Every robot is on stage right now. Try again in a few minutes."
    left = shows_left(_label(token), logs)
    if left["token"] == 0:
        return SPENT
    if left["today"] == 0:
        return FULL
    # counted before anything paid: a visitor who leaves while the robot wakes has no show log but did start the GPU
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / CLAIMS).open("a", encoding="utf-8") as f:
        f.write(f"{now():.0f} {_label(token)}\n")
    _on_stage += 1
    log.info("demo show started for token %s", _label(token))
    return None


def release() -> None:
    global _on_stage
    _on_stage = max(0, _on_stage - 1)


def override(start: dict, token: str) -> dict:
    """What a visitor's browser is not trusted with: recording sound, the name in the log, and a sim room, which would
    collect no ratings. The rest is theirs to choose. The name is the token's label, which the limits count and
    which tells our own checks ("...-test") apart: those must not teach the robot (`main.past_sessions`)."""
    return {**start, "room": "live", "consent": False, "operator": _label(token)}
