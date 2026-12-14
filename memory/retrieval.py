"""Semantic (pgvector), keyword (Postgres FTS OR), and hybrid (RRF k=60) retrieval."""

from __future__ import annotations

import math
import re
from typing import Literal

from sqlalchemy import text
from sqlalchemy.engine import Engine

from memory.embeddings import EmbedderProtocol, get_embedder
from memory.schemas import HistoricalIncidentRecord, RetrievalResult

RetrievalMode = Literal["semantic", "keyword", "hybrid"]

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_-]{3,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "are",
        "was",
        "were",
        "has",
        "have",
        "not",
        "but",
        "all",
        "into",
        "over",
        "under",
        "after",
        "during",
        "service",
    }
)


def extract_or_tsquery(query: str) -> str:
    tokens: list[str] = []
    seen: set[str] = set()
    for match in _TOKEN_RE.findall(query.lower()):
        clean = re.sub(r"[^a-z0-9]", "", match)
        if len(clean) >= 3 and clean not in _STOPWORDS and clean not in seen:
            seen.add(clean)
            tokens.append(clean)
    if not tokens:
        fallback = [re.sub(r"[^a-z0-9]", "", t) for t in _TOKEN_RE.findall(query.lower())]
        tokens = [t for t in fallback if t][:8]
    return " | ".join(tokens[:24])


def reciprocal_rank_fusion(
    semantic_results: list[RetrievalResult],
    keyword_results: list[RetrievalResult],
    *,
    k: int = 5,
    rrf_k: int = 60,
) -> list[RetrievalResult]:
    scores: dict[str, float] = {}
    items: dict[str, RetrievalResult] = {}
    matched_by_slug: dict[str, set[str]] = {}

    for rank, item in enumerate(semantic_results, start=1):
        scores[item.slug] = scores.get(item.slug, 0.0) + 1.0 / (rrf_k + rank)
        items[item.slug] = item
        matched_by_slug.setdefault(item.slug, set()).update(item.matched_fields or ["embedding"])

    for rank, item in enumerate(keyword_results, start=1):
        scores[item.slug] = scores.get(item.slug, 0.0) + 1.0 / (rrf_k + rank)
        items.setdefault(item.slug, item)
        matched_by_slug.setdefault(item.slug, set()).update(item.matched_fields or ["search_tsv"])

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:k]
    return [
        items[slug].model_copy(
            update={
                "score": round(score, 6),
                "mode": "hybrid",
                "matched_fields": sorted(matched_by_slug.get(slug, set())),
            }
        )
        for slug, score in ranked
    ]


class PostgresIncidentRetriever:
    """Queries PostgreSQL historical_incidents using pgvector cosine and FTS OR ranking."""

    def __init__(self, engine: Engine, embedder: EmbedderProtocol | None = None) -> None:
        self.engine = engine
        self.embedder = embedder or get_embedder()

    def semantic(self, query: str, k: int = 5) -> list[RetrievalResult]:
        if not query or not query.strip():
            raise ValueError("Retrieval query must not be empty")
        vec = self.embedder.embed_query(query)
        vec_literal = "[" + ",".join(f"{v:.7f}" for v in vec) + "]"
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT id::text, slug, title, root_cause_category, culprit_service,
                           resolution, 1.0 - (embedding <=> CAST(:qvec AS vector)) AS score
                    FROM historical_incidents
                    WHERE embedding IS NOT NULL
                    ORDER BY embedding <=> CAST(:qvec AS vector)
                    LIMIT :k
                    """
                ),
                {"qvec": vec_literal, "k": k},
            ).fetchall()
        return [
            RetrievalResult(
                historical_incident_id=row[0],
                slug=row[1],
                title=row[2],
                root_cause_category=row[3],
                culprit_service=row[4],
                resolution=row[5],
                score=round(float(row[6]), 6),
                mode="semantic",
                matched_fields=["embedding"],
            )
            for row in rows
        ]

    def keyword(self, query: str, k: int = 5) -> list[RetrievalResult]:
        if not query or not query.strip():
            raise ValueError("Retrieval query must not be empty")
        tsq = extract_or_tsquery(query)
        if not tsq:
            return []
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT id::text, slug, title, root_cause_category, culprit_service,
                           resolution, ts_rank_cd(search_tsv, to_tsquery('english', :tsq)) AS score
                    FROM historical_incidents
                    WHERE search_tsv @@ to_tsquery('english', :tsq)
                    ORDER BY score DESC
                    LIMIT :k
                    """
                ),
                {"tsq": tsq, "k": k},
            ).fetchall()
        return [
            RetrievalResult(
                historical_incident_id=row[0],
                slug=row[1],
                title=row[2],
                root_cause_category=row[3],
                culprit_service=row[4],
                resolution=row[5],
                score=round(float(row[6]), 6),
                mode="keyword",
                matched_fields=["search_tsv"],
            )
            for row in rows
        ]

    def hybrid(
        self, query: str, k: int = 5, *, min_semantic_score: float = 0.0
    ) -> list[RetrievalResult]:
        sem = self.semantic(query, k=max(k * 3, 15))
        if min_semantic_score > 0.0:
            sem_passing = [item for item in sem if item.score >= min_semantic_score]
            if not sem_passing:
                return []
            sem_scores = {item.slug: item.score for item in sem}
            kw_floor = min_semantic_score - 0.08
            kw = [
                item
                for item in self.keyword(query, k=max(k * 3, 15))
                if sem_scores.get(item.slug, 0.0) >= kw_floor
            ]
            return reciprocal_rank_fusion(sem_passing, kw, k=k, rrf_k=60)
        kw = self.keyword(query, k=max(k * 3, 15))
        return reciprocal_rank_fusion(sem, kw, k=k, rrf_k=60)

    def retrieve(
        self,
        query: str,
        *,
        mode: RetrievalMode = "hybrid",
        k: int = 5,
        min_semantic_score: float = 0.0,
    ) -> list[RetrievalResult]:
        if mode == "semantic":
            return self.semantic(query, k=k)
        if mode == "keyword":
            return self.keyword(query, k=k)
        return self.hybrid(query, k=k, min_semantic_score=min_semantic_score)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class InMemoryIncidentRetriever:
    """In-memory semantic/keyword/hybrid retriever using the exact same embeddings & RRF logic.

    Used by unit tests and offline retrieval evaluation when PostgreSQL is not running.
    """

    def __init__(
        self,
        records: list[HistoricalIncidentRecord],
        embedder: EmbedderProtocol | None = None,
    ) -> None:
        self.records = records
        self.embedder = embedder or get_embedder()
        self._vectors = self.embedder.embed_passages([r.embedding_text() for r in records])
        self._doc_tokens: list[dict[str, int]] = []
        self._df: dict[str, int] = {}
        for rec in records:
            tokens = [
                re.sub(r"[^a-z0-9]", "", t) for t in _TOKEN_RE.findall(rec.embedding_text().lower())
            ]
            counts: dict[str, int] = {}
            for tok in tokens:
                if len(tok) >= 3 and tok not in _STOPWORDS:
                    counts[tok] = counts.get(tok, 0) + 1
            self._doc_tokens.append(counts)
            for tok in counts:
                self._df[tok] = self._df.get(tok, 0) + 1

    def semantic(self, query: str, k: int = 5) -> list[RetrievalResult]:
        if not query or not query.strip():
            raise ValueError("Retrieval query must not be empty")
        qvec = self.embedder.embed_query(query)
        scored = [
            (rec, _cosine_similarity(qvec, vec))
            for rec, vec in zip(self.records, self._vectors, strict=True)
        ]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return [
            RetrievalResult(
                historical_incident_id=rec.id,
                slug=rec.id,
                title=rec.title,
                root_cause_category=rec.root_cause_category,
                culprit_service=rec.culprit_service,
                resolution=rec.resolution,
                score=round(score, 6),
                mode="semantic",
                matched_fields=["embedding"],
            )
            for rec, score in scored[:k]
        ]

    def keyword(self, query: str, k: int = 5) -> list[RetrievalResult]:
        if not query or not query.strip():
            raise ValueError("Retrieval query must not be empty")
        q_tokens = [re.sub(r"[^a-z0-9]", "", t) for t in _TOKEN_RE.findall(query.lower())]
        terms = [t for t in set(q_tokens) if len(t) >= 3 and t not in _STOPWORDS]
        if not terms:
            return []
        n_docs = max(1, len(self.records))
        scored: list[tuple[HistoricalIncidentRecord, float]] = []
        for rec, counts in zip(self.records, self._doc_tokens, strict=True):
            score = 0.0
            for term in terms:
                tf = counts.get(term, 0)
                if tf > 0:
                    idf = math.log(1.0 + n_docs / (1.0 + self._df.get(term, 0)))
                    score += (1.0 + math.log(tf)) * idf
            if score > 0.0:
                scored.append((rec, score))
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return [
            RetrievalResult(
                historical_incident_id=rec.id,
                slug=rec.id,
                title=rec.title,
                root_cause_category=rec.root_cause_category,
                culprit_service=rec.culprit_service,
                resolution=rec.resolution,
                score=round(score, 6),
                mode="keyword",
                matched_fields=["search_tsv"],
            )
            for rec, score in scored[:k]
        ]

    def hybrid(
        self, query: str, k: int = 5, *, min_semantic_score: float = 0.0
    ) -> list[RetrievalResult]:
        sem = self.semantic(query, k=max(k * 3, 15))
        if min_semantic_score > 0.0:
            sem_passing = [item for item in sem if item.score >= min_semantic_score]
            if not sem_passing:
                return []
            sem_scores = {item.slug: item.score for item in sem}
            kw_floor = min_semantic_score - 0.08
            kw = [
                item
                for item in self.keyword(query, k=max(k * 3, 15))
                if sem_scores.get(item.slug, 0.0) >= kw_floor
            ]
            return reciprocal_rank_fusion(sem_passing, kw, k=k, rrf_k=60)
        kw = self.keyword(query, k=max(k * 3, 15))
        return reciprocal_rank_fusion(sem, kw, k=k, rrf_k=60)

    def retrieve(
        self,
        query: str,
        *,
        mode: RetrievalMode = "hybrid",
        k: int = 5,
        min_semantic_score: float = 0.0,
    ) -> list[RetrievalResult]:
        if mode == "semantic":
            return self.semantic(query, k=k)
        if mode == "keyword":
            return self.keyword(query, k=k)
        return self.hybrid(query, k=k, min_semantic_score=min_semantic_score)
