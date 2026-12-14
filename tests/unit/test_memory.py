"""Unit tests for historical incident dataset, probes, embeddings, RRF, and eval metrics."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

import pytest

from evaluation.retrieval_eval import (
    compute_mrr,
    compute_ndcg_at_k,
    compute_recall_at_k,
    load_probes,
)
from memory.embeddings import EXPECTED_EMBEDDING_DIM
from memory.ingest import load_seed_records
from memory.retrieval import InMemoryIncidentRetriever, reciprocal_rank_fusion
from memory.schemas import RetrievalResult

_WORD_RE = re.compile(r"[a-z0-9]+")


class DeterministicHashEmbedder:
    """Fast 384-dim feature-hashing embedder for zero-network unit tests."""

    model_name = "deterministic-hash-384"

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * EXPECTED_EMBEDDING_DIM
        for tok in _WORD_RE.findall(text.lower()):
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:2], "big") % EXPECTED_EMBEDDING_DIM
            sign = 1.0 if digest[2] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        return self._embed(query)


def test_seed_dataset_schema_balance_and_distractors() -> None:
    records = load_seed_records()
    assert len(records) == 60

    counts = Counter(r.root_cause_category for r in records)
    for cat in (
        "slow_query",
        "bad_deployment",
        "database_unavailable",
        "resource_exhaustion",
        "dependency_failure",
    ):
        assert counts[cat] == 12

    distractors = [r for r in records if r.near_miss_distractor]
    assert len(distractors) == 5

    services = {r.culprit_service for r in records}
    assert len(services) >= 10


def test_probes_valid_ids_and_token_overlap_below_60_percent() -> None:
    records = {r.id: r for r in load_seed_records()}
    probes = load_probes()
    assert len(probes) == 30

    negatives = [p for p in probes if not p.relevant]
    assert len(negatives) == 4

    for probe in probes:
        p_tokens = set(_WORD_RE.findall(probe.query_text.lower()))
        for rel in probe.relevant:
            assert rel.id in records
        for rec in records.values():
            rec_text = f"{rec.title} {' '.join(rec.symptoms)}"
            r_tokens = set(_WORD_RE.findall(rec_text.lower()))
            overlap = len(p_tokens & r_tokens) / max(1, len(p_tokens))
            assert overlap <= 0.60, (
                f"Probe {probe.probe_id} has {overlap:.2%} token overlap with {rec.id}"
            )


def test_in_memory_retrieval_and_empty_query_rejected() -> None:
    records = load_seed_records()
    retriever = InMemoryIncidentRetriever(records, embedder=DeterministicHashEmbedder())

    with pytest.raises(ValueError, match="empty"):
        retriever.semantic("   ")
    with pytest.raises(ValueError, match="empty"):
        retriever.keyword("")

    res = retriever.hybrid("sim-db ConnectionRefusedError payments inventory pool", k=5)
    assert len(res) == 5
    slugs = [r.slug for r in res]
    assert any(s.startswith("hist-db-") for s in slugs)

    # High cosine floor blocks unrelated queries with no semantic match
    gated = retriever.hybrid(
        "quantum neutrino astrophysics unrelated words",
        k=5,
        min_semantic_score=0.95,
    )
    assert gated == []


def test_retrieval_eval_metrics_hand_computed() -> None:
    grades = {"a": 2, "b": 1}
    assert compute_recall_at_k(["x", "a", "y", "b", "z"], grades, k=5) == 1.0
    assert compute_recall_at_k(["x", "a", "y", "z", "w"], grades, k=5) == 0.5
    assert compute_mrr(["x", "a", "b"], grades, k=5) == 0.5
    assert compute_mrr(["x", "y", "z"], grades, k=5) == 0.0
    assert compute_ndcg_at_k(["a", "b"], grades, k=5) == pytest.approx(1.0)
    assert compute_ndcg_at_k(["b", "a"], grades, k=5) < 1.0


def test_reciprocal_rank_fusion_combines_modes() -> None:
    sem = [
        RetrievalResult(
            historical_incident_id="1",
            slug="s1",
            title="t1",
            root_cause_category="slow_query",
            culprit_service="a",
            resolution="r",
            score=0.9,
            mode="semantic",
            matched_fields=["embedding"],
        )
    ]
    kw = [
        RetrievalResult(
            historical_incident_id="1",
            slug="s1",
            title="t1",
            root_cause_category="slow_query",
            culprit_service="a",
            resolution="r",
            score=2.0,
            mode="keyword",
            matched_fields=["search_tsv"],
        )
    ]
    fused = reciprocal_rank_fusion(sem, kw, k=5, rrf_k=60)
    assert len(fused) == 1
    assert fused[0].mode == "hybrid"
    assert fused[0].score == pytest.approx(2.0 / 61.0, rel=1e-4)
    assert set(fused[0].matched_fields) == {"embedding", "search_tsv"}
