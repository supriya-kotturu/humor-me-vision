"""Demo mode (DEMO_MODE=1): a public link that needs a signed token, one show at a time. No audio or video is recorded.
The show log keeps the line a visitor types for the news, and numbers from their face only if they turn smile tracking on.
Settings are read when used, so with DEMO_MODE unset none of this changes anything."""
import hashlib
import hmac
import logging
import os
import re
from time import time as now

from fastapi import HTTPException

from app import writers

BITS = 3
LABELS = {"qwen3:4b-instruct": "Before training", "humor-qwen3-B": "Trained to be funnier",  # plain words for visitors
          "humor-qwen3-S2e1D2": "Trained on everyday topics"}
MAX_SHOW_S = 900  # a paused or silent tab must not hold the one slot for ever (judgment call, not measured)
MIN_SECRET_CHARS = 32  # anyone holding a token can guess a weak secret offline
LABEL = r"[a-z0-9-]{1,32}"
TOKEN = re.compile(rf"({LABEL})\.([0-9]{{1,12}})\.([0-9a-f]{{64}})")  # label, expiry (unix s, 0 = never), HMAC
log = logging.getLogger("uvicorn.error")  # nothing configures app.* loggers, so their info lines are never printed
_on_stage = False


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


def claim(token: str | None, writer: str | None = None, prompt: str | None = None) -> str | None:
    """Takes the one show slot and returns None, or returns why not. Not async, so nothing can run between the check
    and the claim."""
    global _on_stage
    if refusal := token_refusal(token):
        return refusal
    if writer and writer not in writers.offered():
        return "That joke writer is not on offer."
    if prompt and prompt not in writers.PROMPT_IDS:
        return "That writing style is not on offer."
    if _on_stage:
        return "The robot is on stage. Try again in a few minutes."
    _on_stage = True
    log.info("demo show started for token %s", token.split(".")[0])
    return None


def release() -> None:
    global _on_stage
    _on_stage = False


def override(start: dict) -> dict:
    """What a visitor's browser is not trusted with: no recording, and no sim room, which would skip the slur list a
    live room cannot start without. News, writing style and smile tracking are theirs to choose."""
    return {**start, "room": "live", "consent": False, "operator": "visitor"}
