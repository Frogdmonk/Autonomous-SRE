"""Integration tests for Alembic migrations and append-only audit_log trigger."""

from __future__ import annotations

import os
import subprocess

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

EXPECTED_TABLES = {
    "incidents",
    "alerts",
    "agent_runs",
    "agent_steps",
    "evidence_items",
    "hypotheses",
    "hypothesis_evidence",
    "historical_incidents",
    "historical_matches",
    "remediation_proposals",
    "approvals",
    "executions",
    "verifications",
    "postmortems",
    "audit_log",
    "eval_runs",
    "eval_results",
}


def _postgres_url() -> str | None:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if url and url.startswith("postgresql"):
        return url
    return None


@pytest.mark.requires_db
def test_alembic_migrations_and_audit_trigger() -> None:
    url = _postgres_url()
    if not url:
        pytest.skip("PostgreSQL DATABASE_URL / TEST_DATABASE_URL not configured")

    env = dict(os.environ)
    env["DATABASE_URL"] = url
    result = subprocess.run(
        ["alembic", "-c", "database/alembic.ini", "upgrade", "head"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    engine = create_engine(url)
    with engine.connect() as conn:
        exts = {row[0] for row in conn.execute(text("SELECT extname FROM pg_extension"))}
        assert "vector" in exts

        tables = {
            row[0]
            for row in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        }
        assert EXPECTED_TABLES.issubset(tables)

        # Insert into audit_log succeeds
        row_id = conn.execute(
            text(
                """
                INSERT INTO audit_log (actor, actor_type, event, payload)
                VALUES ('migration-test', 'system', 'incident.opened', '{}'::jsonb)
                RETURNING id
                """
            )
        ).scalar_one()
        conn.commit()

        # UPDATE must raise trigger exception
        with pytest.raises(DBAPIError, match="append-only"):
            conn.execute(
                text("UPDATE audit_log SET actor = 'tampered' WHERE id = :id"),
                {"id": row_id},
            )
        conn.rollback()

        # DELETE must raise trigger exception
        with pytest.raises(DBAPIError, match="append-only"):
            conn.execute(
                text("DELETE FROM audit_log WHERE id = :id"),
                {"id": row_id},
            )
        conn.rollback()
