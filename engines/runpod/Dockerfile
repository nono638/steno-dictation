# The image a rented RunPod GPU runs (docs/runpod-plan.md). Build from the repository's root:
#   docker build --platform linux/amd64 -f engines/runpod/Dockerfile -t steno-worker:test .
# .github/workflows/worker-image.yml builds and publishes it for each release.
#
# The models are baked in (about 4.6 GB): pulling an image isn't billed, downloading a model
# after the worker starts is. Nothing secret goes in: no keys, no user files.
FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_PROJECT_ENVIRONMENT=/venv UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy \
    PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 HF_HOME=/models RUNPOD_DEBUG_LEVEL=WARN \
    LD_LIBRARY_PATH=/venv/lib/python3.12/site-packages/nvidia/cublas/lib:/venv/lib/python3.12/site-packages/nvidia/cudnn/lib

COPY engines/runpod/pyproject.toml engines/runpod/uv.lock engines/runpod/
RUN uv sync --project engines/runpod --frozen --no-cache

# base.en is faster-whisper's Systran/faster-whisper-base.en
RUN python -c "from huggingface_hub import snapshot_download as get; \
get('Qwen/Qwen3-TTS-12Hz-1.7B-Base'); get('Systran/faster-whisper-base.en')"
ENV HF_HUB_OFFLINE=1

# Last, because it changes most: the engine's worker and the few app modules the handler uses
# (they need none of the app's other packages). tests/test_runpod_worker.py runs the handler
# from exactly these files.
COPY engines/_worker.py engines/
COPY engines/qwen3tts/worker.py engines/qwen3tts/
COPY engines/runpod/handler.py engines/runpod/
COPY src/steno_dictation/__init__.py src/steno_dictation/_paths.py src/steno_dictation/_cuda.py src/steno_dictation/fileio.py src/steno_dictation/
COPY src/steno_dictation/asr/ src/steno_dictation/asr/
COPY src/steno_dictation/audio/ src/steno_dictation/audio/
COPY src/steno_dictation/pipeline/__init__.py src/steno_dictation/pipeline/mix.py src/steno_dictation/pipeline/
COPY src/steno_dictation/voicelib/ src/steno_dictation/voicelib/
COPY LICENSE THIRD_PARTY_NOTICES.md ./

CMD ["python", "-u", "engines/runpod/handler.py"]
