# syntax=docker/dockerfile:1

# Melo: Vanilla HTML/JS + FastAPI voice-first Tamil study companion.
# Pre-bakes shruti-tamil (offline STT) + indic-tiny-tts-tamil ONNX (offline TTS)
# so `docker compose up` works offline with zero secret keys.

# ---- Python deps ------------------------------------------------------------
FROM docker.io/library/python:3.12-slim AS pydeps
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_CACHE_DIR=/root/.cache/uv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# ---- Pre-baked offline Tamil STT + TTS models (~122 MB, CPU / ONNX) ---------
FROM pydeps AS models
ENV CACTUS_TELEMETRY=0
RUN python - <<'PY'
from pathlib import Path
from cactus.agent import fetch
from huggingface_hub import hf_hub_download, snapshot_download

stt_dir = Path("/opt/models/shruti-tamil")
stt_dir.mkdir(parents=True, exist_ok=True)
for fn in ("shruti-tamil.cact", "config.json"):
    hf_hub_download("udgamlabs/shruti-tamil", fn, local_dir=str(stt_dir))

cactus_dir = Path("/opt/models/cactus")
cactus_dir.mkdir(parents=True, exist_ok=True)
lib_path = Path(fetch.fetch_library(dest_dir=str(cactus_dir)))
assert lib_path.is_file(), f"Missing cactus engine lib at {lib_path}"

tts_dir = Path("/opt/models/indic-tiny-tts-tamil")
snapshot_download(
    "sulabhkatiyar/indic-tiny-tts-tamil",
    local_dir=str(tts_dir),
    ignore_patterns=["*.safetensors", "samples/*", "assets/*"],
)
PY
RUN chmod -R a+rX /opt/models

# ---- Runtime ----------------------------------------------------------------
FROM docker.io/library/python:3.12-slim AS runtime
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 melo
WORKDIR /app

ENV PATH="/app/.venv/bin:$PATH" \
    MELO_HOST=0.0.0.0 \
    MELO_PORT=8000 \
    MELO_DATA_DIR=/app/data \
    CACTUS_TELEMETRY=0 \
    CACTUS_LIB_PATH=/opt/models/cactus/libcactus.so \
    MELO_OFFLINE_STT_DIR=/opt/models/shruti-tamil \
    MELO_OFFLINE_TTS_DIR=/opt/models/indic-tiny-tts-tamil

RUN mkdir -p /app/data/books && chown -R 1000:1000 /app/data

COPY --from=pydeps /app/.venv /app/.venv
COPY --from=models --chown=1000:1000 /opt/models /opt/models
COPY web/ web/
COPY backend/ backend/
COPY scripts/ scripts/
COPY data/tamil_science/ /opt/tamil_science/
COPY docker-entrypoint.sh ./

USER melo
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=5 \
    CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

ENTRYPOINT ["./docker-entrypoint.sh"]
