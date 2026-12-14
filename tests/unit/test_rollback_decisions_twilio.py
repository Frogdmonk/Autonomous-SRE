"""Tests for Safe Rollback, Observable Decision Logs, and Twilio Voice Alerts."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from agents.remediation.executor import execute_approved_proposal, rollback_execution
from agents.remediation.policy import evaluate_proposal
from agents.remediation.schemas import RemediationProposalDraft, compute_params_hash
from apps.api.config import Settings
from apps.api.decision_logger import record_decision_log
from apps.api.job_queue import check_overdue_approvals
from apps.api.main import create_app
from apps.api.models import (
    AgentRun,
    ApprovalRow,
    AuditLogRow,
    Base,
    ExecutionRow,
    Incident,
    PhoneCallLogRow,
    RemediationProposalRow,
)
from integrations.twilio_voice import place_oncall_alert_call


def _make_memory_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _fake_sim_client(prev_version: str = "v1.4.2", prev_replicas: int = 2) -> MagicMock:
    sim = MagicMock()
    sim.get_state = AsyncMock(
        return_value={
            "services": {
                "payments-service": {
                    "version": prev_version,
                    "replicas": prev_replicas,
                    "feature_flags": {"canary_mode": False},
                    "active_faults": {},
                }
            }
        }
    )
    sim.rollback_deployment = AsyncMock(return_value={"ok": True, "version": "v1.4.0"})
    sim.scale_service = AsyncMock(return_value={"ok": True, "replicas": 4})
    sim.restart_service = AsyncMock(return_value={"ok": True})
    sim.clear_cache = AsyncMock(return_value={"ok": True})
    sim.toggle_feature_flag = AsyncMock(return_value={"ok": True})
    return sim


def test_rollback_plan_required_in_schema_and_policy() -> None:
    with pytest.raises(ValidationError):
        RemediationProposalDraft(
            hypothesis_id="h1",
            action_type="restart_service",
            target_service="payments-service",
            params={},
            rationale="Restart stalled payments worker",
            expected_outcome="Error rate returns to baseline",
            rollback_plan="",
        )

    draft = RemediationProposalDraft.model_construct(
        hypothesis_id="h1",
        action_type="restart_service",
        target_service="payments-service",
        params={},
        rationale="Restart stalled payments worker",
        expected_outcome="Error rate returns to baseline",
        rollback_plan="short",
    )
    decision = evaluate_proposal(
        draft,
        incident_primary_service="payments-service",
        validated_hypotheses=[{"id": "h1", "category": "http_5xx_spike"}],
    )
    assert not decision.accepted
    assert any("Rollback plan" in r for r in decision.reasons)


@pytest.mark.asyncio
async def test_execute_saves_previous_state_and_rollback_restores_it() -> None:
    SessionLocal = _make_memory_session()
    sim = _fake_sim_client(prev_version="v1.4.2", prev_replicas=2)

    with SessionLocal() as db:
        inc = Incident(title="5xx spike", primary_service="payments-service", severity="critical")
        db.add(inc)
        db.flush()
        run = AgentRun(incident_id=inc.id, status="running")
        db.add(run)
        db.flush()

        params = {"target_version": "v1.4.0"}
        p_hash = compute_params_hash("rollback_deployment", "payments-service", params)
        prop = RemediationProposalRow(
            run_id=run.id,
            incident_id=inc.id,
            action_type="rollback_deployment",
            target_service="payments-service",
            params=params,
            params_hash=p_hash,
            protected=True,
            rollback_plan="Re-deploy v1.4.2 if v1.4.0 fails SLO checks.",
            policy_status="accepted",
            status="approved",
        )
        db.add(prop)
        db.flush()
        db.add(
            ApprovalRow(
                proposal_id=prop.id,
                decision="approved",
                operator="alice",
                reason="Looks safe",
                params_hash=p_hash,
            )
        )
        db.commit()

        ex = await execute_approved_proposal(db, proposal_id=prop.id, sim_client=sim)
        assert ex.status == "succeeded"
        assert ex.previous_state["version"] == "v1.4.2"
        assert ex.previous_state["replicas"] == 2
        assert ex.rollback_status == "none"

        rolled = await rollback_execution(
            db,
            execution_id=ex.id,
            sim_client=sim,
            actor="alice",
            reason="Verification failed",
        )
        assert rolled.rollback_status == "succeeded"
        assert rolled.rolled_back_at is not None
        sim.rollback_deployment.assert_any_await("payments-service", "v1.4.2")
        audits = list(
            db.execute(
                select(AuditLogRow).where(AuditLogRow.event == "execution.rolled_back")
            ).scalars()
        )
        assert len(audits) == 1


def test_decision_logs_api_and_manual_rollback_endpoint(tmp_path) -> None:
    db_file = tmp_path / "test_upgrade.db"
    cfg = Settings(
        database_url=f"sqlite:///{db_file}",
        detector_enabled=False,
        job_worker_enabled=False,
        api_dev_token="test-token",
    )
    app = create_app(cfg)

    with TestClient(app) as client:
        with app.state.engine.begin():
            pass
        from apps.api.db import get_session_factory

        with get_session_factory()() as db:
            inc = Incident(title="Latency spike", primary_service="payments-service", severity="warning")
            db.add(inc)
            db.flush()
            run = AgentRun(incident_id=inc.id, status="completed")
            db.add(run)
            db.flush()
            params = {"replicas": 4}
            p_hash = compute_params_hash("scale_service", "payments-service", params)
            prop = RemediationProposalRow(
                run_id=run.id,
                incident_id=inc.id,
                action_type="scale_service",
                target_service="payments-service",
                params=params,
                params_hash=p_hash,
                rollback_plan="Scale back down to 2 replicas",
                policy_status="accepted",
                status="executed",
            )
            db.add(prop)
            db.flush()
            ex = ExecutionRow(
                proposal_id=prop.id,
                idempotency_key=f"idem-{uuid.uuid4()}",
                status="succeeded",
                previous_state={"service": "payments-service", "replicas": 2},
                result={"replicas": 4},
            )
            db.add(ex)
            record_decision_log(
                db,
                cfg,
                incident_id=inc.id,
                run_id=run.id,
                proposal_id=prop.id,
                stage="remediation_selection",
                chosen_action="scale_service on payments-service",
                rationale="CPU saturation observed on payments-service.",
                rejected_options=[
                    {"option": "clear_cache", "reason": "Lower rank (#2)", "status": "not_selected"}
                ],
                confidence=0.88,
                policy_status="accepted",
                grafana_trace_id="trace-123",
                service="payments-service",
            )
            db.commit()
            inc_id = str(inc.id)
            ex_id = str(ex.id)

        r_dec = client.get(
            f"/incidents/{inc_id}/decisions",
            headers={"X-API-Token": "test-token"},
        )
        assert r_dec.status_code == 200
        decs = r_dec.json()["decisions"]
        assert len(decs) == 1
        assert decs[0]["chosen_action"] == "scale_service on payments-service"
        assert decs[0]["confidence"] == pytest.approx(0.88)
        assert "observability" in decs[0]["grafana_url"]
        assert decs[0]["rejected_options"][0]["option"] == "clear_cache"

        with patch(
            "integrations.sim_controller.client.SimControllerClient.scale_service",
            new=AsyncMock(return_value={"ok": True, "replicas": 2}),
        ):
            r_rb = client.post(
                f"/executions/{ex_id}/rollback",
                headers={"X-API-Token": "test-token", "X-Operator": "alice"},
                json={"reason": "Manual undo from UI"},
            )
        assert r_rb.status_code == 200
        assert r_rb.json()["rollback_status"] == "succeeded"


@pytest.mark.asyncio
async def test_twilio_call_cooldown_and_approval_timeout() -> None:
    SessionLocal = _make_memory_session()
    cfg = Settings(
        database_url="sqlite:///:memory:",
        twilio_account_sid="AC123",
        twilio_auth_token="tok123",
        twilio_from_number="+15005550006",
        twilio_oncall_number="+15551234567",
        twilio_call_cooldown_seconds=300,
        approval_alert_wait_seconds=60,
    )
    fake_twilio = MagicMock()
    fake_twilio.calls.create.return_value = MagicMock(sid="CA_TEST_1")

    with SessionLocal() as db:
        inc = Incident(title="DB down", primary_service="sim-db", severity="critical")
        db.add(inc)
        db.flush()

        first = await place_oncall_alert_call(
            db,
            cfg,
            incident_id=inc.id,
            trigger_reason="critical_incident",
            incident_title=inc.title,
            service=inc.primary_service,
            message="Critical incident",
            twilio_client=fake_twilio,
        )
        assert first.status == "initiated"
        assert first.call_sid == "CA_TEST_1"

        # Second call within cooldown must be suppressed (anti-spam)
        second = await place_oncall_alert_call(
            db,
            cfg,
            incident_id=inc.id,
            trigger_reason="critical_incident",
            incident_title=inc.title,
            service=inc.primary_service,
            message="Critical incident repeat",
            twilio_client=fake_twilio,
        )
        assert second.status == "skipped_cooldown"
        assert fake_twilio.calls.create.call_count == 1

        # Overdue approval triggers approval_timeout call
        run = AgentRun(incident_id=inc.id, status="awaiting_approval")
        db.add(run)
        db.flush()
        prop = RemediationProposalRow(
            run_id=run.id,
            incident_id=inc.id,
            action_type="restart_service",
            target_service="sim-db",
            params={},
            params_hash="abc",
            rollback_plan="Verify sim-db health check after restart",
            policy_status="accepted",
            status="awaiting_approval",
            created_at=datetime.now(UTC) - timedelta(seconds=180),
        )
        db.add(prop)
        db.commit()

    with patch("integrations.twilio_voice.TwilioRestClient", return_value=fake_twilio):
        triggered = await check_overdue_approvals(cfg, SessionLocal)
    assert triggered == 1
    assert fake_twilio.calls.create.call_count == 2


def test_twilio_voice_prompt_and_gather_keypad_1_and_2(tmp_path) -> None:
    db_file = tmp_path / "test_twilio.db"
    cfg = Settings(
        database_url=f"sqlite:///{db_file}",
        detector_enabled=False,
        job_worker_enabled=False,
        api_dev_token="test-token",
    )
    app = create_app(cfg)

    with TestClient(app) as client:
        from apps.api.db import get_session_factory

        with get_session_factory()() as db:
            inc = Incident(title="Payments 5xx", primary_service="payments-service", severity="critical")
            db.add(inc)
            db.flush()
            run = AgentRun(incident_id=inc.id, status="awaiting_approval")
            db.add(run)
            db.flush()
            params: dict[str, Any] = {"target_version": "v1.4.0"}
            prop = RemediationProposalRow(
                run_id=run.id,
                incident_id=inc.id,
                action_type="rollback_deployment",
                target_service="payments-service",
                params=params,
                params_hash=compute_params_hash("rollback_deployment", "payments-service", params),
                rollback_plan="Re-deploy previous tag if checks fail",
                policy_status="accepted",
                status="awaiting_approval",
            )
            db.add(prop)
            db.flush()
            db.add(
                PhoneCallLogRow(
                    incident_id=inc.id,
                    proposal_id=prop.id,
                    trigger_reason="approval_timeout",
                    to_number="+15551234567",
                    call_sid="CA_GATHER_1",
                    status="initiated",
                )
            )
            db.commit()
            inc_id = str(inc.id)
            prop_id = str(prop.id)

        r_prompt = client.post(
            f"/twilio/voice/prompt?incident_id={inc_id}&proposal_id={prop_id}",
        )
        assert r_prompt.status_code == 200
        assert "<Gather" in r_prompt.text
        assert "Press 1" in r_prompt.text

        # Press 2 -> acknowledge
        r_ack = client.post(
            f"/twilio/voice/gather?incident_id={inc_id}&proposal_id={prop_id}",
            data={"Digits": "2", "CallSid": "CA_GATHER_1"},
        )
        assert r_ack.status_code == 200
        assert "acknowledged" in r_ack.text.lower()

        # Press 1 -> approve proposal
        r_app = client.post(
            f"/twilio/voice/gather?incident_id={inc_id}&proposal_id={prop_id}",
            data={"Digits": "1", "CallSid": "CA_GATHER_1"},
        )
        assert r_app.status_code == 200
        assert "approved" in r_app.text.lower()

        r_calls = client.get(f"/incidents/{inc_id}/calls", headers={"X-API-Token": "test-token"})
        assert r_calls.status_code == 200
        assert r_calls.json()["calls"][0]["status"] == "approved"
        assert r_calls.json()["calls"][0]["dtmf_digit"] == "1"
