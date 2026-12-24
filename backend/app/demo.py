"""Demo mode (DEMO_MODE=1): a public link behind an access code, one show at a time, nothing recorded about the visitor.
Settings are read when used, so with DEMO_MODE unset none of this changes anything."""
import os
import secrets

from fastapi import HTTPException

BITS = 3
MAX_SHOW_S = 900  # a paused or silent tab must not hold the one slot for ever (judgment call, not measured)
_on_stage = False


def enabled() -> bool:
    return os.environ.get("DEMO_MODE") == "1"


def require_code() -> None:
    if enabled() and not os.environ.get("DEMO_CODE", "").strip():
        raise RuntimeError("DEMO_MODE=1 needs DEMO_CODE")


def hide() -> None:
    """Router dependency: the route does not exist in demo mode."""
    if enabled():
        raise HTTPException(404)


def claim(code: str | None) -> str | None:
    """Takes the one show slot and returns None, or returns why not. Not async, so nothing can run between the check
    and the claim."""
    global _on_stage
    expected = os.environ.get("DEMO_CODE", "")
    # bytes: compare_digest refuses non-ASCII str. surrogatepass: JSON may carry a lone surrogate.
    given, wanted = ((s or "").encode("utf-8", "surrogatepass") for s in (code, expected))
    if not expected or not secrets.compare_digest(given, wanted):
        return "That access code is not right."
    if _on_stage:
        return "The robot is on stage. Try again in a few minutes."
    _on_stage = True
    return None


def release() -> None:
    global _on_stage
    _on_stage = False


def override(start: dict) -> dict:
    """What a visitor's browser asked for is not trusted: no recording, camera, news or writer choice, and no sim room,
    which would skip the slur list a live room cannot start without."""
    return {**start, "room": "live", "consent": False, "face": {"requested": False, "delegate": None}, "operator": "visitor",
            "tonight": None, "writer": None, "prompt": None, "distinct": None}
