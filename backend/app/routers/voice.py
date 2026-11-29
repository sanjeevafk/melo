from __future__ import annotations

import base64
import json
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from backend.app import db
from backend.app.config import settings
from backend.app.errors import ApiError
from backend.app.prompts import finalize_answer
from backend.app.schemas import HistoryTurn
from backend.app.services.audio import (
    MediaValidationError,
    detect_voice_suffix,
    validate_wav_duration,
)
from backend.app.services.retrieval import resolve_context_with_expansion
from backend.app.services.sarvam import SarvamServiceError, get_pipeline

router = APIRouter(prefix="/api", tags=["voice"])

CHUNK_SIZE = 1024 * 1024
SAMPLE_RATE = 24_000


def _event(payload: dict[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False) + "\n"


def _parse_history(raw: str | None) -> list[HistoryTurn]:
    if not raw:
        return []
    try:
        payload = json.loads(raw)
        turns = [HistoryTurn.model_validate(item) for item in payload]
    except (ValueError, TypeError, ValidationError) as exc:
        raise ApiError(
            400,
            "invalid_history",
            "History must be a JSON array of question/answer turns",
        ) from exc
    if len(turns) > 2:
        raise ApiError(400, "invalid_history", "At most two history turns are allowed")
    return turns


def _book_keywords(book: db.BookRecord) -> list[str]:
    if not book.hotwords_json:
        return []
    try:
        raw = json.loads(book.hotwords_json)
        return [str(item) for item in raw if str(item).strip()] if isinstance(raw, list) else []
    except (ValueError, TypeError):
        return []


def _voice_events(
    book: db.BookRecord,
    audio_path: Path,
    filename: str,
    sample_id: str | None,
    max_chunk_index: int | None,
    history: list[HistoryTurn],
    http_client: httpx.Client | None = None,
) -> Iterator[str]:
    started = time.perf_counter()
    pipeline = get_pipeline(http_client)
    keywords = _book_keywords(book)

    try:
        yield _event({"type": "status", "stage": "transcribing"})
        try:
            transcript = pipeline.transcribe(
                audio_path,
                filename=filename,
                sample_hint=sample_id,
                keywords=keywords,
            )
        except Exception as exc:
            yield _event({"type": "error", "code": "stt_failed", "message": str(exc)})
            yield _event({"type": "done"})
            return
        stt_ms = int((time.perf_counter() - started) * 1000)

        if not transcript.strip():
            yield _event(
                {
                    "type": "error",
                    "code": "mic_empty",
                    "message": "குரல் தெளிவாகப் பதிவாகவில்லை. மீண்டும் முயற்சிக்கவும்.",
                }
            )
            yield _event({"type": "done"})
            return
        yield _event({"type": "transcript", "text": transcript})

        retrieval_started = time.perf_counter()
        context = resolve_context_with_expansion(
            book=book,
            question=transcript,
            max_chunk_index=max_chunk_index,
            recent_turns=[(turn.question, turn.answer) for turn in history],
            expand_fn=None if pipeline.is_fallback else pipeline.expand_query_keywords,
        )
        retrieval_ms = int((time.perf_counter() - retrieval_started) * 1000)
        preview = context.preview.model_dump(mode="json")
        preview["type"] = "context"
        yield _event(preview)

        yield _event({"type": "status", "stage": "thinking"})
        llm_started = time.perf_counter()
        excerpts = [ex.text for ex in context.retrieved_chunks]
        try:
            raw_answer = pipeline.answer_from_notes(
                question=transcript,
                messages=context.prompt,
                excerpts=excerpts,
                blocked_chunks=context.preview.blocked_chunks,
            )
        except SarvamServiceError as exc:
            yield _event({"type": "error", "code": "llm_failed", "message": str(exc)})
            yield _event({"type": "done"})
            return

        llm_ms = int((time.perf_counter() - llm_started) * 1000)
        answer = finalize_answer(raw_answer)
        yield _event({"type": "answer", "text": answer})

        db.create_lore_entry(
            book_id=book.id,
            question=transcript,
            answer=answer,
            retrieved_chunk_ids=[c.chunk_id for c in context.preview.retrieved],
        )

        tts_started = time.perf_counter()
        try:
            wav_bytes = pipeline.synthesize(
                answer,
                question=transcript,
                excerpts=excerpts,
            )
        except SarvamServiceError as exc:
            yield _event({"type": "error", "code": "tts_failed", "message": str(exc)})
            yield _event({"type": "done"})
            return
        tts_ms = int((time.perf_counter() - tts_started) * 1000)

        yield _event(
            {
                "type": "audio",
                "seq": 0,
                "text": answer,
                "wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
                "sample_rate": SAMPLE_RATE,
            }
        )

        timings = {
            "stt_ms": stt_ms,
            "retrieval_ms": retrieval_ms,
            "llm_first_token_ms": llm_ms,
            "tts_first_sentence_ms": tts_ms,
        }
        timings["total_ms"] = sum(timings.values())
        yield _event({"type": "timings", **timings})
        yield _event({"type": "done"})
    finally:
        audio_path.unlink(missing_ok=True)


@router.post("/voice-query")
def voice_query(
    req: Request,
    audio: UploadFile = File(...),
    book_id: str = Form(...),
    max_chunk_index: int | None = Form(default=None, ge=0),
    history: str | None = Form(default=None),
    sample_id: str | None = Form(default=None),
) -> StreamingResponse:
    book = db.get_book(book_id)
    if book is None:
        raise ApiError(404, "book_not_found", f"Notes not found: {book_id}")
    turns = _parse_history(history)

    filename = audio.filename or "question.wav"
    try:
        suffix = detect_voice_suffix(filename, audio.content_type)
    except MediaValidationError as exc:
        raise ApiError(400, exc.code, exc.message) from exc

    descriptor, name = tempfile.mkstemp(prefix="melo-voice-", suffix=suffix)
    path = Path(name)
    size = 0
    try:
        with os.fdopen(descriptor, "wb") as temporary:
            while chunk := audio.file.read(CHUNK_SIZE):
                size += len(chunk)
                if size > settings.max_voice_bytes:
                    raise MediaValidationError("clip_too_large", "Voice clip exceeds 2 MB")
                temporary.write(chunk)
        if size == 0:
            raise MediaValidationError("mic_empty", "No audio was recorded")
        if suffix == ".wav" and not (settings.is_fallback and sample_id):
            validate_wav_duration(path, settings.max_voice_duration_ms)
    except MediaValidationError as exc:
        path.unlink(missing_ok=True)
        status = 413 if exc.code == "clip_too_large" else 400
        raise ApiError(status, exc.code, exc.message) from exc
    except Exception:
        path.unlink(missing_ok=True)
        raise

    return StreamingResponse(
        _voice_events(
            book,
            path,
            filename,
            sample_id,
            max_chunk_index,
            turns,
            getattr(req.app.state, "http_client", None),
        ),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
