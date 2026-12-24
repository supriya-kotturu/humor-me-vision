# The demo backend. The build context is the repo root because backend/app imports sim/.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HF_HOME=/opt/hf
WORKDIR /srv

COPY backend/requirements.txt backend/
# torch first, from the CPU index: PyPI's Linux wheel brings gigabytes of CUDA.
RUN pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
 && pip install -r backend/requirements.txt \
    https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl
# Bake the Kokoro weights and the voice (app/tts.py) into the image.
RUN python -c "from kokoro import KPipeline; list(KPipeline(lang_code='a', device='cpu')('Ready.', voice='am_michael'))"

COPY backend backend
COPY sim sim
# scripts/deploy_probe.py runs in the container to measure the voice.
COPY scripts scripts
ENV HF_HUB_OFFLINE=1
WORKDIR /srv/backend
# One worker: the one-show-at-a-time slot lives in the process.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
