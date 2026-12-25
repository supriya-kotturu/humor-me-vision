"""The live joke writers on Modal: Ollama on a T4 for each show that can run at once (three), scaled to zero between
shows. JOKE_WRITERS on the backend picks which of them a show may use.

From the repo root in PowerShell (Git Bash rewrites /gguf/), once (the weights are not in this repo):

    pip install modal
    modal setup
    modal volume create humor-writer-models
    modal volume put humor-writer-models ../humor-me/data/dpo/train/gguf/humor-qwen3-B-Q4_K_M.gguf /gguf/
    modal volume put humor-writer-models ../humor-me/data/dpo/train/gguf/Modelfile.B /gguf/
    modal volume put humor-writer-models ../humor-me/data/dpo/train/gguf/humor-qwen3-S2e1D2-Q4_K_M.gguf /gguf/
    modal volume put humor-writer-models ../humor-me/data/dpo/train/gguf/Modelfile.S2e1D2 /gguf/
    modal run deploy/modal_writer.py::create
    modal deploy deploy/modal_writer.py

Deploy this before the backend, which looks up the three URLs as it deploys. Then make an access token (it works only
once allowed into the environment) and set, on the backend:

    modal workspace proxy-tokens create --name humor-me-backend
    modal workspace proxy-tokens allow <token id> main

`OLLAMA_URL=<the first deployed URL>/v1` and `OLLAMA_API_KEY=<token id>.<token secret>`.
"""
import pathlib
import subprocess
import time

import modal

OLLAMA_VERSION = "0.40.25"  # the laptop's, so the writer runs as it was measured
BASE = "qwen3:4b-instruct"
TRAINED = ("humor-qwen3-B", "humor-qwen3-S2e1D2")
PORT = 11434
# Through Modal's proxy an abandoned request is cancelled only after about 2 minutes, so one endless reply (5,000+
# tokens) held a slot and every bit behind it timed out. Real replies are at most 315 tokens (n=220); 400 take about 9.5 s on a T4.
MAX_REPLY_TOKENS = 400

app = modal.App("humor-me-writer")
volume = modal.Volume.from_name("humor-writer-models", create_if_missing=True)
image = (
    modal.Image.debian_slim()
    .apt_install("curl", "zstd")
    .run_commands(f"curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION={OLLAMA_VERSION} sh")
    .env({
        "OLLAMA_HOST": f"0.0.0.0:{PORT}",
        "OLLAMA_MODELS": "/models/ollama",
        "OLLAMA_CONTEXT_LENGTH": "8192",  # warm_up refuses any other
        "OLLAMA_NUM_PARALLEL": "3",  # a bit is 3 calls at once (D-110)
        "OLLAMA_KEEP_ALIVE": "-1",
        # Ollama picks its CUDA 13 build, which on a T4 took 73 s to load and stalled 10 to 56 s on some prompts (it looks
        # like GPU code compiled on first use). With this one the cold start went from 142 s to 28 s or less.
        "OLLAMA_LLM_LIBRARY": "cuda_v12",
    })
)


# One container, so the 3 calls of a bit and the /api/ps check all reach the same loaded model. Inputs above
# NUM_PARALLEL: two bits can be in flight (D-115), plus status calls; Ollama queues what it cannot run.
# One function per show rather than one with three containers: Modal would spread a show's calls over the containers.
WRITER = dict(image=image, gpu="T4", volumes={"/models": volume}, max_containers=1, scaledown_window=300)


@app.function(**WRITER)
@modal.concurrent(max_inputs=10)
@modal.web_server(PORT, startup_timeout=60, requires_proxy_auth=True)
def serve():
    subprocess.Popen(["ollama", "serve"])


@app.function(**WRITER)
@modal.concurrent(max_inputs=10)
@modal.web_server(PORT, startup_timeout=60, requires_proxy_auth=True)
def serve_2():
    subprocess.Popen(["ollama", "serve"])


@app.function(**WRITER)
@modal.concurrent(max_inputs=10)
@modal.web_server(PORT, startup_timeout=60, requires_proxy_auth=True)
def serve_3():
    subprocess.Popen(["ollama", "serve"])


@app.function(image=image, volumes={"/models": volume}, timeout=1800)
def create():
    server = subprocess.Popen(["ollama", "serve"])
    for _ in range(60):
        if subprocess.run(["ollama", "list"], capture_output=True).returncode == 0:
            break
        time.sleep(1)
    subprocess.run(["ollama", "pull", BASE], check=True)
    gguf = pathlib.Path("/models/gguf")
    sources = {BASE: f"FROM {BASE}"} | {m: (gguf / f"Modelfile.{m.rsplit('-', 1)[1]}").read_text() for m in TRAINED}
    for model, source in sources.items():
        (gguf / "Modelfile").write_text(f"{source}\nPARAMETER num_predict {MAX_REPLY_TOKENS}\n")
        # cwd: Ollama 0.40 resolves the Modelfile's `FROM ./` against the current folder
        subprocess.run(["ollama", "create", model, "-f", "Modelfile"], cwd=gguf, check=True)
    server.terminate()
    server.wait()
    volume.commit()
