from __future__ import annotations

from pathlib import Path

from backend.app import db
from backend.app.config import settings
from backend.app.services.document import parse_document
from backend.app.services.ingest import ingest_notes

DEFAULT_NOTE_ID = "class10-science-ta"


def ingest_default_notes(db_path: Path | None = None) -> None:
    settings.ensure_directories()
    db.init_db(db_path)

    notes_path = settings.tamil_assets_dir / "notes.txt"
    if not notes_path.exists():
        raise SystemExit(f"Bundled Tamil notes not found at {notes_path}")

    doc = parse_document(notes_path, fallback_title="10-ஆம் வகுப்பு அறிவியல் — பாடக்குறிப்புகள்")
    result = ingest_notes(
        book_id=DEFAULT_NOTE_ID,
        doc=doc,
        source_type="demo_notes",
        provenance={"source": "bundled_tamil_science", "license": "CC-BY-4.0"},
        hotwords=["ஒளி எதிரொளிப்பு", "ஸ்நெல் விதி", "ஓம் விதி", "ஒளிச்சேர்க்கை"],
        db_path=db_path,
    )
    print(f"ingested {result.book_id}: {result.chunks} chunks, {result.words} words")


if __name__ == "__main__":
    ingest_default_notes()
