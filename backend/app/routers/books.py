from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter

from backend.app import db
from backend.app.errors import ApiError
from backend.app.schemas import (
    BookManifest,
    BookSummary,
    ChapterMeta,
    ChunkMeta,
    LoreEntry,
    Provenance,
)

router = APIRouter(prefix="/api/books", tags=["books"])


def _book_or_404(book_id: str, connection: sqlite3.Connection | None = None) -> db.BookRecord:
    book = db.get_book(book_id, connection=connection)
    if book is None:
        raise ApiError(404, "book_not_found", f"Book not found: {book_id}")
    return book


def _provenance(book: db.BookRecord) -> Provenance | None:
    if not book.provenance_json:
        return None
    try:
        return Provenance.model_validate(json.loads(book.provenance_json))
    except (ValueError, TypeError):
        return None


@router.get("", response_model=list[BookSummary])
def list_books() -> list[BookSummary]:
    return [
        BookSummary(id=book.id, title=book.title, author=book.author)
        for book in db.list_book_records()
    ]


def build_manifest(
    book: db.BookRecord,
    connection: sqlite3.Connection | None = None,
) -> BookManifest:
    if connection is not None:
        chunk_rows = db.get_chunk_rows(book.id, connection=connection)
        chapter_rows = db.get_chapters(book.id, connection=connection)
    else:
        with db.get_connection() as conn:
            chunk_rows = db.get_chunk_rows(book.id, connection=conn)
            chapter_rows = db.get_chapters(book.id, connection=conn)
    return BookManifest(
        id=book.id,
        title=book.title,
        author=book.author,
        provenance=_provenance(book),
        chapters=[ChapterMeta(id=row.idx, title=row.title) for row in chapter_rows],
        chunks=[
            ChunkMeta(
                id=row["id"],
                chunk_index=row["chunk_index"],
                chapter=row["chapter"],
                text=row["text"],
            )
            for row in chunk_rows
        ],
    )


@router.get("/{book_id}", response_model=BookManifest)
def get_book(book_id: str) -> BookManifest:
    with db.get_connection() as conn:
        book = _book_or_404(book_id, connection=conn)
        return build_manifest(book, connection=conn)


def _lore_to_api(record: db.LoreRecord) -> LoreEntry:
    chunk_ids: list[str] = []
    if record.retrieved_chunk_ids_json:
        try:
            chunk_ids = json.loads(record.retrieved_chunk_ids_json)
        except (ValueError, TypeError):
            chunk_ids = []
    return LoreEntry(
        id=record.id,
        book_id=record.book_id,
        question=record.question,
        answer=record.answer,
        retrieved_chunk_ids=chunk_ids,
        created_at=record.created_at,
    )


@router.get("/{book_id}/lore", response_model=list[LoreEntry])
def get_book_lore(book_id: str) -> list[LoreEntry]:
    _book_or_404(book_id)
    return [_lore_to_api(rec) for rec in db.list_lore_entries(book_id)]


@router.delete("/{book_id}/lore")
def clear_book_lore(book_id: str) -> dict[str, int]:
    _book_or_404(book_id)
    count = db.clear_lore_entries(book_id)
    return {"cleared": count}


@router.delete("/{book_id}/lore/{entry_id}")
def delete_single_lore(book_id: str, entry_id: int) -> dict[str, bool]:
    _book_or_404(book_id)
    deleted = db.delete_lore_entry(book_id, entry_id)
    if not deleted:
        raise ApiError(404, "not_found", f"Lore entry {entry_id} not found")
    return {"deleted": True}
