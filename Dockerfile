# syntax=docker/dockerfile:1

# Melo: Vanilla HTML/JS + FastAPI voice-first Tamil Class 10 Science study companion.
# Builds without Node/npm and starts with zero secret keys.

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
    MELO_DATA_DIR=/app/data

RUN mkdir -p /app/data/books && chown -R 1000:1000 /app/data

COPY --from=pydeps /app/.venv /app/.venv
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
