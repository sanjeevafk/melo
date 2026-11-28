from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.app import db
from backend.app.prompts import split_sentences
from backend.app.services.document import ParsedDocument

MAX_CHUNK_WORDS = 95


@dataclass(frozen=True)
class IngestResult:
    book_id: str
    chunks: int
    words: int


def _chunk_text_block(text: str, max_words: int = MAX_CHUNK_WORDS) -> list[str]:
    """Split a section into coherent study chunks on paragraph and sentence boundaries."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_words = 0

    for para in paragraphs:
        sentences = split_sentences(para.replace("\n", " ")) or [para.replace("\n", " ")]
        for sentence in sentences:
            words_in_sent = len(sentence.split())
            if current and current_words + words_in_sent > max_words:
                chunks.append(" ".join(current))
                current = [sentence]
                current_words = words_in_sent
            else:
                current.append(sentence)
                current_words += words_in_sent
        if current and current_words >= max_words // 2:
            chunks.append(" ".join(current))
            current = []
            current_words = 0

    if current:
        chunks.append(" ".join(current))
    return chunks


def ingest_notes(
    *,
    book_id: str,
    doc: ParsedDocument,
    source_type: str = "note_upload",
    provenance: dict[str, Any] | None = None,
    hotwords: list[str] | None = None,
    db_path: Path | None = None,
) -> IngestResult:
    """Chunk and index a parsed Tamil/English study document into SQLite + FTS5."""
    if source_type not in {"demo_notes", "note_upload"}:
        raise ValueError(f"Unsupported source_type: {source_type}")

    chunk_entries: list[tuple[int, str]] = []
    chapters_meta: list[dict[str, object]] = []
    for ch_idx, chapter in enumerate(doc.chapters, start=1):
        prefix = f"{chapter.title}: " if chapter.title and chapter.title != doc.title else ""
        parts = _chunk_text_block(chapter.text)
        for part_idx, part in enumerate(parts):
            needs_prefix = part_idx == 0 and prefix and not part.startswith(chapter.title)
            text = f"{prefix}{part}" if needs_prefix else part
            chunk_entries.append((ch_idx, text))
        chapters_meta.append({"id": ch_idx, "title": chapter.title})

    if not chunk_entries:
        raise ValueError("No readable text chunks found in document")

    db.init_db(db_path)
    now = datetime.now(UTC).isoformat()
    hotwords_json = json.dumps(hotwords, ensure_ascii=False) if hotwords else None
    provenance_json = json.dumps(provenance, ensure_ascii=False) if provenance else None
    total_words = sum(len(text.split()) for _, text in chunk_entries)

    with db.get_connection(db_path) as connection:
        existing = connection.execute(
            "SELECT id FROM chunks WHERE book_id = ?", (book_id,)
        ).fetchall()
        if existing:
            connection.executemany(
                "DELETE FROM chunks_fts WHERE chunk_id = ?",
                [(row["id"],) for row in existing],
            )
        connection.execute("DELETE FROM books WHERE id = ?", (book_id,))
        connection.execute(
            """
            INSERT INTO books (
              id, title, author, source_type, hotwords_json, provenance_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                book_id,
                doc.title,
                doc.author,
                source_type,
                hotwords_json,
                provenance_json,
                now,
            ),
        )

        chunk_rows = [
            (f"{book_id}:c{index:04d}", book_id, index, chapter_id, chunk_text)
            for index, (chapter_id, chunk_text) in enumerate(chunk_entries)
        ]
        connection.executemany(
            "INSERT INTO chunks (id, book_id, chunk_index, chapter, text) VALUES (?, ?, ?, ?, ?)",
            chunk_rows,
        )
        connection.executemany(
            "INSERT INTO chunks_fts (chunk_id, text) VALUES (?, ?)",
            [(cid, text) for cid, _, _, _, text in chunk_rows],
        )
        connection.commit()
        db.save_chapters(book_id, chapters_meta, db_path, connection=connection)

    return IngestResult(book_id=book_id, chunks=len(chunk_entries), words=total_words)
