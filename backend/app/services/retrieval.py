from __future__ import annotations

import math
import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.app import db
from backend.app.prompts import render_prompt
from backend.app.schemas import ContextPreview, RetrievedExcerpt

FINAL_K = 4
CANDIDATE_K = 15

# Split only on whitespace and punctuation so Tamil vowel signs and pulli stay attached.
_TOKEN_RE = re.compile(r"[^\s.,;:!?()\[\]{}\"'`<>/\\|+=*&^%$#@~—–-]+")
_WS_RE = re.compile(r"\s+")
_TAMIL_STOPWORDS = frozenset(
    {
        "என்ன",
        "என்றால்",
        "எப்படி",
        "ஏன்",
        "எங்கே",
        "எது",
        "யார்",
        "ஆகும்",
        "உள்ள",
        "உள்ளன",
        "மற்றும்",
        "அல்லது",
        "ஒரு",
        "இந்த",
        "அந்த",
        "இது",
        "அது",
        "பற்றி",
        "கூறு",
        "விளக்கு",
        "what",
        "who",
        "whom",
        "whose",
        "where",
        "when",
        "why",
        "how",
        "which",
        "is",
        "the",
        "a",
        "an",
        "are",
        "was",
        "were",
        "am",
        "be",
        "been",
        "being",
        "do",
        "does",
        "did",
        "has",
        "have",
        "had",
        "can",
        "could",
        "will",
        "would",
        "should",
        "may",
        "might",
        "and",
        "or",
        "of",
        "in",
        "on",
        "at",
        "by",
        "from",
        "with",
        "as",
        "to",
        "for",
        "about",
        "tell",
        "me",
        "describe",
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "they",
        "them",
        "their",
        "he",
        "she",
        "his",
        "her",
        "enna",
        "epdi",
        "yen",
        "enga",
        "ethu",
        "yaar",
        "sollu",
        "sollunga",
        "pannu",
        "panna",
        "irukku",
        "iruka",
        "illa",
        "pathi",
        "indha",
        "andha",
        "idhu",
        "adhu",
        "idha",
        "adha",
        "konjam",
        "simple",
        "explain",
        "summary",
        "meaning",
        "please",
        "bro",
    }
)


_TANGLISH_SUFFIXES = (
    "ukkaaga",
    "ukkaga",
    "pathina",
    "aagudhu",
    "irukku",
    "kitta",
    "kulla",
    "kku",
    "oda",
    "nga",
    "la",
    "ku",
    "ai",
    "nu",
    "na",
)

_TAMIL_VOWELS = {
    "அ": "a",
    "ஆ": "a",
    "இ": "i",
    "ஈ": "i",
    "உ": "u",
    "ஊ": "u",
    "எ": "e",
    "ஏ": "e",
    "ஐ": "ai",
    "ஒ": "o",
    "ஓ": "o",
    "ஔ": "au",
}
_TAMIL_MATRAS = {
    "ா": "a",
    "ி": "i",
    "ீ": "i",
    "ு": "u",
    "ூ": "u",
    "ெ": "e",
    "ே": "e",
    "ை": "ai",
    "ொ": "o",
    "ோ": "o",
    "ௌ": "au",
    "்": "",
}
_TAMIL_CONSONANTS = {
    "க": "k",
    "ங": "ng",
    "ச": "ch",
    "ஞ": "nj",
    "ட": "t",
    "ண": "n",
    "த": "th",
    "ந": "n",
    "ன": "n",
    "ப": "p",
    "ம": "m",
    "ய": "y",
    "ர": "r",
    "ற": "r",
    "ல": "l",
    "ள": "l",
    "ழ": "zh",
    "வ": "v",
    "ஜ": "j",
    "ஷ": "sh",
    "ஸ": "s",
    "ஹ": "h",
}


def has_tamil_script(text: str) -> bool:
    """Return True if text contains Tamil Unicode script."""
    return any("\u0B80" <= ch <= "\u0BFF" for ch in text)


def transliterate_tamil_to_latin(text: str) -> str:
    """Convert Tamil Unicode words to phonetic Latin approximation for cross-script matching."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "ஃ" and i + 1 < n and text[i + 1] == "ப":
            base = "f"
            i += 1
        elif ch in _TAMIL_CONSONANTS:
            base = _TAMIL_CONSONANTS[ch]
        elif ch in _TAMIL_VOWELS:
            out.append(_TAMIL_VOWELS[ch])
            i += 1
            continue
        elif ch == "ஃ":
            out.append("h")
            i += 1
            continue
        else:
            out.append(ch)
            i += 1
            continue

        nxt = text[i + 1] if i + 1 < n else ""
        if nxt in _TAMIL_MATRAS:
            out.append(base + _TAMIL_MATRAS[nxt])
            i += 2
        else:
            out.append(base + "a")
            i += 1
    return "".join(out)


def _tanglish_stem(token: str) -> str | None:
    if not token.isascii() or len(token) < 5:
        return None
    for suffix in _TANGLISH_SUFFIXES:
        if token.endswith(suffix):
            stem = token[: -len(suffix)]
            if len(stem) >= 3 and stem not in _TAMIL_STOPWORDS:
                return stem
    return None


def tokenize_unicode(text: str) -> list[str]:
    """Tokenize Tamil and Latin text without splitting combining vowel signs."""
    tokens = [tok.casefold() for tok in _TOKEN_RE.findall(text)]
    filtered = [tok for tok in tokens if len(tok) > 1 and tok not in _TAMIL_STOPWORDS]
    return filtered or [tok for tok in tokens if len(tok) > 1]


def tokenize_query(text: str) -> list[str]:
    """Tokenize a query with Tanglish suffix stemming and Tamil phonetic fallback."""
    tokens = tokenize_unicode(text)
    expanded: list[str] = list(tokens)
    if has_tamil_script(text):
        expanded.extend(tokenize_unicode(transliterate_tamil_to_latin(text)))
    for tok in list(expanded):
        stem = _tanglish_stem(tok)
        if stem:
            expanded.append(stem)
    return list(dict.fromkeys(expanded))


def char_ngrams(text: str, n: int = 3) -> Counter[str]:
    """Build character n-grams to capture Tamil agglutinative suffixes."""
    cleaned = _WS_RE.sub(" ", text.casefold()).strip()
    if len(cleaned) < n:
        return Counter({cleaned: 1}) if cleaned else Counter()
    return Counter(cleaned[i : i + n] for i in range(len(cleaned) - n + 1))


@dataclass(frozen=True)
class ContextResult:
    preview: ContextPreview
    prompt: list[dict[str, str]]
    retrieved_chunks: list[RetrievedExcerpt]


def _bm25_scores(
    chunk_ids: list[str],
    doc_tokens: list[list[str]],
    query_tokens: list[str],
) -> dict[str, float]:
    if not chunk_ids or not query_tokens:
        return {}
    avg_len = sum(len(toks) for toks in doc_tokens) / max(1, len(doc_tokens))
    df: Counter[str] = Counter()
    for toks in doc_tokens:
        for tok in set(toks):
            df[tok] += 1

    n_docs = len(chunk_ids)
    k1 = 1.5
    b = 0.75
    scores: dict[str, float] = {}
    q_counts = Counter(query_tokens)

    for cid, toks in zip(chunk_ids, doc_tokens, strict=True):
        tf = Counter(toks)
        dl = len(toks) or 1
        score = 0.0
        for term, qf in q_counts.items():
            freq = tf.get(term)
            if not freq:
                continue
            idf = math.log(1.0 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
            denom = freq + k1 * (1.0 - b + b * (dl / avg_len))
            score += qf * idf * (freq * (k1 + 1.0)) / max(1e-9, denom)
        if score > 0.0:
            scores[cid] = score
    return scores


def _ngram_cosine_scores(
    chunk_ids: list[str],
    texts: list[str],
    question: str,
) -> dict[str, float]:
    q_vec = char_ngrams(question, n=3)
    if not q_vec or not chunk_ids:
        return {}
    q_norm = math.sqrt(sum(v * v for v in q_vec.values()))
    if q_norm == 0.0:
        return {}

    scores: dict[str, float] = {}
    for cid, text in zip(chunk_ids, texts, strict=True):
        d_vec = char_ngrams(text, n=3)
        if not d_vec:
            continue
        dot = sum(v * d_vec[k] for k, v in q_vec.items() if k in d_vec)
        if dot <= 0:
            continue
        d_norm = math.sqrt(sum(v * v for v in d_vec.values()))
        sim = dot / (q_norm * d_norm)
        if sim > 0.0:
            scores[cid] = sim
    return scores


def _fts_scores(
    book_id: str,
    query_tokens: list[str],
    max_chunk_index: int | None = None,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> dict[str, float]:
    if not query_tokens:
        return {}
    safe_terms = [
        cleaned for tok in dict.fromkeys(query_tokens) if (cleaned := tok.replace('"', ""))
    ]
    if not safe_terms:
        return {}
    fts_query = " OR ".join(f'"{term}"' for term in safe_terms)
    rows = db.fts_search(
        book_id,
        fts_query,
        max_chunk_index=max_chunk_index,
        limit=CANDIDATE_K,
        db_path=db_path,
        connection=connection,
    )
    return {str(row["chunk_id"]): float(row["score"]) for row in rows}


def retrieve_note_excerpts(
    book_id: str,
    rows: list[sqlite3.Row],
    question: str,
    max_chunk_index: int | None = None,
    k: int = FINAL_K,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> list[RetrievedExcerpt]:
    if not rows or not question.strip():
        return []

    # Structure-of-Arrays extraction avoids per-chunk dataclass churn on retrieval.
    chunk_ids = [str(row["id"]) for row in rows]
    texts = [str(row["text"]) for row in rows]
    order_index = {str(row["id"]): int(row["chunk_index"]) for row in rows}
    text_by_id = dict(zip(chunk_ids, texts, strict=True))
    doc_tokens = [tokenize_unicode(text) for text in texts]

    query_tokens = tokenize_query(question)
    clean_query = " ".join(query_tokens) or question
    ngram_query = (
        f"{clean_query} {transliterate_tamil_to_latin(clean_query)}"
        if has_tamil_script(question)
        else clean_query
    )
    bm25 = _bm25_scores(chunk_ids, doc_tokens, query_tokens)
    ngram = _ngram_cosine_scores(chunk_ids, texts, ngram_query)
    fts = _fts_scores(
        book_id,
        query_tokens,
        max_chunk_index=max_chunk_index,
        db_path=db_path,
        connection=connection,
    )

    bm25_ranked = sorted(bm25, key=lambda cid: -bm25[cid])
    ngram_ranked = sorted(ngram, key=lambda cid: -ngram[cid])
    fts_ranked = sorted(fts, key=lambda cid: -fts[cid])

    rrf_k = 30
    fused: dict[str, float] = {}
    for rank, cid in enumerate(bm25_ranked, start=1):
        fused[cid] = fused.get(cid, 0.0) + 1.2 / (rrf_k + rank)
    for rank, cid in enumerate(ngram_ranked, start=1):
        fused[cid] = fused.get(cid, 0.0) + 1.0 / (rrf_k + rank)
    for rank, cid in enumerate(fts_ranked, start=1):
        fused[cid] = fused.get(cid, 0.0) + 0.8 / (rrf_k + rank)

    ordered = sorted(fused, key=lambda cid: (-fused[cid], order_index[cid]))
    bm25_ranks = {cid: i for i, cid in enumerate(bm25_ranked, start=1)}
    ngram_ranks = {cid: i for i, cid in enumerate(ngram_ranked, start=1)}
    fts_ranks = {cid: i for i, cid in enumerate(fts_ranked, start=1)}

    results: list[RetrievedExcerpt] = []
    for cid in ordered[:k]:
        if bm25.get(cid, 0.0) <= 0.0 and ngram.get(cid, 0.0) < 0.25 and fts.get(cid, 0.0) <= 0.0:
            continue
        results.append(
            RetrievedExcerpt(
                chunk_id=cid,
                text=text_by_id[cid],
                rrf_score=round(fused[cid], 6),
                vector_score=round(ngram[cid], 4) if cid in ngram else None,
                vector_rank=ngram_ranks.get(cid),
                fts_score=round(bm25[cid], 4) if cid in bm25 else fts.get(cid),
                fts_rank=bm25_ranks.get(cid) or fts_ranks.get(cid),
            )
        )
    return results


def build_context(
    book: db.BookRecord,
    question: str = "",
    max_chunk_index: int | None = None,
    recent_turns: list[tuple[str, str]] | None = None,
    search_query: str | None = None,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> ContextResult:
    rows = db.get_chunk_rows(
        book.id,
        max_chunk_index=max_chunk_index,
        db_path=db_path,
        connection=connection,
    )
    total_chunks = (
        db.count_chunks(book.id, db_path=db_path, connection=connection)
        if max_chunk_index is not None
        else len(rows)
    )
    blocked_chunks = max(0, total_chunks - len(rows))
    retrieved = retrieve_note_excerpts(
        book_id=book.id,
        rows=rows,
        question=(search_query or "").strip() or question,
        max_chunk_index=max_chunk_index,
        k=FINAL_K,
        db_path=db_path,
        connection=connection,
    )
    history = (recent_turns or [])[-2:]
    prompt = render_prompt(
        book=book,
        retrieved=retrieved,
        question=question,
        recent_turns=history,
        blocked_chunks=blocked_chunks,
        cutoff_index=max_chunk_index,
    )
    return ContextResult(
        preview=ContextPreview(
            retrieved=retrieved,
            cutoff_index=max_chunk_index,
            blocked_chunks=blocked_chunks,
        ),
        prompt=prompt,
        retrieved_chunks=retrieved,
    )


def resolve_context_with_expansion(
    *,
    book: db.BookRecord,
    question: str,
    max_chunk_index: int | None = None,
    recent_turns: list[tuple[str, str]] | None = None,
    expand_fn: Callable[[str, str], str] | None = None,
    db_path: Path | None = None,
    connection: sqlite3.Connection | None = None,
) -> ContextResult:
    """Build context and expand Tamil/Tanglish queries to English keywords if needed."""
    result = build_context(
        book=book,
        question=question,
        max_chunk_index=max_chunk_index,
        recent_turns=recent_turns,
        db_path=db_path,
        connection=connection,
    )
    if expand_fn is not None:
        expanded = expand_fn(question, book.title).strip()
        if expanded:
            result = build_context(
                book=book,
                question=question,
                search_query=f"{question} {expanded}",
                max_chunk_index=max_chunk_index,
                recent_turns=recent_turns,
                db_path=db_path,
                connection=connection,
            )
    return result
