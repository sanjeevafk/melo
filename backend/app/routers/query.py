from __future__ import annotations

import time

from fastapi import APIRouter, Request

from backend.app import db
from backend.app.errors import ApiError
from backend.app.prompts import finalize_answer
from backend.app.schemas import QueryRequest, QueryResponse
from backend.app.services.retrieval import resolve_context_with_expansion
from backend.app.services.sarvam import SarvamServiceError, get_pipeline

router = APIRouter(prefix="/api", tags=["query"])


@router.post("/query", response_model=QueryResponse)
def query(req: Request, request: QueryRequest) -> QueryResponse:
    started = time.perf_counter()
    history = [(turn.question, turn.answer) for turn in request.history]
    pipeline = get_pipeline(getattr(req.app.state, "http_client", None))
    with db.get_connection() as conn:
        book = db.get_book(request.book_id, connection=conn)
        if book is None:
            raise ApiError(404, "book_not_found", f"Notes not found: {request.book_id}")
        result = resolve_context_with_expansion(
            book=book,
            question=request.question,
            max_chunk_index=request.max_chunk_index,
            recent_turns=history,
            expand_fn=None if pipeline.is_fallback else pipeline.expand_query_keywords,
            connection=conn,
        )
    retrieval_ms = int((time.perf_counter() - started) * 1000)

    llm_started = time.perf_counter()
    excerpts = [ex.text for ex in result.retrieved_chunks]
    try:
        raw_answer = pipeline.answer_from_notes(
            question=request.question,
            messages=result.prompt,
            excerpts=excerpts,
            blocked_chunks=result.preview.blocked_chunks,
        )
    except SarvamServiceError as exc:
        raise ApiError(502, "llm_failed", str(exc)) from exc
    llm_ms = int((time.perf_counter() - llm_started) * 1000)
    total_ms = int((time.perf_counter() - started) * 1000)
    answer = finalize_answer(raw_answer)

    db.create_lore_entry(
        book_id=request.book_id,
        question=request.question,
        answer=answer,
        retrieved_chunk_ids=[c.chunk_id for c in result.preview.retrieved],
    )

    return QueryResponse(
        answer=answer,
        context=result.preview,
        timings={
            "retrieval_ms": retrieval_ms,
            "llm_first_token_ms": llm_ms,
            "total_ms": total_ms,
        },
    )
