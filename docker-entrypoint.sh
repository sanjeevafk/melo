#!/usr/bin/env bash
set -euo pipefail
cd /app

mkdir -p "${MELO_DATA_DIR:-/app/data}/books"

# Seed bundled Tamil Class 10 Science notes and sample WAVs into MELO_DATA_DIR
if [ -d /opt/tamil_science ]; then
    mkdir -p "${MELO_DATA_DIR:-/app/data}/tamil_science"
    cp -rn /opt/tamil_science/. "${MELO_DATA_DIR:-/app/data}/tamil_science/" 2>/dev/null || \
        cp -ru /opt/tamil_science/. "${MELO_DATA_DIR:-/app/data}/tamil_science/"
fi

# Ensure sample WAVs and starter Tamil notes are seeded into SQLite idempotently
python -m scripts.ingest_assets

exec python -m uvicorn backend.app.main:app --host "${MELO_HOST:-0.0.0.0}" --port "${MELO_PORT:-8000}"
