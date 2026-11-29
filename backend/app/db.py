from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from backend.app.config import settings

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS books (
  id              TEXT PRIMARY KEY,
  title           TEXT NOT NULL,
  author          TEXT,
  source_type     TEXT NOT NULL CHECK (source_type IN ('demo_notes', 'note_upload')),
  hotwords_json   TEXT,
  provenance_json TEXT,
  created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
  id          TEXT PRIMARY KEY,
  book_id     TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  chunk_index INTEGER NOT NULL,
  chapter     INTEGER,
  text        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunks_book ON chunks(book_id, chunk_index);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  chunk_id UNINDEXED,
  text,
  tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS lore_entries (
  id                       INTEGER PRIMARY KEY AUTOINCREMENT,
  book_id                  TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  question                 TEXT NOT NULL,
  answer                   TEXT NOT NULL,
  retrieved_chunk_ids_json TEXT,
  created_at               TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_lore_book ON lore_entries(book_id, id);

CREATE TABLE IF NOT EXISTS chapters (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  idx     INTEGER NOT NULL,
  title   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chapters_book ON chapters(book_id, idx);
"""


@dataclass(frozen=True)
class BookRecord:
    id: str
    title: str
    author: str | None
    source_type: str
    hotwords_json: str | None
    provenance_json: str | None


@dataclass(frozen=True)
class LoreRecord:
    id: int
    book_id: str
    question: str
    answer: str
    retrieved_chunk_ids_json: str | None
    created_at: str


@dataclass(frozen=True)
class ChapterRecord:
    id: int
    book_id: str
    idx: int
    title: str


def _lore_from_row(row: sqlite3.Row) -> LoreRecord:
    return LoreRecord(
        id=int(row["id"]),
        book_id=str(row["book_id"]),
        question=str(row["question"]),
        answer=str(row["answer"]),
        retrieved_chunk_ids_json=row["retrieved_chunk_ids_json"],
        created_at=str(row["created_at"]),
    )


def _book_from_row(row: sqlite3.Row) -> BookRecord:
    return BookRecord(
        id=str(row["id"]),
        title=str(row["title"]),
        author=row["author"],
        source_type=str(row["source_type"]),
        hotwords_json=row["hotwords_json"],
        provenance_json=row["provenance_json"],
    )


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA synchronous = NORMAL")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


@contextmanager
def get_connection(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    connection = connect(db_path)
    try:
        yield connection
    finally:
        connection.close()


@contextmanager
def _use_connection(
    connection: sqlite3.Connection | None = None,
    db_path: Path | None = None,
) -> Iterator[sqlite3.Connection]:
    if connection is not None:
        yield connection
        return
    with get_connection(db_path) as owned:
        yield owned


def _migrate_legacy_tables(connection: sqlite3.Connection) -> None:
    """Drop legacy audiobook tables/columns from pre-audit SQLite databases."""
    columns = {
        str(row["name"])
        for row in connection.execute("PRAGMA table_info(books)").fetchall()
    }
    if not columns or "default_mode" not in columns:
        connection.execute("DROP TABLE IF EXISTS words")
        connection.execute("DROP TABLE IF EXISTS ingest_jobs")
        return

    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        for old_idx in ("idx_chunks_book_time", "idx_lore_book_time", "idx_chapters_book"):
            connection.execute(f"DROP INDEX IF EXISTS {old_idx}")
        connection.execute("DROP TABLE IF EXISTS words")
        connection.execute("DROP TABLE IF EXISTS ingest_jobs")
        connection.execute("ALTER TABLE books RENAME TO _legacy_books")
        connection.execute("ALTER TABLE chunks RENAME TO _legacy_chunks")
        connection.execute("ALTER TABLE lore_entries RENAME TO _legacy_lore")
        connection.execute("ALTER TABLE chapters RENAME TO _legacy_chapters")
        connection.executescript(SCHEMA_SQL)

        connection.execute(
            """
            INSERT INTO books (
              id, title, author, source_type, hotwords_json, provenance_json, created_at
            )
            SELECT id, title, author, source_type, hotwords_json, provenance_json, created_at
            FROM _legacy_books
            WHERE source_type IN ('demo_notes', 'note_upload')
            """
        )
        connection.execute(
            """
            INSERT INTO chunks (id, book_id, chunk_index, chapter, text)
            SELECT c.id, c.book_id, c.chunk_index, c.chapter, c.text
            FROM _legacy_chunks c
            JOIN books b ON b.id = c.book_id
            """
        )
        connection.execute(
            """
            INSERT INTO chapters (id, book_id, idx, title)
            SELECT ch.id, ch.book_id, ch.idx, ch.title
            FROM _legacy_chapters ch
            JOIN books b ON b.id = ch.book_id
            """
        )
        connection.execute(
            """
            INSERT INTO lore_entries (
              id, book_id, question, answer, retrieved_chunk_ids_json, created_at
            )
            SELECT l.id, l.book_id, l.question, l.answer, l.retrieved_chunk_ids_json, l.created_at
            FROM _legacy_lore l
            JOIN books b ON b.id = l.book_id
            """
        )
        connection.execute(
            "DELETE FROM chunks_fts WHERE chunk_id NOT IN (SELECT id FROM chunks)"
        )
        for tbl in ("_legacy_chapters", "_legacy_lore", "_legacy_chunks", "_legacy_books"):
            connection.execute(f"DROP TABLE IF EXISTS {tbl}")
        connection.commit()
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def init_db(db_path: Path | None = None) -> None:
    with connect(db_path) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        _migrate_legacy_tables(connection)
        connection.executescript(SCHEMA_SQL)
        connection.commit()


def db_health(db_path: Path | None = None) -> bool:
    path = db_path or settings.db_path
    if not path.exists():
        return False
    try:
        with get_connection(path) as connection:
            connection.execute("SELECT 1").fetchone()
            row = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='books'"
            ).fetchone()
            return row is not None
    except sqlite3.Error:
        return False


def book_count(db_path: Path | None = None) -> int:
    with get_connection(db_path) as connection:
        row = connection.execute("SELECT COUNT(*) FROM books").fetchone()
        return int(row[0]) if row else 0


def list_book_records(db_path: Path | None = None) -> list[BookRecord]:
    with get_connection(db_path) as connection:
        rows = connection.execute(
            """
            SELECT id, title, author, source_type, hotwords_json, provenance_json
            FROM books
            ORDER BY created_at ASC, id ASC
            """
        ).fetchall()
    return [_book_from_row(row) for row in rows]


def get_book(
    book_id: str,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> BookRecord | None:
    with _use_connection(connection, db_path) as conn:
        row = conn.execute(
            """
            SELECT id, title, author, source_type, hotwords_json, provenance_json
            FROM books
            WHERE id = ?
            """,
            (book_id,),
        ).fetchone()
    return _book_from_row(row) if row else None


def get_chunk_rows(
    book_id: str,
    max_chunk_index: int | None = None,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT id, chunk_index, chapter, text FROM chunks WHERE book_id = ?"
    params: list[object] = [book_id]
    if max_chunk_index is not None:
        sql += " AND chunk_index <= ?"
        params.append(max_chunk_index)
    sql += " ORDER BY chunk_index ASC"
    with _use_connection(connection, db_path) as conn:
        return conn.execute(sql, params).fetchall()


def count_chunks(
    book_id: str,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> int:
    with _use_connection(connection, db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE book_id = ?", (book_id,)
        ).fetchone()
    return int(row[0]) if row else 0


def fts_search(
    book_id: str,
    query: str,
    max_chunk_index: int | None = None,
    limit: int = 20,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> list[sqlite3.Row]:
    if not query.strip():
        return []
    clauses = ["c.book_id = ?", "chunks_fts MATCH ?"]
    params: list[object] = [book_id, query]
    if max_chunk_index is not None:
        clauses.append("c.chunk_index <= ?")
        params.append(max_chunk_index)
    params.append(limit)
    sql = f"""
        SELECT c.id AS chunk_id, (-bm25(chunks_fts)) AS score
        FROM chunks_fts
        JOIN chunks c ON c.id = chunks_fts.chunk_id
        WHERE {' AND '.join(clauses)}
        ORDER BY bm25(chunks_fts) ASC
        LIMIT ?
    """
    try:
        with _use_connection(connection, db_path) as conn:
            return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def create_lore_entry(
    book_id: str,
    question: str,
    answer: str,
    retrieved_chunk_ids: list[str] | None = None,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> LoreRecord:
    now = datetime.now(UTC).isoformat()
    chunk_ids_json = json.dumps(retrieved_chunk_ids or [], ensure_ascii=False)
    with _use_connection(connection, db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO lore_entries (
              book_id, question, answer, retrieved_chunk_ids_json, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (book_id, question, answer, chunk_ids_json, now),
        )
        row_id = int(cursor.lastrowid or 0)
        conn.commit()
        row = conn.execute(
            """
            SELECT id, book_id, question, answer, retrieved_chunk_ids_json, created_at
            FROM lore_entries
            WHERE id = ?
            """,
            (row_id,),
        ).fetchone()
    assert row is not None
    return _lore_from_row(row)


def list_lore_entries(book_id: str, db_path: Path | None = None) -> list[LoreRecord]:
    with get_connection(db_path) as connection:
        rows = connection.execute(
            """
            SELECT id, book_id, question, answer, retrieved_chunk_ids_json, created_at
            FROM lore_entries
            WHERE book_id = ?
            ORDER BY id DESC
            """,
            (book_id,),
        ).fetchall()
    return [_lore_from_row(row) for row in rows]


def delete_lore_entry(book_id: str, lore_id: int, db_path: Path | None = None) -> bool:
    with get_connection(db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM lore_entries WHERE book_id = ? AND id = ?",
            (book_id, lore_id),
        )
        connection.commit()
        return cursor.rowcount > 0


def clear_lore_entries(book_id: str, db_path: Path | None = None) -> int:
    with get_connection(db_path) as connection:
        cursor = connection.execute("DELETE FROM lore_entries WHERE book_id = ?", (book_id,))
        connection.commit()
        return int(cursor.rowcount)


def save_chapters(
    book_id: str,
    chapters: list[dict[str, object]],
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> None:
    with _use_connection(connection, db_path) as conn:
        conn.execute("DELETE FROM chapters WHERE book_id = ?", (book_id,))
        conn.executemany(
            "INSERT INTO chapters (book_id, idx, title) VALUES (?, ?, ?)",
            [
                (
                    book_id,
                    int(ch.get("id", idx)),  # type: ignore[arg-type]
                    str(ch.get("title", f"Section {idx}")),
                )
                for idx, ch in enumerate(chapters, start=1)
            ],
        )
        conn.commit()


def get_chapters(
    book_id: str,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> list[ChapterRecord]:
    with _use_connection(connection, db_path) as conn:
        rows = conn.execute(
            "SELECT id, book_id, idx, title FROM chapters WHERE book_id = ? ORDER BY idx ASC",
            (book_id,),
        ).fetchall()
    return [
        ChapterRecord(
            id=int(row["id"]),
            book_id=str(row["book_id"]),
            idx=int(row["idx"]),
            title=str(row["title"]),
        )
        for row in rows
    ]
