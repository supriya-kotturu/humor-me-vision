"""The public demo's backend on Modal: the root Dockerfile's image on CPU, scaled to zero between visitors.

From the repo root of a clean checkout (the working tree of backend/, sim/ and scripts/ is what gets uploaded), in
PowerShell (Git Bash rewrites `/seed` into a Windows path). Once:

    modal setup
    modal volume create humor-demo-data
    backend/.venv/Scripts/python scripts/export_seed.py ../seed --source <the live shows' data/sessions>
    modal volume put humor-demo-data ../seed /seed
    modal volume put humor-demo-data <path to blocklist.local.txt> /blocklist.local.txt
    modal secret create humor-demo DEMO_SECRET=... ANTHROPIC_API_KEY=... OLLAMA_URL=<writer URL>/v1 OLLAMA_API_KEY=... ALLOWED_ORIGINS=https://<the screen>

Then, and after every change:

    modal deploy deploy/modal_backend.py
"""
import pathlib
import subprocess

import modal

ROOT = pathlib.Path(__file__).resolve().parents[1]
PORT = 8000
# For the show log, since the image has no .git. This file is imported again inside the container, which has none either.
GIT_SHA = (subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
           if modal.is_local() else "")

app = modal.App("humor-me-demo")
volume = modal.Volume.from_name("humor-demo-data", create_if_missing=True)
image = modal.Image.from_dockerfile(
    ROOT / "Dockerfile",
    context_dir=ROOT,
    # named, so a missing file stops the deploy; found automatically, its absence would upload .env and the slur list
    ignore=modal.FilePatternMatcher.from_file(ROOT / ".dockerignore"),
).env({
    "GIT_SHA": GIT_SHA,
    "DEMO_MODE": "1",
    "JOKE_SOURCE": "llm",
    "JOKE_WRITER_PROVIDER": "ollama",
    "JOKE_WRITERS": "qwen3:4b-instruct,humor-qwen3-B,humor-qwen3-S2e1D2",  # the ones deploy/modal_writer.py installs
    "JOKE_WRITER_MODEL": "humor-qwen3-B",  # the laptop's default
    "MATERIAL": "everyday",  # a fresh everyday topic for each bit; without one the writer keeps returning to toasters
    "DISTINCT_PICK": "1",
    "SAFETY_CHECK_PROVIDER": "anthropic",
    "SAFETY_CHECK_MODEL": "claude-haiku-5-5",
    "SAFETY_CHECK_THINKING": "off",
    "TONIGHT": "1",
    "TONIGHT_DIR": "/data/tonight",  # else every cold start pays for the day's news again
    "SESSIONS_DIR": "/data/sessions",  # Modal commits the volume in the background and once more when the container stops
    "DIRECTOR_SEED_DIR": "/data/seed",
    "BLOCKLIST_LOCAL": "/data/blocklist.local.txt",
})


# One container, because the one-show slot lives in the process; concurrent inputs, so a second visitor reaches it and
# is told the robot is busy. A websocket is one input: the timeout covers writer warm-up (300 s), the longest show
# (demo.MAX_SHOW_S) and the rating. cpu, memory and scaledown_window are judgment calls, not measured.
@app.function(image=image, volumes={"/data": volume}, secrets=[modal.Secret.from_name("humor-demo")], cpu=2.0,
              memory=3072, max_containers=1, scaledown_window=300, timeout=1800)
@modal.concurrent(max_inputs=100)
@modal.web_server(PORT, startup_timeout=180)  # the port opens only after the voice has loaded
def serve():
    # the Dockerfile's command, as a process of its own so uvicorn's logging (which names each token's label) is kept.
    # No compression: Modal's proxy passes on the browser's offer to compress, then drops the socket at the first message.
    subprocess.Popen(["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", str(PORT), "--workers", "1",
                      "--ws-per-message-deflate", "false"],
                     cwd="/srv/backend")
