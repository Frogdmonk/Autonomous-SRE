"""Idempotent seed ingestion of synthetic historical incidents into PostgreSQL + pgvector."""

from __future__ import annotations

import json
import os
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from memory.embeddings import EmbedderProtocol, get_embedder
from memory.schemas import HistoricalIncidentRecord

DEFAULT_SEED_PATH = (
    Path(__file__).resolve().parents[1] / "database" / "seed" / "historical_incidents.jsonl"
)


def load_seed_records(path: Path | None = None) -> list[HistoricalIncidentRecord]:
    target = path or DEFAULT_SEED_PATH
    records: list[HistoricalIncidentRecord] = []
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        records.append(HistoricalIncidentRecord.model_validate_json(line))
    return records


def _format_pgvector(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.7f}" for v in vec) + "]"


def ingest_historical_incidents(
    engine: Engine,
    *,
    seed_path: Path | None = None,
    embedder: EmbedderProtocol | None = None,
) -> int:
    records = load_seed_records(seed_path)
    emb = embedder or get_embedder()
    vectors = emb.embed_passages([r.embedding_text() for r in records])

    with engine.begin() as conn:
        for rec, vec in zip(records, vectors, strict=True):
            conn.execute(
                text(
                    """
                    INSERT INTO historical_incidents (
                        slug, title, symptoms, root_cause_category, culprit_service,
                        root_cause, resolution, resolution_actions, severity,
                        occurred_at, tags, source, embedding
                    )
                    VALUES (
                        :slug, :title, :symptoms, :root_cause_category, :culprit_service,
                        :root_cause, :resolution, CAST(:resolution_actions AS jsonb), :severity,
                        :occurred_at, :tags, :source, CAST(:embedding AS vector)
                    )
                    ON CONFLICT (slug) DO UPDATE SET
                        title = EXCLUDED.title,
                        symptoms = EXCLUDED.symptoms,
                        root_cause_category = EXCLUDED.root_cause_category,
                        culprit_service = EXCLUDED.culprit_service,
                        root_cause = EXCLUDED.root_cause,
                        resolution = EXCLUDED.resolution,
                        resolution_actions = EXCLUDED.resolution_actions,
                        severity = EXCLUDED.severity,
                        occurred_at = EXCLUDED.occurred_at,
                        tags = EXCLUDED.tags,
                        source = EXCLUDED.source,
                        embedding = EXCLUDED.embedding
                    """
                ),
                {
                    "slug": rec.id,
                    "title": rec.title,
                    "symptoms": rec.symptoms,
                    "root_cause_category": rec.root_cause_category,
                    "culprit_service": rec.culprit_service,
                    "root_cause": rec.root_cause,
                    "resolution": rec.resolution,
                    "resolution_actions": json.dumps(
                        [a.model_dump(mode="json") for a in rec.resolution_actions]
                    ),
                    "severity": rec.severity,
                    "occurred_at": rec.occurred_at,
                    "tags": rec.tags,
                    "source": rec.source,
                    "embedding": _format_pgvector(vec),
                },
            )

        # Create HNSW cosine index after bulk load (ADR-007)
        conn.execute(
            text(
                """
                CREATE INDEX IF NOT EXISTS idx_historical_incidents_embedding_hnsw
                ON historical_incidents
                USING hnsw (embedding vector_cosine_ops)
                """
            )
        )

    return len(records)


def main() -> None:
    db_url = os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://sre:change-me-locally@127.0.0.1:5432/sre",
    )
    engine = create_engine(db_url)
    count = ingest_historical_incidents(engine)
    print(f"Ingested {count} synthetic historical incidents with 384-dim embeddings.")


if __name__ == "__main__":
    main()
