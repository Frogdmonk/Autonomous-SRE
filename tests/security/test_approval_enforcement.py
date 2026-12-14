"""Security tests #1-#4, #7, #9-#11: approval binding, expiry, replay, audit immutability."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from agents.remediation.executor import ExecutionRefusedError, execute_approved_proposal
from agents.remediation.schemas import compute_params_hash
from apps.api.config import Settings
from apps.api.main import create_app
from apps.api.models import (
    AgentRun,
    ApprovalRow,
    AuditLogRow,
    Base,
    Incident,
    RemediationProposalRow,
)
from integrations.sim_controller.client import SimControllerClient


def _make_sqlite_db() -> tuple[sessionmaker[Session], object]:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    # Mirror the PostgreSQL append-only audit_log trigger in SQLite for unit security tests
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TRIGGER trg_audit_log_no_update
                BEFORE UPDATE ON audit_log
                BEGIN
                    SELECT RAISE(ABORT, 'audit_log is append-only: UPDATE is not permitted');
                END;
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TRIGGER trg_audit_log_no_delete
                BEFORE DELETE ON audit_log
                BEGIN
                    SELECT RAISE(ABORT, 'audit_log is append-only: DELETE is not permitted');
                END;
                """
            )
        )
    return sessionmaker(bind=engine), engine


def _seed_proposal(
    db: Session,
    *,
    action_type: str = "restart_service",
    target_service: str = "payments-service",
    params: dict[str, object] | None = None,
    expires_at: datetime | None = None,
) -> tuple[Incident, AgentRun, RemediationProposalRow]:
    p_dict = dict(params or {})
    inc = Incident(title="Test incident", primary_service=target_service, severity="critical")
    db.add(inc)
    db.flush()
    run = AgentRun(incident_id=inc.id, status="awaiting_approval")
    db.add(run)
    db.flush()
    prop = RemediationProposalRow(
        run_id=run.id,
        incident_id=inc.id,
        rank=1,
        action_type=action_type,
        target_service=target_service,
        params=p_dict,
        params_hash=compute_params_hash(action_type, target_service, p_dict),
        protected=True,
        risk_level="medium",
        rationale="Test rationale",
        expected_outcome="Service recovers",
        rollback_plan="None",
        policy_status="accepted",
        status="awaiting_approval",
        expires_at=expires_at or (datetime.now(UTC) + timedelta(minutes=30)),
    )
    db.add(prop)
    db.commit()
    return inc, run, prop


def _counting_sim_client() -> tuple[SimControllerClient, list[str]]:
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(f"{req.method} {req.url.path}")
        if req.url.path == "/state":
            return httpx.Response(
                200, json={"services": {"payments-service": {"restart_count": 0}}}
            )
        return httpx.Response(200, json={"status": "ok", "action": req.url.path})

    client = SimControllerClient(
        "http://sim.test",
        "change-me-locally",
        transport=httpx.MockTransport(handler),
    )
    return client, calls


@pytest.mark.asyncio
async def test_negative_1_execute_without_approval_refused() -> None:
    SessionLocal, _ = _make_sqlite_db()
    sim_client, calls = _counting_sim_client()
    with SessionLocal() as db:
        _, _, prop = _seed_proposal(db)
        with pytest.raises(ExecutionRefusedError) as exc_info:
            await execute_approved_proposal(db, proposal_id=prop.id, sim_client=sim_client)
        assert exc_info.value.code == "APPROVAL_REQUIRED"
        assert calls == []  # NOTHING sent to sim-controller
        audits = db.query(AuditLogRow).filter(AuditLogRow.event == "execution.refused").all()
        assert len(audits) == 1


@pytest.mark.asyncio
async def test_negative_2_execute_after_rejection_refused() -> None:
    SessionLocal, _ = _make_sqlite_db()
    sim_client, calls = _counting_sim_client()
    with SessionLocal() as db:
        _, _, prop = _seed_proposal(db)
        db.add(
            ApprovalRow(
                proposal_id=prop.id,
                decision="rejected",
                operator="alice",
                reason="Too risky",
                params_hash=prop.params_hash,
            )
        )
        prop.status = "rejected"
        db.commit()
        with pytest.raises(ExecutionRefusedError) as exc_info:
            await execute_approved_proposal(db, proposal_id=prop.id, sim_client=sim_client)
        assert exc_info.value.code == "APPROVAL_NOT_APPROVED"
        assert calls == []


@pytest.mark.asyncio
async def test_negative_3_execute_after_expiry_refused() -> None:
    SessionLocal, _ = _make_sqlite_db()
    sim_client, calls = _counting_sim_client()
    with SessionLocal() as db:
        _, _, prop = _seed_proposal(db, expires_at=datetime.now(UTC) - timedelta(minutes=5))
        db.add(
            ApprovalRow(
                proposal_id=prop.id,
                decision="approved",
                operator="alice",
                reason="Approved late",
                params_hash=prop.params_hash,
            )
        )
        db.commit()
        with pytest.raises(ExecutionRefusedError) as exc_info:
            await execute_approved_proposal(db, proposal_id=prop.id, sim_client=sim_client)
        assert exc_info.value.code == "APPROVAL_EXPIRED"
        assert calls == []
        expired_events = db.query(AuditLogRow).filter(AuditLogRow.event == "approval.expired").all()
        assert len(expired_events) == 1


@pytest.mark.asyncio
async def test_negative_4_replay_execution_is_idempotent() -> None:
    SessionLocal, _ = _make_sqlite_db()
    sim_client, calls = _counting_sim_client()
    with SessionLocal() as db:
        _, _, prop = _seed_proposal(db)
        db.add(
            ApprovalRow(
                proposal_id=prop.id,
                decision="approved",
                operator="alice",
                reason="Looks safe",
                params_hash=prop.params_hash,
            )
        )
        db.commit()

        ex1 = await execute_approved_proposal(db, proposal_id=prop.id, sim_client=sim_client)
        ex2 = await execute_approved_proposal(db, proposal_id=prop.id, sim_client=sim_client)
        assert ex1.id == ex2.id
        post_calls = [c for c in calls if c.startswith("POST")]
        assert len(post_calls) == 1


def test_negative_7_approve_endpoint_without_operator_header_returns_400() -> None:
    app = create_app(Settings(database_url="sqlite:///:memory:", detector_enabled=False))
    Base.metadata.create_all(app.state.engine)
    client = TestClient(app)

    fake_id = str(uuid.uuid4())
    resp = client.post(f"/remediations/{fake_id}/approve", json={"reason": "no header"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "OPERATOR_HEADER_REQUIRED"


@pytest.mark.asyncio
async def test_negative_9_mutated_params_after_approval_invalidates_approval() -> None:
    SessionLocal, _ = _make_sqlite_db()
    sim_client, calls = _counting_sim_client()
    with SessionLocal() as db:
        _, _, prop = _seed_proposal(db, action_type="scale_service", params={"replicas": 3})
        db.add(
            ApprovalRow(
                proposal_id=prop.id,
                decision="approved",
                operator="alice",
                reason="Scale to 3",
                params_hash=prop.params_hash,
            )
        )
        db.commit()

        # Tamper with params after approval!
        prop.params = {"replicas": 5}
        db.commit()

        with pytest.raises(ExecutionRefusedError) as exc_info:
            await execute_approved_proposal(db, proposal_id=prop.id, sim_client=sim_client)
        assert exc_info.value.code == "PARAMS_HASH_MISMATCH"
        assert calls == []


@pytest.mark.asyncio
async def test_negative_10_approval_for_proposal_b_cannot_run_proposal_a() -> None:
    SessionLocal, _ = _make_sqlite_db()
    sim_client, calls = _counting_sim_client()
    with SessionLocal() as db:
        _, _, prop_a = _seed_proposal(db, target_service="payments-service")
        _, _, prop_b = _seed_proposal(db, target_service="inventory-service")
        approval_b = ApprovalRow(
            proposal_id=prop_b.id,
            decision="approved",
            operator="alice",
            reason="Only approved B",
            params_hash=prop_b.params_hash,
        )
        db.add(approval_b)
        db.commit()

        with pytest.raises(ExecutionRefusedError) as exc_info:
            await execute_approved_proposal(
                db,
                proposal_id=prop_a.id,
                sim_client=sim_client,
                approval_id_override=approval_b.id,
            )
        assert exc_info.value.code == "APPROVAL_PROPOSAL_MISMATCH"
        assert calls == []


def test_negative_11_audit_log_update_and_delete_blocked_by_trigger() -> None:
    SessionLocal, engine = _make_sqlite_db()
    with SessionLocal() as db:
        row = AuditLogRow(actor="tester", actor_type="system", event="incident.opened", payload={})
        db.add(row)
        db.commit()
        row_id = row.id

    with engine.connect() as conn:  # type: ignore[attr-defined]
        with pytest.raises(DBAPIError, match="append-only"):
            conn.execute(
                text("UPDATE audit_log SET actor = 'tampered' WHERE id = :id"),
                {"id": row_id},
            )
        conn.rollback()

        with pytest.raises(DBAPIError, match="append-only"):
            conn.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": row_id})
        conn.rollback()
