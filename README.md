# Melo — Personal Voice Document Agent (Tamil · Tanglish · Temporal RAG)

**Upload any document (`.pdf`, `.docx`, `.md`, `.txt`, `.epub`, `.html`, `.csv`), ask questions aloud in Tamil or Tanglish inside a clean English UI, and hear grounded Tamil/Tanglish answers — with Temporal Context Gating and full zero-key offline Docker support.**

---

## Core Capabilities

- **Upload Any Document:** Fast local parsing via `markitdown[pdf,docx]` and built-in EPUB/text chunking into SQLite + FTS5 (`data/books` stores zero leftover raw files after indexing).
- **Ask in Tamil or Tanglish, English UI:** Clean English controls and status indicators while supporting spoken/typed Tamil (`ta-IN`) and code-mixed Tanglish (`"Indha PDF-la Ohm's law explain pannu"`).
- **Temporal RAG / Context Gating:** Click any section in the active document to set your reading cursor (`max_chunk_index`). SQLite and FTS5 physically block all sections beyond the cursor (`blocked_chunks`), preventing ahead-of-section spoilers or out-of-syllabus answers.
- **Two Modes (Offline Local AI & Live Sarvam AI):**
  - **Offline (`SARVAM_API_KEY` unset):** Container pre-bakes **`udgamlabs/shruti-tamil`** (`29.7 MB`, Tamil + Tanglish STT via `cactus-compute`) and **`sulabhkatiyar/indic-tiny-tts-tamil`** (`92.5 MB` ONNX, 24 kHz TTS) alongside local hybrid retrieval (BM25 + char 3-gram + SQLite FTS5).
  - **Live (`SARVAM_API_KEY` set):** Upgrades seamlessly to Sarvam AI (`saaras:v3` STT, `sarvam-105b-conversations` LLM, `bulbul:v3` TTS speaker `ritu`).

---

## Quick Start

### Offline Container (Zero Secret Keys, Zero Internet Required)

```bash
docker compose --env-file /dev/null up --build
```

*(If using rootless Podman on Linux: `COMPOSE_BAKE=false DOCKER_HOST=unix:///run/user/$(id -u)/podman/podman.sock docker compose --env-file /dev/null up --build`.)*

Open **`http://localhost:8000`**. On boot, Melo seeds starter study notes (`class10-science-ta`) and pre-warms both offline ONNX/Cactus speech models automatically.

### Live Sarvam AI Mode

```bash
SARVAM_API_KEY=your_sarvam_api_key docker compose up --build
```

### Environment Variables

See [`.env.example`](.env.example) for a template. Copy or export variables as needed (never commit secrets):

- **Sarvam AI (Live Mode):**
  - `SARVAM_API_KEY` — Sarvam API subscription key (leave unset for offline retrieval + local speech fallback)
  - `SARVAM_BASE_URL` (default: `https://api.sarvam.ai`)
  - `SARVAM_LANGUAGE` (default: `ta-IN`)
  - `SARVAM_STT_MODEL` (default: `saaras:v3`)
  - `SARVAM_LLM_MODEL` (default: `sarvam-105b-conversations`)
  - `SARVAM_TTS_MODEL` (default: `bulbul:v3`)
  - `SARVAM_TTS_SPEAKER` (default: `ritu`)
  - `SARVAM_TIMEOUT` (default: `30.0`)
- **Server, Docker & Limits:**
  - `MELO_HOST_PORT` (default: `8000`, host port mapped by `compose.yaml`)
  - `MELO_HOST` (default: `0.0.0.0`)
  - `MELO_PORT` (default: `8000`)
  - `MELO_DATA_DIR` (default: `./data`)
  - `MELO_OFFLINE_STT_DIR` (default: `/opt/models/shruti-tamil`)
  - `MELO_OFFLINE_TTS_DIR` (default: `/opt/models/indic-tiny-tts-tamil`)
  - `MELO_MAX_UPLOAD_BYTES` (default: `20971520` / 20 MB)
  - `MELO_MAX_VOICE_BYTES` (default: `2097152` / 2 MB)
  - `MELO_MAX_VOICE_DURATION_MS` (default: `20000`)
  - `CACTUS_TELEMETRY` (`"0"` in `compose.yaml` to disable Cactus telemetry)

---

## Demo Flow

1. Open `http://localhost:8000` and confirm **`Offline Local AI`** (zero-key baked mode) or **`Sarvam AI Live`**.
2. Click **`+ Upload File`** to upload any `.pdf`, `.docx`, `.md`, `.txt`, or `.epub` document (or use the pre-loaded starter document).
3. Hold **`Space`** (or the mic button) and ask in Tamil or Tanglish — or try the **Type in Tamil or Tanglish** box or quick sample buttons.
4. Click any section card in **Active Document** to set the **Temporal Context Gate** (`Sections 1–K (N locked)`) and ask a question targeting a locked section vs. unlocking it with **Unlock All**.

---

## Verification

Run local linter and unit/integration tests:

```bash
make check
```

Run the automated Docker Compose offline E2E smoke test (verifies health, upload, sample `.wav`, plus custom `POST /api/tts` → `shruti-tamil` STT → retrieval → `indic-tiny-tts-tamil` WAV round-trip):

```bash
make smoke
```

Licensed under [Apache 2.0](LICENSE).
