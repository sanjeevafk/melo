SHELL := /bin/bash
UV ?= uv
PYTHON ?= $(UV) run python
BACKEND_HOST ?= 127.0.0.1
BACKEND_PORT ?= 8000

.PHONY: setup samples ingest dev start check smoke format

setup:
	$(UV) sync

samples:
	$(PYTHON) -m scripts.build_tamil_samples

ingest:
	$(PYTHON) -m scripts.ingest_assets

dev:
	@set -e; \
	if [ -f .env ]; then set -a; source .env; set +a; fi; \
	$(PYTHON) -m uvicorn backend.app.main:app --reload --host $(BACKEND_HOST) --port $(BACKEND_PORT)

check:
	$(UV) run ruff check backend scripts sarvam_hello.py
	$(PYTHON) -m pytest

smoke:
	$(PYTHON) -m scripts.smoke_compose

start:
	@set -e; \
	if [ -f .env ]; then set -a; source .env; set +a; fi; \
	$(UV) sync; \
	if [ ! -f data/tamil_science/samples/manifest.json ]; then $(MAKE) --no-print-directory samples; fi; \
	if [ ! -f data/melo.db ]; then $(MAKE) --no-print-directory ingest; fi; \
	echo "Melo running at http://$$( [ "$(BACKEND_HOST)" = "0.0.0.0" ] && echo localhost || echo $(BACKEND_HOST) ):$(BACKEND_PORT)"; \
	$(PYTHON) -m uvicorn backend.app.main:app --host $(BACKEND_HOST) --port $(BACKEND_PORT)

format:
	$(UV) run ruff format backend scripts sarvam_hello.py
