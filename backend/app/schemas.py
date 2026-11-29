from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ProviderStatus = Literal["fallback", "sarvam", "missing"]
DbStatus = Literal["ready", "error"]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Provenance(ApiModel):
    source: str
    license: str
    narrator: str | None = None
    generated_at: str | None = None
    source_url: str | None = None


class ChunkMeta(ApiModel):
    id: str
    chunk_index: int = 0
    chapter: int | None
    text: str


class ChapterMeta(ApiModel):
    id: int
    title: str


class BookSummary(ApiModel):
    id: str
    title: str
    author: str | None


class BookManifest(ApiModel):
    id: str
    title: str
    author: str | None
    provenance: Provenance | None
    chapters: list[ChapterMeta] = Field(default_factory=list)
    chunks: list[ChunkMeta]


class RetrievedExcerpt(ApiModel):
    chunk_id: str
    text: str
    rrf_score: float
    vector_score: float | None = None
    vector_rank: int | None = None
    fts_score: float | None = None
    fts_rank: int | None = None


class ContextPreview(ApiModel):
    retrieved: list[RetrievedExcerpt]
    cutoff_index: int | None = None
    blocked_chunks: int = 0


class HistoryTurn(ApiModel):
    question: str
    answer: str


class QueryRequest(ApiModel):
    book_id: str
    question: str = Field(min_length=1)
    max_chunk_index: int | None = Field(default=None, ge=0)
    history: list[HistoryTurn] = Field(default_factory=list, max_length=2)


class QueryTimings(ApiModel):
    retrieval_ms: int
    llm_first_token_ms: int
    total_ms: int


class QueryResponse(ApiModel):
    answer: str
    context: ContextPreview
    timings: QueryTimings


class LoreEntry(ApiModel):
    id: int
    book_id: str
    question: str
    answer: str
    retrieved_chunk_ids: list[str] = Field(default_factory=list)
    created_at: str


class TTSRequest(ApiModel):
    text: str = Field(min_length=1, max_length=1200)
    voice: str | None = None


class SampleItem(ApiModel):
    id: str
    title_ta: str
    question_ta: str
    audio_url: str


class HealthResponse(ApiModel):
    ready: bool
    mode: Literal["fallback", "live"]
    language: str
    subject: str
    models: dict[str, ProviderStatus]
    db: DbStatus
