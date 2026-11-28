# Melo

**Zero-spoiler, voice-first audiobook companion. Local temporal RAG, open weights.**

Melo limits what it knows to your listening position (`t <= current_ms`). Hold Space (or tap the mic) mid-book to ask who a character is or what just happened, and it answers out loud without spoiling what comes next.

## Features

- **Temporal spoiler shield:** chunks after the playhead are filtered out before retrieval, and questions about the future get a fixed refusal.
- **Voice loop:** push-to-talk or hands-free barge-in, about 2 s p50 voice-to-voice on a laptop CPU.
- **Karaoke transcript:** word-level highlighting and seek; future text is dimmed in Story mode.
- **Story / Study modes:** strict horizon, or whole-document synthesis with background knowledge marked `Beyond the document:`.
- **Lore log:** your questions and answers, saved with timestamps.
- **Bring your own content:** `.mp3`, `.m4a`, `.m4b` (chapters via `ffprobe`), `.epub`, `.pdf`, and scanned documents via OCR.

## Models

All open-weight and run locally. The LLM is swappable (see [Configuration](#configuration)).

| Role | Model |
| --- | --- |
| STT | [Phonon-2.5](https://huggingface.co/FermionResearch/Phonon-2.5), with faster-whisper fallback |
| Batch STT (optional) | [Qwen3-ASR 1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) via any OpenAI/vLLM-compatible endpoint |
| Embeddings | [EmbeddingGemma-2](https://huggingface.co/google/embeddinggemma-2) (256d) |
| LLM | Gemma 4 (`gemma4:e2b`) via Ollama; offline Qwen2.5 GGUF via `llama-cpp-python` |
| TTS | [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) |
| OCR | [Indra OCR](https://huggingface.co/datalab-to/indra-ocr) |

## Performance

Measured on a 13th Gen Intel i5, 16 GB RAM, CPU only (p50):

| Stage | ms |
| --- | ---: |
| STT | 633 |
| Retrieval | 109 |
| LLM first token | 727 |
| TTS first chunk | 522 |
| **Total** | **1,970** |

Spoiler gate: 20/20 adversarial questions refused without leaks ([EVALS.md](docs/EVALS.md)). Latency gate: CPU p50 ≤ 3 s, p95 ≤ 4 s ([BENCHMARKS.md](docs/BENCHMARKS.md)).

## Quick start

Requires Python 3.11/3.12 (`uv`), Node 20+, `ffmpeg`/`ffprobe`, and about 4 GB of disk.

```bash
make start      # install, fetch models, build web, ingest demo books, serve on :8000
```

Or run the dev loop (backend :8000, Vite :5173):

```bash
make setup && make models && make assets && make dev
```

| Command | Purpose |
| --- | --- |
| `make check` | Ruff, pytest, ESLint, TypeScript, Vitest |
| `make e2e` | Playwright browser tests |
| `make preflight` | Check environment, models, DB and ports |
| `make bench-gate` | Latency benchmark with a CPU TTFA gate |
| `make eval` | Spoiler-leak evaluation |
| `make format` | Ruff and Prettier |

## Configuration

Set `MELO_*` environment variables or copy [`.env.example`](.env.example) to `.env`. It lists every setting.

| Variable | Default | Notes |
| --- | --- | --- |
| `MELO_PROFILE` | `cpu` | `cpu` or `gpu` |
| `MELO_DATA_DIR` | `./data` | Models, books, `melo.db` |
| `MELO_STT_PROVIDER` | `phonon` | `phonon` or `whisper` |
| `MELO_BATCH_STT_PROVIDER` | `local` | `local` (faster-whisper) or `qwen3_asr` (set `MELO_QWEN3_ASR_ENDPOINT`) |
| `MELO_LLM_PROVIDER` | `ollama` | `ollama`, `llama_cpp`, or `openai` (any OpenAI-compatible API) |
| `MELO_LLM_ENDPOINT` / `MELO_LLM_API_KEY` / `MELO_LLM_MODEL` | | Endpoint, key and model for the chosen provider |

Provider examples:

| Provider | `PROVIDER` | `ENDPOINT` |
| --- | --- | --- |
| Ollama (default) | `ollama` | `http://localhost:11434` |
| Bundled GGUF, offline | `llama_cpp` | none |
| Groq (free tier) | `openai` | `https://api.groq.com/openai/v1` |
| OpenRouter | `openai` | `https://openrouter.ai/api/v1` |
| LM Studio | `openai` | `http://localhost:1234/v1` |

## Deployment

- **Docker:** `docker compose up --build`, then open `http://localhost:8000`. `./data` is mounted and weights download on first run.
- **Azure Container Apps:** `azd auth login && azd up` deploys a scale-to-zero public demo URL from [`infra/`](infra/main.bicep). The first request after idling takes 1–3 minutes (cold start), and uploads reset on cold start. Demo books are baked into the image. To use Groq, run `azd env set MELO_LLM_PROVIDER openai` (plus `MELO_LLM_ENDPOINT` and `MELO_LLM_API_KEY`), then `azd provision`.

## Privacy and license

STT, embeddings, retrieval and TTS run on your machine. A hosted LLM is used only if you configure one. There is no telemetry. Licensed under [Apache 2.0](LICENSE); demo texts are from Project Gutenberg and public research papers.
