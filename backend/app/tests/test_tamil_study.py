from __future__ import annotations

import base64
import json
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import db
from backend.app.config import settings
from backend.app.main import app
from backend.app.prompts import split_sentences
from backend.app.services.document import parse_document
from backend.app.services.ingest import ingest_notes
from backend.app.services.retrieval import build_context, tokenize_unicode
from backend.app.services.sarvam import (
    SarvamStudyPipeline,
    get_fallback_repo,
    synthesize_fallback_wav,
)
from scripts.build_tamil_samples import build_all
from scripts.ingest_assets import DEFAULT_NOTE_ID, ingest_default_notes


def _setup_temp_env(tmp_path: Path, monkeypatch) -> Path:
    get_fallback_repo.cache_clear()
    data_dir = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", data_dir)
    monkeypatch.setattr(settings, "offline_stt_dir", tmp_path / "missing-stt")
    monkeypatch.setattr(settings, "offline_tts_dir", tmp_path / "missing-tts")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    settings.ensure_directories()
    db.init_db()
    return data_dir


def test_tamil_tokenization_preserves_vowel_signs() -> None:
    tokens = tokenize_unicode("ஒளி எதிரொளிப்பு விதிகள் மற்றும் ஓம் விதி?")
    assert "ஒளி" in tokens
    assert "எதிரொளிப்பு" in tokens
    assert "விதிகள்" in tokens
    assert "ஓம்" in tokens


def test_split_sentences_handles_tamil_danda() -> None:
    parts = split_sentences("ஒளி நேர்க்கோட்டில் செல்லும்। இது ஒரு ஆற்றல். அடுத்த வரி!")
    assert len(parts) == 3
    assert parts[0] == "ஒளி நேர்க்கோட்டில் செல்லும்।"


def test_split_sentences_preserves_numbered_lists() -> None:
    text = (
        "ஒளி எதிரொளிப்பு விதிகள் (Laws of Reflection): "
        "1. படுகதிர் ஒரே தளத்தில் அமையும். "
        "2. படுகோணம் எதிரொளிப்புக் கோணத்திற்கு சமமாக இருக்கும்."
    )
    parts = split_sentences(text)
    assert parts == [
        "ஒளி எதிரொளிப்பு விதிகள் (Laws of Reflection): 1. படுகதிர் ஒரே தளத்தில் அமையும்.",
        "2. படுகோணம் எதிரொளிப்புக் கோணத்திற்கு சமமாக இருக்கும்.",
    ]


def test_fallback_reflection_short_question_does_not_truncate(tmp_path: Path, monkeypatch) -> None:
    _setup_temp_env(tmp_path, monkeypatch)
    build_all()
    ingest_default_notes()
    with TestClient(app) as client:
        resp = client.post(
            "/api/query",
            json={"book_id": DEFAULT_NOTE_ID, "question": "ஒளி விதிகள் என்ன"},
        )
        assert resp.status_code == 200
        ans = resp.json()["answer"]
        assert "equal-aa irukkum" in ans or "சமமாக இருக்கும்" in ans
        assert not ans.rstrip().endswith("2.")


def test_tamil_retrieval_finds_matching_note_sections(tmp_path: Path, monkeypatch) -> None:
    _setup_temp_env(tmp_path, monkeypatch)
    ingest_default_notes()
    book = db.get_book(DEFAULT_NOTE_ID)
    assert book is not None

    ctx_ohm = build_context(book=book, question="ஓம் விதி என்றால் என்ன?")
    assert ctx_ohm.retrieved_chunks
    assert any("ஓம்" in ex.text or "V = I" in ex.text for ex in ctx_ohm.retrieved_chunks)

    ctx_photo = build_context(book=book, question="ஒளிச்சேர்க்கை என்றால் என்ன?")
    assert ctx_photo.retrieved_chunks
    assert any("ஒளிச்சேர்க்கை" in ex.text for ex in ctx_photo.retrieved_chunks)


def test_document_upload_and_tamil_query_fallback(tmp_path: Path, monkeypatch) -> None:
    _setup_temp_env(tmp_path, monkeypatch)
    build_all()
    ingest_default_notes()

    note_file = tmp_path / "custom_notes.txt"
    note_file.write_text(
        "# தமிழ் இயற்பியல் குறிப்புகள்\n\n"
        "நியூட்டனின் இரண்டாம் விதிப்படி, விசை என்பது நிறை மற்றும் முடுக்கத்தின் பெருக்கற்பலன் ஆகும் (F = ma).",
        encoding="utf-8",
    )
    doc = parse_document(note_file)
    res = ingest_notes(book_id="custom-physics", doc=doc, source_type="note_upload")
    assert res.chunks >= 1

    with TestClient(app) as client:
        for asset in ("/", "/styles.css", "/app.js", "/api.js", "/audio.js"):
            asset_resp = client.get(asset)
            assert asset_resp.status_code == 200

        health = client.get("/api/health").json()
        assert health["ready"] is True
        assert health["mode"] == "fallback"
        assert health["language"] == "ta-IN"

        resp = client.post(
            "/api/query",
            json={"book_id": "custom-physics", "question": "நியூட்டனின் இரண்டாம் விதி என்ன?"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert "நியூட்டனின்" in body["answer"] or "F = ma" in body["answer"]
        assert len(body["context"]["retrieved"]) >= 1


def test_voice_query_fallback_end_to_end(tmp_path: Path, monkeypatch) -> None:
    _setup_temp_env(tmp_path, monkeypatch)
    ingest_default_notes()

    with TestClient(app) as client:
        samples = client.get("/api/samples").json()
        assert len(samples) >= 3
        first = samples[0]

        audio_resp = client.get(first["audio_url"])
        assert audio_resp.status_code == 200
        assert audio_resp.content[:4] == b"RIFF"

        voice_resp = client.post(
            "/api/voice-query",
            data={"book_id": DEFAULT_NOTE_ID, "sample_id": first["id"]},
            files={"audio": (f"{first['id']}.wav", audio_resp.content, "audio/wav")},
        )
        assert voice_resp.status_code == 200
        events = [
            json.loads(line) for line in voice_resp.text.splitlines() if line.strip()
        ]
        event_types = [ev["type"] for ev in events]
        assert "transcript" in event_types
        assert "context" in event_types
        assert "answer" in event_types
        assert "audio" in event_types
        assert "done" in event_types

        audio_ev = next(ev for ev in events if ev["type"] == "audio")
        wav_bytes = base64.b64decode(audio_ev["wav_b64"])
        assert wav_bytes[:4] == b"RIFF"
        assert wav_bytes[8:12] == b"WAVE"
        assert len(wav_bytes) > 1000


def test_sarvam_live_mode_calls_expected_endpoints(tmp_path: Path, monkeypatch) -> None:
    _setup_temp_env(tmp_path, monkeypatch)
    monkeypatch.setenv("SARVAM_API_KEY", "sk_test_dummy_key")

    sample_wav = tmp_path / "q.wav"
    sample_wav.write_bytes(synthesize_fallback_wav("test question", sample_rate=16_000))
    dummy_out_wav = synthesize_fallback_wav("tamil answer", sample_rate=24_000)

    class _FakeResp:
        def __init__(self, payload: dict[str, object]) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return self._payload

    calls: list[str] = []

    class _FakeClient:
        def post(self, url: str, headers=None, files=None, data=None, json=None):
            assert headers and headers["api-subscription-key"] == "sk_test_dummy_key"
            calls.append(url)
            if url.endswith("/speech-to-text"):
                return _FakeResp({"transcript": "ஓம் விதி என்றால் என்ன?"})
            if url.endswith("/v1/chat/completions"):
                return _FakeResp({"choices": [{"message": {"content": "V = I × R ஆகும்."}}]})
            if url.endswith("/text-to-speech"):
                return _FakeResp({"audios": [base64.b64encode(dummy_out_wav).decode("ascii")]})
            raise AssertionError(f"Unexpected URL: {url}")

    pipeline = SarvamStudyPipeline(http_client=_FakeClient())
    assert not pipeline.is_fallback

    transcript = pipeline.transcribe(sample_wav)
    answer = pipeline.answer_from_notes(
        transcript, [{"role": "user", "content": "hi"}], ["note"]
    )
    wav_out = pipeline.synthesize(answer)

    assert transcript == "ஓம் விதி என்றால் என்ன?"
    assert answer == "V = I × R ஆகும்."
    assert wav_out[:4] == b"RIFF"
    assert len(calls) == 3

    # Verify fallback WAV is readable by stdlib wave
    tmp_out = tmp_path / "out.wav"
    tmp_out.write_bytes(wav_out)
    with wave.open(str(tmp_out), "rb") as w:
        assert w.getnchannels() == 1
        assert w.getnframes() > 0


def test_fallback_transcribe_skips_ffmpeg_with_sample_hint(tmp_path: Path, monkeypatch) -> None:
    _setup_temp_env(tmp_path, monkeypatch)
    build_all()
    clip = tmp_path / "dummy.webm"
    clip.write_bytes(b"not-a-real-webm")

    def _forbid_subprocess(*args, **kwargs):
        raise AssertionError("subprocess should not run in fallback transcribe")

    monkeypatch.setattr("backend.app.services.sarvam.subprocess.run", _forbid_subprocess)
    transcript = SarvamStudyPipeline().transcribe(clip, filename="dummy.webm", sample_hint="ohm")
    assert "ஓம்" in transcript


def test_upload_leaves_no_orphan_file_and_drops_legacy_routes(
    tmp_path: Path, monkeypatch
) -> None:
    data_dir = _setup_temp_env(tmp_path, monkeypatch)
    build_all()

    with TestClient(app) as client:
        note_bytes = "# இயற்பியல்\n\nஓம் விதி: V = I × R ஆகும்.\n".encode()
        resp = client.post(
            "/api/upload",
            data={"title": "Uploaded Note"},
            files={"audio": ("notes.txt", note_bytes, "text/plain")},
        )
        assert resp.status_code == 200, resp.text
        uploaded = resp.json()
        book_id = uploaded["id"]
        assert "words" not in uploaded
        assert "audio_url" not in uploaded
        assert not any(p.is_file() for p in (data_dir / "books").rglob("*"))

        assert client.get(f"/api/books/{book_id}/context").status_code == 404
        assert client.get("/api/jobs/nonexistent").status_code == 404

        q_resp = client.post(
            "/api/query",
            json={"book_id": book_id, "question": "ஓம் விதி என்ன?"},
        )
        assert q_resp.status_code == 200
        assert "t_ms" not in q_resp.json()["context"]

        lore = client.get(f"/api/books/{book_id}/lore").json()
        assert len(lore) == 1
        del_resp = client.delete(f"/api/books/{book_id}/lore/{lore[0]['id']}")
        assert del_resp.status_code == 200
        assert client.get(f"/api/books/{book_id}/lore").json() == []


def test_legacy_db_migration_preserves_study_notes(tmp_path: Path, monkeypatch) -> None:
    import sqlite3

    data_dir = _setup_temp_env(tmp_path, monkeypatch)
    legacy_db = data_dir / "legacy.db"
    with sqlite3.connect(legacy_db) as conn:
        conn.executescript(
            """
            CREATE TABLE books (
              id TEXT PRIMARY KEY,
              title TEXT NOT NULL,
              author TEXT,
              source_type TEXT NOT NULL,
              default_mode TEXT NOT NULL,
              duration_ms INTEGER NOT NULL DEFAULT 0,
              audio_path TEXT NOT NULL DEFAULT '',
              hotwords_json TEXT,
              provenance_json TEXT,
              created_at TEXT NOT NULL
            );
            CREATE TABLE chunks (
              id TEXT PRIMARY KEY,
              book_id TEXT NOT NULL,
              chunk_index INTEGER NOT NULL,
              chapter INTEGER,
              start_ms INTEGER NOT NULL DEFAULT 0,
              end_ms INTEGER NOT NULL DEFAULT 0,
              text TEXT NOT NULL,
              embedding BLOB NOT NULL DEFAULT X'',
              embedding_dim INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE words (id INTEGER PRIMARY KEY);
            CREATE TABLE ingest_jobs (id TEXT PRIMARY KEY);
            CREATE VIRTUAL TABLE chunks_fts USING fts5(chunk_id UNINDEXED, text);
            CREATE TABLE lore_entries (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              book_id TEXT NOT NULL,
              t_ms INTEGER NOT NULL DEFAULT 0,
              mode TEXT NOT NULL,
              question TEXT NOT NULL,
              answer TEXT NOT NULL,
              retrieved_chunk_ids_json TEXT,
              created_at TEXT NOT NULL
            );
            CREATE TABLE chapters (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              book_id TEXT NOT NULL,
              idx INTEGER NOT NULL,
              title TEXT NOT NULL,
              start_ms INTEGER NOT NULL DEFAULT 0,
              end_ms INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO books VALUES (
              'n1', 'Notes', NULL, 'note_upload', 'study', 0, '', NULL, NULL, '2026-01-01'
            );
            INSERT INTO chunks VALUES ('n1:c0', 'n1', 0, 1, 0, 0, 'ஓம் விதி V=IR', X'', 0);
            INSERT INTO chunks_fts VALUES ('n1:c0', 'ஓம் விதி V=IR');
            INSERT INTO lore_entries (
              book_id, t_ms, mode, question, answer, retrieved_chunk_ids_json, created_at
            ) VALUES ('n1', 0, 'study', 'Q1', 'A1', '["n1:c0"]', '2026-01-01');
            """
        )

    db.init_db(legacy_db)
    book = db.get_book("n1", db_path=legacy_db)
    assert book is not None and book.title == "Notes"
    assert len(db.get_chunk_rows("n1", db_path=legacy_db)) == 1
    assert len(db.list_lore_entries("n1", db_path=legacy_db)) == 1

    with sqlite3.connect(legacy_db) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        cols = {row[1] for row in conn.execute("PRAGMA table_info(books)").fetchall()}
    assert "words" not in tables
    assert "ingest_jobs" not in tables
    assert "default_mode" not in cols


def test_offline_model_dispatch_and_wav_rate_check(tmp_path: Path, monkeypatch) -> None:
    from backend.app.services import sarvam

    _setup_temp_env(tmp_path, monkeypatch)
    wav16 = tmp_path / "16k.wav"
    wav16.write_bytes(synthesize_fallback_wav("q", sample_rate=16_000))
    wav24 = tmp_path / "24k.wav"
    wav24.write_bytes(synthesize_fallback_wav("q", sample_rate=24_000))

    assert sarvam._is_16k_mono_pcm_wav(wav16) is True
    assert sarvam._is_16k_mono_pcm_wav(wav24) is False

    seen: dict[str, object] = {}

    def _fake_stt(path: Path, keywords: list[str] | None = None) -> str:
        seen["stt_path"] = path
        seen["keywords"] = keywords
        return "ஓம் விதி என்றால் என்ன?"

    def _fake_tts(text: str) -> bytes:
        seen["tts_text"] = text
        return wav24.read_bytes()

    monkeypatch.setattr(sarvam, "_transcribe_offline", _fake_stt)
    monkeypatch.setattr(sarvam, "_synthesize_offline", _fake_tts)

    pipeline = SarvamStudyPipeline()
    transcript = pipeline.transcribe(wav24, filename="custom.wav", keywords=["ஓம் விதி"])
    assert transcript == "ஓம் விதி என்றால் என்ன?"
    assert seen["keywords"] == ["ஓம் விதி"]

    spoken = pipeline.synthesize("V = I × R ஆகும்.")
    assert spoken[:4] == b"RIFF"
    assert seen["tts_text"] == "V = I × R ஆகும்."


def test_temporal_context_gate_blocks_future_sections(tmp_path: Path, monkeypatch) -> None:
    from backend.app.prompts import TEMPORAL_GATED_ANSWER

    _setup_temp_env(tmp_path, monkeypatch)
    build_all()

    doc_file = tmp_path / "chapters.txt"
    doc_file.write_text(
        "# Part 1: Optics\n\nLight travels in straight lines at speed c.\n\n"
        "# Part 2: Electricity\n\nOhm law says Voltage equals Current times Resistance.\n\n"
        "# Part 3: Finale\n\nSecret key at the end is ZETA99.\n",
        encoding="utf-8",
    )
    doc = parse_document(doc_file)
    res = ingest_notes(book_id="gated-doc", doc=doc, source_type="note_upload")
    assert res.chunks >= 3

    with TestClient(app) as client:
        # Gate at chunk_index <= 0: chunk 2+ ("ZETA99") must be physically blocked.
        gated = client.post(
            "/api/query",
            json={
                "book_id": "gated-doc",
                "question": "Indha document-la ZETA99 enna sollu",
                "max_chunk_index": 0,
            },
        )
        assert gated.status_code == 200
        g_body = gated.json()
        assert g_body["context"]["blocked_chunks"] == res.chunks - 1
        assert g_body["context"]["cutoff_index"] == 0
        assert "ZETA99" not in g_body["answer"]
        assert g_body["answer"] == TEMPORAL_GATED_ANSWER

        # Ungated / moved past end: reveals ZETA99 and blocks 0 chunks.
        ungated = client.post(
            "/api/query",
            json={
                "book_id": "gated-doc",
                "question": "Indha document-la ZETA99 enna sollu",
            },
        )
        assert ungated.status_code == 200
        u_body = ungated.json()
        assert u_body["context"]["blocked_chunks"] == 0
        assert "ZETA99" in u_body["answer"]


def test_tanglish_query_over_uploaded_html_and_csv(tmp_path: Path, monkeypatch) -> None:
    _setup_temp_env(tmp_path, monkeypatch)
    build_all()

    with TestClient(app) as client:
        html_bytes = (
            b"<html><body><h1>Physics Notes</h1>"
            b"<p>Snell law relates sine of incidence angle to sine of refraction angle.</p>"
            b"</body></html>"
        )
        up = client.post(
            "/api/upload",
            data={"title": "Optics HTML"},
            files={"audio": ("optics.html", html_bytes, "text/html")},
        )
        assert up.status_code == 200, up.text
        book_id = up.json()["id"]

        ans = client.post(
            "/api/query",
            json={
                "book_id": book_id,
                "question": "Indha doc-la Snell law pathi konjam simple-aa explain pannu",
            },
        )
        assert ans.status_code == 200
        assert "Snell law" in ans.json()["answer"]


def test_cross_lingual_tamil_tanglish_retrieval_and_live_expansion(
    tmp_path: Path, monkeypatch
) -> None:
    from backend.app.services.retrieval import tokenize_query, transliterate_tamil_to_latin

    # 1. Tanglish suffix stemming + Tamil script transliteration helpers
    tokens = tokenize_query("transformerla attentionoda snapeai pathi sollu")
    assert "transformer" in tokens
    assert "attention" in tokens
    assert "snape" in tokens
    assert "hari" in tokenize_query("ஹாரி")

    assert "attenshan" in transliterate_tamil_to_latin("அட்டென்ஷன்").casefold()

    _setup_temp_env(tmp_path, monkeypatch)
    build_all()

    doc_file = tmp_path / "transformer_paper.txt"
    doc_file.write_text(
        "Abstract\nWe propose the Transformer, a network architecture based solely on "
        "attention mechanisms, dispensing with recurrence and convolutions entirely.\n\n"
        "1 Introduction\nRecurrent neural networks limit parallelization across training.\n\n"
        "3.2 Attention\nScaled Dot-Product Attention computes weights from queries and keys.\n",
        encoding="utf-8",
    )
    parsed = parse_document(doc_file)
    assert len(parsed.chapters) == 3
    assert parsed.chapters[0].title == "Abstract"
    assert parsed.chapters[2].title == "3.2 Attention"

    novel_file = tmp_path / "novel.txt"
    novel_file.write_text(
        "CHAPTER ONE: The Boy Who Lived\n" + ("Harry lived with the Dursleys on Privet Drive. " * 2)
        + "\n\nCHAPTER TWO: Diagon Alley\n" + ("Hagrid took Harry to Ollivanders for a wand. " * 2),
        encoding="utf-8",
    )
    novel = parse_document(novel_file)
    assert [ch.title for ch in novel.chapters] == [
        "CHAPTER ONE: The Boy Who Lived",
        "CHAPTER TWO: Diagon Alley",
    ]
    from backend.app.routers.books import build_manifest

    ingest_notes(book_id="novel-2", doc=novel, source_type="note_upload")
    book_novel = db.get_book("novel-2")
    assert book_novel is not None
    manifest_novel = build_manifest(book_novel)
    assert [ch.id for ch in manifest_novel.chapters] == [1, 2]
    assert {c.chapter for c in manifest_novel.chunks} == {1, 2}

    ingest_notes(book_id="paper-1", doc=parsed, source_type="note_upload")

    # 2. Live Sarvam query keyword expansion turns pure Tamil script into English retrieval hits
    import httpx

    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setattr("backend.app.services.sarvam.settings.sarvam_base_url", "https://sarvam.local")

    seen_urls: list[str] = []

    def _mock_post(self, url: str, **kwargs):
        seen_urls.append(url)
        messages = kwargs["json"]["messages"]
        system = messages[0]["content"]
        if "Extract 6 to 10 concise English" in system:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "scaled dot-product attention, queries"}}]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "Transformer-la scaled dot-product attention irukku."
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr("backend.app.services.sarvam.SarvamStudyPipeline._post", _mock_post)

    with TestClient(app) as client:
        resp = client.post(
            "/api/query",
            json={
                "book_id": "paper-1",
                "question": "அட்டென்ஷன் மெக்கானிசம் எப்படி வேலை செய்யுது?",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["context"]["retrieved"]
        assert "Scaled Dot-Product Attention" in data["context"]["retrieved"][0]["text"]
        assert "attention" in data["answer"].casefold()
        assert len(seen_urls) == 2

        # 3. Temporal Gate must STILL hold even when live expansion runs!
        gated = client.post(
            "/api/query",
            json={
                "book_id": "paper-1",
                "question": "அட்டென்ஷன் மெக்கானிசம் எப்படி வேலை செய்யுது?",
                "max_chunk_index": 1,
            },
        )
        assert gated.status_code == 200
        g_data = gated.json()
        assert g_data["context"]["blocked_chunks"] >= 1
        assert all(
            "Scaled Dot-Product Attention" not in ex["text"]
            for ex in g_data["context"]["retrieved"]
        )

        # 4. Prior gated refusal in history must be omitted once sections are unlocked
        unlocked = client.post(
            "/api/query",
            json={
                "book_id": "paper-1",
                "question": "அட்டென்ஷன் மெக்கானிசம் எப்படி வேலை செய்யுது?",
                "history": [
                    {
                        "question": "அட்டென்ஷன் மெக்கானிசம் எப்படி வேலை செய்யுது?",
                        "answer": (
                            "Nee set panna Context Gate section-ku munnadi edhum illa; "
                            "future sections lock aayirukku."
                        ),
                    }
                ],
            },
        )
        assert unlocked.status_code == 200
        assert unlocked.json()["context"]["blocked_chunks"] == 0

