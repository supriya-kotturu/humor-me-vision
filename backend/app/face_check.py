"""Exp 54's guided face check (D-146 addendum): the browser holds each cue for a few seconds, then POSTs the whole run once.
Time: `t`, `t0` and `t1` are epoch seconds (the browser's Date.now() / 1000), the same clock as the server's `at`.
Numbers only (invariant 2): every row goes through the show socket's `_face` check, and unknown keys are rejected everywhere,
so nothing image-like can ride along. A rejected body writes no file."""
import json
import math

from fastapi import APIRouter, HTTPException, Request

from app import log
from app.live import git_sha
from app.protocol import FaceError, _face

router = APIRouter()
CUES = ("neutral", "slight_smile", "big_smile", "laugh", "talking", "yawn", "annoyed", "bored", "look_away",
        "hand_over_mouth", "head_left", "head_right", "head_up", "head_down")
MAX_ROWS, MAX_CUES, MAX_BYTES = 6000, 64, 2_000_000
CHECK_KEYS = {"version", "hold_s", "drop_s", "rounds", "seed", "delegate"}
CUE_KEYS = {"cue", "round", "t0", "t1"}
checks_dir = log.FACE_CHECKS  # tests point this at a tmp folder


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _keys(where: str, obj, allowed: set, required: set | None = None) -> None:
    if not isinstance(obj, dict) or set(obj) - allowed or (required or allowed) - set(obj):
        raise ValueError(f"{where} must be an object with exactly {sorted(allowed)}")


def validate(body) -> tuple[dict, list[dict], list[dict]]:
    """(check, cues, rows) when the body is acceptable, else ValueError with a short message."""
    _keys("body", body, {"check", "cues", "rows"})
    check, cues, rows = body["check"], body["cues"], body["rows"]
    _keys("check", check, CHECK_KEYS)
    if check["version"] != 1 or not _int(check["version"]):
        raise ValueError("check.version must be 1")
    if not (_num(check["hold_s"]) and _num(check["drop_s"]) and 0 < check["drop_s"] < check["hold_s"]):
        raise ValueError("check.hold_s and check.drop_s must be positive numbers with drop_s < hold_s")
    if not (_int(check["rounds"]) and 1 <= check["rounds"] <= 5):
        raise ValueError("check.rounds must be an integer from 1 to 5")
    if not _int(check["seed"]) or check["delegate"] not in ("GPU", "CPU", None):
        raise ValueError("check.seed must be an integer and check.delegate GPU, CPU or null")
    if not isinstance(cues, list) or not isinstance(rows, list) or len(cues) > MAX_CUES or len(rows) > MAX_ROWS:
        raise ValueError(f"cues must be a list of at most {MAX_CUES} and rows a list of at most {MAX_ROWS}")
    for i, c in enumerate(cues):
        _keys(f"cues[{i}]", c, CUE_KEYS)
        if c["cue"] not in CUES:
            raise ValueError(f"cues[{i}].cue is not a known cue")
        if not (_int(c["round"]) and 1 <= c["round"] <= check["rounds"]):
            raise ValueError(f"cues[{i}].round must be an integer from 1 to {check['rounds']}")
        if not (_num(c["t0"]) and _num(c["t1"]) and 0 <= c["t0"] < c["t1"] <= log.FACE_T_MAX):
            raise ValueError(f"cues[{i}] needs finite t0 < t1 in epoch seconds")
    try:
        clean = [_face(r) for r in rows if isinstance(r, dict)]
    except FaceError as e:
        raise ValueError(f"row rejected: {e}") from e
    if len(clean) != len(rows):
        raise ValueError("every row must be a face object")
    return check, cues, clean


@router.post("/face-check")
async def post_face_check(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_BYTES:
        raise HTTPException(400, f"body over {MAX_BYTES} bytes")
    try:
        check, cues, rows = validate(json.loads(raw))
    except ValueError as e:  # includes bad JSON
        raise HTTPException(400, str(e)) from e
    out = log.SessionLog(checks_dir)
    out.write("check_start", check=check, git_sha=git_sha())
    for c in cues:
        out.write("cue", **c)
    for r in rows:
        out.write("face", **{k: v for k, v in r.items() if k != "type"})
    return {"id": out.session_id, "rows": len(rows), "cues": len(cues)}
