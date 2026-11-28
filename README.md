# Melo — Tamil Class 10 Science Voice Study Companion

**Voice-first study companion for Tamil-medium Class 10 Science (`ta-IN`) students, powered by Sarvam AI.**

A student speaks a Science question in Tamil, Melo retrieves the relevant sections from their own uploaded study notes, and speaks the answer back in Tamil.

---

## Scope

- **Language:** Tamil (`ta-IN`) only.
- **Subject:** Class 10 Science (`10-ஆம் வகுப்பு அறிவியல்`) — bundled starter notes cover Optics (*ஒளியியல்*), Electricity / Ohm's Law (*மின்னோட்டவியல் — ஓம் விதி*), and Photosynthesis (*ஒளிச்சேர்க்கை*).
- **Speech & LLM Provider:** Sarvam AI for Speech-to-Text (`saaras:v3`), Chat Completions (`sarvam-105b-conversations`), and Text-to-Speech (`bulbul:v3`, speaker `ritu`), configured strictly via environment variables.
- **Offline Fallback Mode:** When `SARVAM_API_KEY` is not set, Melo starts automatically in offline fallback mode using bundled sample `.wav` questions, local Tamil Unicode note retrieval, and bundled spoken `.wav` answers.

---

## One-Command Quick Start (No Secret Keys Required)

```bash
docker compose up --build
```

Open **`http://localhost:8000`**.

- On first boot, Melo seeds the bundled Tamil Class 10 Science notes (`class10-science-ta`) and sample audio clips automatically into SQLite.
- With no `SARVAM_API_KEY` set, the header status badge reads **`Offline Fallback`**.

### Optional: Live Sarvam AI Mode

Export `SARVAM_API_KEY` in your shell before starting (never commit keys to the repo):

```bash
SARVAM_API_KEY=your_sarvam_api_key docker compose up --build
```

Optional environment overrides (all read from process environment):
- `SARVAM_LANGUAGE` (default: `ta-IN`)
- `SARVAM_STT_MODEL` (default: `saaras:v3`)
- `SARVAM_LLM_MODEL` (default: `sarvam-105b-conversations`)
- `SARVAM_TTS_MODEL` (default: `bulbul:v3`)
- `SARVAM_TTS_SPEAKER` (default: `ritu`)

*(If using rootless Podman with `docker compose` v2.40+, set `COMPOSE_BAKE=false`.)*

---

## Demo Path

1. Start the app with `docker compose up --build` and open `http://localhost:8000`.
2. Confirm the header shows **`Offline Fallback`** (or **`Sarvam AI Live`** if `SARVAM_API_KEY` is set) and the bundled **`10-ஆம் வகுப்பு அறிவியல் — பாடக்குறிப்புகள்`** notes are loaded on the right.
3. **Test Voice Flow (one click, no mic needed):** Click any bundled sample voice question button under **Bundled Sample Voice Questions** (for example **`ஓம் விதி என்றால் என்ன?`**).
   - Melo sends the `.wav` clip to `POST /api/voice-query`.
   - The app displays the transcribed Tamil question, highlights the matched excerpts in the notes panel, shows the grounded Tamil answer, and plays back the spoken `.wav` response.
4. **Upload Custom Notes:** Click **Upload Notes**, choose a `.txt`, `.md`, `.pdf`, or `.epub` study note file, click **Upload & Index**, and ask a question from your uploaded notes via the mic (**Hold Space** or press the mic button) or the **Type in Tamil** box.

---

## Smoke Test & Verification

Run the automated Docker Compose smoke test (starts the stack in fallback mode without `SARVAM_API_KEY`, uploads Tamil notes, posts a bundled sample `.wav` to `/api/voice-query`, verifies transcript, retrieved note context, and playable RIFF/WAVE spoken audio, then tears down):

```bash
make smoke
```

Run local lint and unit tests (`uv` + `ffmpeg` — no Node/npm build required):

```bash
make check
```

Licensed under [Apache 2.0](LICENSE).
