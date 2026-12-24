"""The step 0 numbers of the deploy, run on the deployed backend or here with the same environment variables.

Usage:
    python scripts/deploy_probe.py writer [--bits 10]
    python scripts/deploy_probe.py voice
"""
import argparse
import os
import pathlib
import sys
import time

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))

from app import generate, writers  # noqa: E402
from app.bank import load_bank  # noqa: E402
from app.tts import KokoroTTS, wav_seconds  # noqa: E402

CONTEXT = {"venue": "bar", "energy": "normal", "age": "mixed"}


def spread(values: list[float]) -> str:
    return f"median {np.median(values):.2f}, p95 {np.percentile(values, 95):.2f}, max {max(values):.2f}"


def writer(bits: int) -> None:
    if os.environ.get("JOKE_WRITER_PROVIDER") != "ollama":
        raise SystemExit("set JOKE_WRITER_PROVIDER=ollama: this probe times the Ollama writer")
    generator = generate.ThreadGenerator(generate.writer_client(writers.default()))
    cold = generate.warm_up(generator)
    print(f"first request {cold:.1f} s  (gate: cold start under 120 s; cold only if the writer had scaled to zero)")
    modes, took, lost = list(generate.MODES), [], 0
    for bit in range(bits):
        start = time.monotonic()
        try:
            generator.generate(modes[bit % len(modes)], bit, 0, CONTEXT)
        except generate.GenerationError as e:
            lost += 1
            print(f"bit {bit} lost: {e}")
        took.append(time.monotonic() - start)
    print(f"whole bit, s (n={bits}): {spread(took)}  (gate: p95 under 10 s, hard deadline 12 s)")
    print(f"bits lost: {lost}/{bits}")


def voice() -> None:
    lines = [bit["jokes"][joke]["text"] for bits in load_bank().values() for bit, joke in ((bits[0], 0), (bits[1], -1))]
    tts = KokoroTTS()
    tts.synthesize("Testing, testing.")  # the first render loads the voice
    ratios = []
    for line in lines:
        start = time.perf_counter()
        wav = tts.synthesize(line)
        ratios.append((time.perf_counter() - start) / wav_seconds(wav))
    print(f"render time / audio time (n={len(ratios)}): {spread(ratios)}  (gate: p95 under 0.7)")
    if sys.platform == "linux":
        import resource

        peak_gb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024**2  # Linux reports KiB
        print(f"peak RSS of this process {peak_gb:.2f} GB  (gate: whole backend under 3 GB)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("writer").add_argument("--bits", type=int, default=10)
    sub.add_parser("voice")
    args = ap.parse_args()
    writer(args.bits) if args.what == "writer" else voice()


if __name__ == "__main__":
    main()
