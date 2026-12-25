"""Make a token for the public demo, signed with DEMO_SECRET from the environment (the server needs the same one).
Changing the secret cancels every token.

    backend/.venv/Scripts/python scripts/demo_token.py prof-1 [--days 7 | --never] [--url https://...]
"""
import argparse
import datetime
import pathlib
import sys
from time import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))

from app import demo  # noqa: E402


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("label", help="who it is for; it appears in server logs, so use e.g. prof-1, not a person's name. "
                    "Shows are counted per label, so a new token for someone who used theirs up needs a new label")
    life = ap.add_mutually_exclusive_group()
    life.add_argument("--days", type=float, help="lifetime (default 7)")
    life.add_argument("--never", action="store_true", help="no expiry")
    ap.add_argument("--url", help="the demo's address, to print a full link")
    args = ap.parse_args(argv)
    days = 7 if args.days is None else args.days
    if not args.never and not days > 0:
        ap.error("--days must be above 0")
    expires = 0 if args.never else int(time() + days * 86400)
    try:
        token = demo.make_token(args.label, expires)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    when = datetime.datetime.fromtimestamp(expires).astimezone().strftime("%Y-%m-%d %H:%M %Z") if expires else "never"
    print(token)
    print(f"expires: {when}")
    if args.url:
        print(f"{args.url.rstrip('/')}/#code={token}")


if __name__ == "__main__":
    main()
