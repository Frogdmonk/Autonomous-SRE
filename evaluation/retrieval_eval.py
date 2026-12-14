"""Retrieval evaluation harness comparing semantic, keyword, and hybrid (RRF) modes.

Computes Recall@5, MRR, nDCG@5 on graded probes, and false-positive rate on no-relevant probes.
Writes honest measured output to docs/case_study/retrieval-evaluation.md and JSON.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine

from memory.embeddings import EmbedderProtocol, get_embedder
from memory.ingest import DEFAULT_SEED_PATH, load_seed_records
from memory.retrieval import (
    InMemoryIncidentRetriever,
    PostgresIncidentRetriever,
    RetrievalMode,
)
from memory.schemas import RetrievalProbe

DEFAULT_PROBES_PATH = Path(__file__).resolve().parent / "datasets" / "retrieval_probes.jsonl"
DEFAULT_DOC_OUTPUT = (
    Path(__file__).resolve().parents[1] / "docs" / "case_study" / "retrieval-evaluation.md"
)
DEFAULT_JSON_OUTPUT = Path(__file__).resolve().parent / "results" / "retrieval_eval.json"


def load_probes(path: Path | None = None) -> list[RetrievalProbe]:
    target = path or DEFAULT_PROBES_PATH
    probes: list[RetrievalProbe] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        probes.append(RetrievalProbe.model_validate_json(line))
    return probes


def compute_recall_at_k(
    retrieved_ids: list[str], relevant_grades: dict[str, int], k: int = 5
) -> float:
    rel_set = {rid for rid, grade in relevant_grades.items() if grade >= 1}
    if not rel_set:
        return 0.0
    hits = sum(1 for rid in retrieved_ids[:k] if rid in rel_set)
    return hits / len(rel_set)


def compute_mrr(retrieved_ids: list[str], relevant_grades: dict[str, int], k: int = 5) -> float:
    rel_set = {rid for rid, grade in relevant_grades.items() if grade >= 1}
    for rank, rid in enumerate(retrieved_ids[:k], start=1):
        if rid in rel_set:
            return 1.0 / rank
    return 0.0


def compute_ndcg_at_k(
    retrieved_ids: list[str], relevant_grades: dict[str, int], k: int = 5
) -> float:
    dcg = 0.0
    for idx, rid in enumerate(retrieved_ids[:k], start=1):
        gain = relevant_grades.get(rid, 0)
        if gain > 0:
            dcg += (2**gain - 1) / math.log2(idx + 1)
    ideal_gains = sorted((g for g in relevant_grades.values() if g > 0), reverse=True)[:k]
    idcg = sum((2**g - 1) / math.log2(idx + 1) for idx, g in enumerate(ideal_gains, start=1))
    if idcg == 0.0:
        return 0.0
    return dcg / idcg


def evaluate_modes(
    retriever: PostgresIncidentRetriever | InMemoryIncidentRetriever,
    probes: list[RetrievalProbe],
    *,
    k: int = 5,
    fp_thresholds: dict[RetrievalMode, float] | None = None,
    min_semantic_score: float = 0.69,
) -> dict[str, Any]:
    thresholds: dict[RetrievalMode, float] = fp_thresholds or {
        "semantic": 0.72,
        "keyword": 1.5,
        "hybrid": 0.025,
    }
    modes: list[RetrievalMode] = ["semantic", "keyword", "hybrid"]
    summary: dict[str, Any] = {}
    per_probe: list[dict[str, Any]] = []

    graded_probes = [p for p in probes if p.relevant]
    negative_probes = [p for p in probes if not p.relevant]

    for mode in modes:
        recalls: list[float] = []
        mrrs: list[float] = []
        ndcgs: list[float] = []
        fp_count = 0

        for probe in graded_probes:
            results = retriever.retrieve(
                probe.query_text,
                mode=mode,
                k=k,
                min_semantic_score=min_semantic_score if mode == "hybrid" else 0.0,
            )
            ids = [r.slug for r in results]
            grades = {rel.id: rel.grade for rel in probe.relevant}
            rec = compute_recall_at_k(ids, grades, k=k)
            mrr = compute_mrr(ids, grades, k=k)
            ndcg = compute_ndcg_at_k(ids, grades, k=k)
            recalls.append(rec)
            mrrs.append(mrr)
            ndcgs.append(ndcg)
            if mode == "hybrid":
                per_probe.append(
                    {
                        "probe_id": probe.probe_id,
                        "expected": [r.id for r in probe.relevant],
                        "top_5": ids,
                        "recall_at_5": round(rec, 4),
                        "mrr": round(mrr, 4),
                        "ndcg_at_5": round(ndcg, 4),
                    }
                )

        thresh = thresholds[mode]
        for neg in negative_probes:
            results = retriever.retrieve(
                neg.query_text,
                mode=mode,
                k=k,
                min_semantic_score=min_semantic_score if mode == "hybrid" else 0.0,
            )
            if results and results[0].score >= thresh:
                fp_count += 1

        n_graded = max(1, len(graded_probes))
        n_neg = max(1, len(negative_probes))
        summary[mode] = {
            "recall_at_5": round(sum(recalls) / n_graded, 4),
            "mrr": round(sum(mrrs) / n_graded, 4),
            "ndcg_at_5": round(sum(ndcgs) / n_graded, 4),
            "graded_n": len(graded_probes),
            "no_relevant_fp_rate": round(fp_count / n_neg, 4),
            "no_relevant_n": len(negative_probes),
            "fp_threshold": thresh,
        }

    winner = max(
        modes,
        key=lambda m: (summary[m]["recall_at_5"], summary[m]["mrr"], summary[m]["ndcg_at_5"]),
    )
    return {
        "k": k,
        "min_semantic_score": min_semantic_score,
        "modes": summary,
        "recommended_mode": winner,
        "per_probe_hybrid": per_probe,
    }


def _git_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL, text=True
        )
        return out.strip()
    except Exception:
        return "uncommitted"


def render_markdown_report(payload: dict[str, Any]) -> str:
    meta = payload["metadata"]
    modes = payload["results"]["modes"]
    lines = [
        "# Historical Incident Retrieval Evaluation",
        "",
        "## Setup",
        "",
        f"- **Date (UTC)**: {meta['timestamp_utc']}",
        f"- **Git commit SHA**: `{meta['commit_sha']}`",
        f"- **Backend**: `{meta['backend']}`",
        f"- **Embedding model**: `{meta['embedding_model']}` (384 dims)",
        f"- **Historical corpus size**: {meta['corpus_size']} synthetic incidents",
        f"- **Probe set size**: {meta['probe_count']} probes "
        f"({meta['graded_probes']} graded, {meta['negative_probes']} no-relevant)",
        f"- **Measured best mode**: `{payload['results']['recommended_mode']}`",
        "",
        "## Results (k = 5)",
        "",
        "| Mode | Recall@5 | MRR | nDCG@5 | No-Relevant FP Rate (threshold) | Graded n |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for mode_name in ("semantic", "keyword", "hybrid"):
        m = modes[mode_name]
        lines.append(
            f"| `{mode_name}` | {m['recall_at_5']:.4f} | {m['mrr']:.4f} | "
            f"{m['ndcg_at_5']:.4f} | {m['no_relevant_fp_rate']:.2f} (>= {m['fp_threshold']}) | "
            f"{m['graded_n']} |"
        )

    lines.extend(
        [
            "",
            "## Per-Probe Breakdown (Hybrid RRF)",
            "",
            "| Probe | Expected IDs | Top-5 Retrieved | Recall@5 | MRR |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for row in payload["results"]["per_probe_hybrid"]:
        exp = ", ".join(row["expected"])
        got = ", ".join(row["top_5"])
        lines.append(
            f"| `{row['probe_id']}` | `{exp}` | `{got}` | "
            f"{row['recall_at_5']:.2f} | {row['mrr']:.2f} |"
        )

    lines.extend(
        [
            "",
            "## Limitations",
            "",
            "- All 60 historical incidents and 30 retrieval probes are "
            "**synthetic and self-authored**.",
            "- Dataset size (`n = 26` graded probes, `n = 4` negative probes) is small; "
            "metrics confirm pipeline behaviour rather than real-world production accuracy.",
            "- Retrieved prior incidents are passed to the investigation agent strictly as "
            "non-authoritative prior context (`<historical_prior_cases>`), never as live evidence.",
        ]
    )
    return "\n".join(lines) + "\n"


def run_retrieval_eval(
    *,
    embedder: EmbedderProtocol | None = None,
    use_postgres: bool = False,
    doc_output: Path | None = DEFAULT_DOC_OUTPUT,
    json_output: Path | None = DEFAULT_JSON_OUTPUT,
) -> dict[str, Any]:
    probes = load_probes()
    records = load_seed_records(DEFAULT_SEED_PATH)
    emb = embedder or get_embedder()

    if use_postgres:
        db_url = os.environ["DATABASE_URL"]
        retriever: PostgresIncidentRetriever | InMemoryIncidentRetriever = (
            PostgresIncidentRetriever(create_engine(db_url), embedder=emb)
        )
        backend = "postgresql+pgvector"
    else:
        retriever = InMemoryIncidentRetriever(records, embedder=emb)
        backend = "in-memory-fastembed"

    results = evaluate_modes(retriever, probes, k=5)
    payload = {
        "metadata": {
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "commit_sha": _git_sha(),
            "backend": backend,
            "embedding_model": emb.model_name,
            "corpus_size": len(records),
            "probe_count": len(probes),
            "graded_probes": sum(1 for p in probes if p.relevant),
            "negative_probes": sum(1 for p in probes if not p.relevant),
        },
        "results": results,
    }

    if json_output is not None:
        json_output.parent.mkdir(parents=True, exist_ok=True)
        json_output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    if doc_output is not None:
        doc_output.parent.mkdir(parents=True, exist_ok=True)
        doc_output.write_text(render_markdown_report(payload), encoding="utf-8")

    return payload


def main() -> None:
    use_pg = os.environ.get("USE_POSTGRES_EVAL", "").lower() in ("1", "true", "yes")
    payload = run_retrieval_eval(use_postgres=use_pg)
    modes = payload["results"]["modes"]
    print("=== Retrieval Evaluation Results ===")
    for name, metrics in modes.items():
        print(
            f"{name:10s} Recall@5={metrics['recall_at_5']:.4f} "
            f"MRR={metrics['mrr']:.4f} nDCG@5={metrics['ndcg_at_5']:.4f} "
            f"NegFP={metrics['no_relevant_fp_rate']:.2f}"
        )
    print(f"Recommended mode: {payload['results']['recommended_mode']}")


if __name__ == "__main__":
    main()
