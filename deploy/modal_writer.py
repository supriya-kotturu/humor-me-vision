"""The live joke writer on Modal: Ollama with humor-qwen3-B on one T4, scaled to zero between shows.

From the repo root, once (the weights are not in this repo):

    pip install modal && modal setup
    modal volume create humor-writer-models
    modal volume put humor-writer-models ../humor-me/data/dpo/train/gguf/humor-qwen3-B-Q4_K_M.gguf /gguf/
    modal volume put humor-writer-models ../humor-me/data/dpo/train/gguf/Modelfile.B /gguf/
    modal run deploy/modal_writer.py::create
    modal deploy deploy/modal_writer.py

Then create a proxy auth token in the Modal dashboard and set, on the backend:
`OLLAMA_URL=<the deployed URL>/v1` and `OLLAMA_API_KEY=<token id>.<token secret>`.
"""
import subprocess
import time

import modal

OLLAMA_VERSION = "0.40.25"  # the laptop's, so the writer runs as it was measured
MODEL = "humor-qwen3-B"
PORT = 11434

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
    })
)


# One container, so the 3 calls of a bit and the /api/ps check all reach the same loaded model. Inputs above
# NUM_PARALLEL: two bits can be in flight (D-115), plus status calls; Ollama queues what it cannot run.
@app.function(image=image, gpu="T4", volumes={"/models": volume}, max_containers=1, scaledown_window=300)
@modal.concurrent(max_inputs=10)
@modal.web_server(PORT, startup_timeout=60, requires_proxy_auth=True)
def serve():
    subprocess.Popen(["ollama", "serve"])


@app.function(image=image, volumes={"/models": volume}, timeout=1800)
def create():
    server = subprocess.Popen(["ollama", "serve"])
    for _ in range(60):
        if subprocess.run(["ollama", "list"], capture_output=True).returncode == 0:
            break
        time.sleep(1)
    # cwd: Ollama 0.40 resolves the Modelfile's `FROM ./` against the current folder
    subprocess.run(["ollama", "create", MODEL, "-f", "Modelfile.B"], cwd="/models/gguf", check=True)
    server.terminate()
    server.wait()
    volume.commit()
