"""Copy the session logs into a director seed for the public demo, without what is personal: face rows, the operator's
name, the pointer to the recording (no WAV is copied) and the typed tonight fact. Fails unless the director learns
exactly the same from the copy as from the source. Joke lines are copied as played.

    backend/.venv/Scripts/python scripts/export_seed.py OUT_DIR [--source data/sessions]
"""
import argparse
import json
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))

from app.director import load_director  # noqa: E402
from app.live import load_sessions  # noqa: E402
from app.log import SESSIONS  # noqa: E402

REMOVED = "[removed]"


def scrub(rows: list[dict]) -> list[dict]:
    # A prompt holds the fact inside the request's JSON, so it is matched as json.dumps wrote it.
    typed = [json.dumps(f)[1:-1] for r in rows if r["event"] == "tonight" for f in r["facts"]]
    out = []
    for row in rows:
        if row["event"] in ("face", "face_status"):
            continue
        row = dict(row)
        if row["event"] == "show_start":
            row.pop("face", None)
            row.update(operator="operator", audio={"consent": False, "path": None})
        elif row["event"] == "tonight":
            row["facts"] = [REMOVED] * len(row["facts"])
        elif row["event"] == "candidates":
            for fact in typed:
                row["prompt"] = row["prompt"].replace(fact, REMOVED)
        out.append(row)
    return out


def export(source: pathlib.Path, out: pathlib.Path) -> int:
    """The number of shows written. Raises SystemExit when `out` is inside `source` or the director would differ."""
    out.mkdir(parents=True, exist_ok=True)
    if any(p.samefile(source) for p in (out.resolve(), *out.resolve().parents)):
        raise SystemExit("refusing to write into the source folder")
    sessions = load_sessions(source)
    for rows in sessions:
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in scrub(rows))
        (out / f"{rows[0]['session']}.jsonl").write_bytes(text.encode("utf-8"))
    before, after = (load_director(s, seed=0).inner for s in (sessions, load_sessions(out)))
    if not (np.array_equal(before.A, after.A) and np.array_equal(before.b, after.b)):
        raise SystemExit("the export teaches the director something else; do not use it (is OUT_DIR empty?)")
    return len(sessions)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=pathlib.Path)
    ap.add_argument("--source", type=pathlib.Path, default=SESSIONS)
    args = ap.parse_args(argv)
    print(f"{export(args.source, args.out)} shows written to {args.out}; director parameters identical")


if __name__ == "__main__":
    main()
