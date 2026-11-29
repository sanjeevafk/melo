from __future__ import annotations

import os
import tempfile
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, Form, UploadFile

from backend.app import db
from backend.app.config import settings
from backend.app.errors import ApiError
from backend.app.routers.books import build_manifest
from backend.app.schemas import BookManifest
from backend.app.services.audio import detect_upload_suffix
from backend.app.services.document import parse_document
from backend.app.services.ingest import ingest_notes

router = APIRouter(prefix="/api", tags=["upload"])

CHUNK_SIZE = 1024 * 1024


@router.post("/upload", response_model=BookManifest)
def upload_notes(
    audio: UploadFile = File(...),
    title: str | None = Form(default=None, max_length=200),
) -> BookManifest:
    filename = audio.filename or ""
    suffix = detect_upload_suffix(filename, audio.content_type)
    if suffix is None:
        raise ApiError(
            400,
            "unsupported_format",
            "Upload a document in .pdf, .docx, .txt, .md, .epub, .html, or .csv format",
        )

    book_id = uuid4().hex
    descriptor, tmp_name = tempfile.mkstemp(prefix="melo-upload-", suffix=suffix)
    tmp_path = Path(tmp_name)
    size = 0

    try:
        with os.fdopen(descriptor, "wb") as output:
            while chunk := audio.file.read(CHUNK_SIZE):
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    raise ApiError(
                        413,
                        "upload_too_large",
                        f"Upload exceeds {settings.max_upload_bytes // 1024 // 1024} MB",
                    )
                output.write(chunk)

        if size == 0:
            raise ApiError(400, "mic_empty", "The uploaded file is empty")

        title_clean = (title or "").strip() or Path(filename).stem or "Uploaded notes"
        doc = parse_document(tmp_path, fallback_title=title_clean)
        ingest_notes(
            book_id=book_id,
            doc=doc,
            source_type="note_upload",
            provenance={"source": "student_upload", "license": "user_provided"},
        )
    except ApiError:
        raise
    except ValueError as exc:
        raise ApiError(400, "invalid_notes", str(exc)) from exc
    except Exception as exc:
        raise ApiError(500, "upload_failed", str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)

    with db.get_connection() as conn:
        book = db.get_book(book_id, connection=conn)
        if book is None:
            raise ApiError(500, "upload_failed", "Uploaded notes could not be loaded")
        return build_manifest(book, connection=conn)
