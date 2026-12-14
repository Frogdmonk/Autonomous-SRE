"""Tests for the 5 enterprise production hardening pillars."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from agents.remediation.executor import execute_approved_proposal
from agents.remediation.schemas import compute_params_hash
from agents.security.pii_redactor import redact_pii, reset_redaction_stats
from apps.api.config import Settings
from apps.api.integrations_ops import verify_slack_signature
from apps.api.job_queue import claim_next_job, enqueue_job, recover_stale_leases
from apps.api.main import create_app
from apps.api.models import (
    AgentRun,
    AuditLogRow,
    Base,
    DurableJobRow,
    Incident,
    RemediationProposalRow,
)
from apps.api.security import create_operator_jwt, seed_default_operators, verify_operator_jwt
from integrations.groq.client import GroqClient
from integrations.remediation_backends import KubernetesBackend
from integrations.sim_controller.client import SimControllerClient
from simulations.scenarios.loader import load_chaos_scenarios, load_eval_scenarios


def _make_db() -> sessionmaker[Session]:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


class _DummyResponse:
    def __init__(self, text: str) -> None:
        self.content = text
        self.usage_metadata = {"input_tokens": 12, "output_tokens": 5, "total_tokens": 17}


class _RecordingChatModel:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.seen_prompts: list[str] = []

    async def ainvoke(self, messages: list[Any]) -> _DummyResponse:
        self.seen_prompts.append("\n".join(str(m.content) for m in messages))
        return _DummyResponse(self.reply)


class _SimpleSchema(BaseModel):
    status: str


def test_pii_redactor_scrubs_secrets_and_preserves_internal_mesh_ips() -> None:
    reset_redaction_stats()
    raw = (
        "user=maya.lin@example.com phone=+1-415-555-0192 card=4532-0151-1283-0366 "
        "ssn=123-45-6789 key=gsk_demoSecretKey1234567890 password=SuperSecret99 "
        "public=54.239.28.85 internal=10.24.0.18 local=127.0.0.1"
    )
    rep = redact_pii(raw)
    assert "[REDACTED_EMAIL]" in rep.redacted_text
    assert "[REDACTED_PHONE]" in rep.redacted_text
    assert "[REDACTED_CARD]" in rep.redacted_text
    assert "[REDACTED_SSN]" in rep.redacted_text
    assert "[REDACTED_API_KEY]" in rep.redacted_text
    assert "[REDACTED_SECRET]" in rep.redacted_text
    assert "[REDACTED_IP]" in rep.redacted_text
    assert "54.239.28.85" not in rep.redacted_text
    assert "maya.lin@example.com" not in rep.redacted_text
    assert "4532-0151-1283-0366" not in rep.redacted_text
    assert "SuperSecret99" not in rep.redacted_text
    # Internal service mesh & loopback IPs MUST stay intact for SRE root cause diagnostics
    assert "10.24.0.18" in rep.redacted_text
    assert "127.0.0.1" in rep.redacted_text


@pytest.mark.asyncio
async def test_groq_client_redacts_prompts_before_model_invocation() -> None:
    recorder = _RecordingChatModel('{"status": "ok"}')
    client = GroqClient(chat_model=recorder, redact_pii_enabled=True)
    res = await client.structured_output(
        _SimpleSchema,
        system_prompt="Analyze incident logs safely.",
        user_prompt="Customer alice@bank.com failed auth with key gsk_testTokenAbcdef12345678",
    )
    assert res.parsed.status == "ok"
    assert res.pii_redacted_count >= 2
    assert "alice@bank.com" not in recorder.seen_prompts[0]
    assert "gsk_testTokenAbcdef12345678" not in recorder.seen_prompts[0]
    assert "[REDACTED_EMAIL]" in recorder.seen_prompts[0]


@pytest.mark.asyncio
async def test_kubernetes_backend_executes_patch_via_executor() -> None:
    SessionLocal = _make_db()
    sent: list[tuple[str, str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8")) if req.content else None
        sent.append((req.method, str(req.url), body))
        if req.url.path.endswith("/deployments"):
            return httpx.Response(200, json={"items": [{"metadata": {"name": "payments-service"}}]})
        return httpx.Response(200, json={"kind": "Deployment", "status": {"replicas": 3}})

    k8s = KubernetesBackend(
        api_server="https://k8s.test",
        bearer_token="k8s-tok",
        namespace="prod-ecom",
        dry_run=True,
        transport=httpx.MockTransport(handler),
    )
    dummy_sim = SimControllerClient("http://sim.test", "change-me-locally")

    with SessionLocal() as db:
        inc = Incident(title="High 5xx", primary_service="payments-service", severity="critical")
        db.add(inc)
        db.flush()
        run = AgentRun(incident_id=inc.id, status="awaiting_approval")
        db.add(run)
        db.flush()
        params = {"target_version": "v1.4.0"}
        prop = RemediationProposalRow(
            run_id=run.id,
            incident_id=inc.id,
            rank=1,
            action_type="rollback_deployment",
            target_service="payments-service",
            params=params,
            params_hash=compute_params_hash("rollback_deployment", "payments-service", params),
            protected=True,
            risk_level="medium",
            rationale="Rollback bad v1.4.2",
            expected_outcome="5xx drops",
            rollback_plan="Re-deploy",
            policy_status="accepted",
            status="approved",
            expires_at=datetime.now(UTC) + timedelta(minutes=30),
        )
        db.add(prop)
        db.flush()
        from apps.api.models import ApprovalRow

        db.add(
            ApprovalRow(
                proposal_id=prop.id,
                decision="approved",
                operator="alice.sre",
                params_hash=prop.params_hash,
            )
        )
        db.commit()

        exec_row = await execute_approved_proposal(
            db, proposal_id=prop.id, sim_client=dummy_sim, backend=k8s
        )
        assert exec_row.status == "succeeded"
        assert exec_row.result["backend"] == "kubernetes"
        assert any(
            m == "PATCH"
            and "/apis/apps/v1/namespaces/prod-ecom/deployments/payments-service" in u
            and "dryRun=All" in u
            for m, u, _ in sent
        )


def test_jwt_and_rbac_viewer_blocked_from_approvals() -> None:
    cfg = Settings(
        database_url="sqlite:///:memory:",
        auth_jwt_secret="unit-test-secret-key",
        detector_enabled=False,
        job_worker_enabled=False,
    )
    app = create_app(cfg)
    Base.metadata.create_all(app.state.engine)
    SessionLocal = sessionmaker(bind=app.state.engine)

    with SessionLocal() as db:
        seed_default_operators(db)
        inc = Incident(title="Slow checkout", primary_service="checkout-api", severity="warning")
        db.add(inc)
        db.flush()
        run = AgentRun(incident_id=inc.id, status="awaiting_approval")
        db.add(run)
        db.flush()
        prop = RemediationProposalRow(
            run_id=run.id,
            incident_id=inc.id,
            rank=1,
            action_type="restart_service",
            target_service="checkout-api",
            params={},
            params_hash=compute_params_hash("restart_service", "checkout-api", {}),
            protected=True,
            risk_level="low",
            rationale="Restart pod",
            expected_outcome="Latency normalizes",
            rollback_plan="None",
            policy_status="accepted",
            status="awaiting_approval",
            expires_at=datetime.now(UTC) + timedelta(minutes=30),
        )
        db.add(prop)
        db.commit()
        prop_id = prop.id

    viewer_jwt = create_operator_jwt(
        username="carol.viewer", role="viewer", secret="unit-test-secret-key"
    )
    claims = verify_operator_jwt(viewer_jwt, secret="unit-test-secret-key")
    assert claims["sub"] == "carol.viewer"

    client = TestClient(app)
    res_viewer = client.post(
        f"/remediations/{prop_id}/approve",
        headers={"Authorization": f"Bearer {viewer_jwt}"},
        json={"reason": "viewer trying to execute"},
    )
    assert res_viewer.status_code == 403
    assert res_viewer.json()["error"]["code"] == "INSUFFICIENT_ROLE"

    tampered = client.get(
        "/enterprise/auth/me",
        headers={"Authorization": f"Bearer {viewer_jwt[:-4]}XXXX"},
    )
    assert tampered.status_code == 401


def test_durable_job_queue_recovers_expired_worker_leases() -> None:
    SessionLocal = _make_db()
    with SessionLocal() as db:
        stale = DurableJobRow(
            job_type="investigate",
            incident_id=uuid.uuid4(),
            run_id=uuid.uuid4(),
            status="running",
            attempts=1,
            max_attempts=3,
            worker_id="crashed-worker:999",
            lease_expires_at=datetime.now(UTC) - timedelta(seconds=30),
        )
        db.add(stale)
        db.commit()
        stale_id = stale.id

    recovered = recover_stale_leases(SessionLocal)
    assert recovered == 1

    with SessionLocal() as db:
        job = db.get(DurableJobRow, stale_id)
        assert job is not None
        assert job.status == "queued"
        assert job.worker_id is None
        audits = db.query(AuditLogRow).filter(AuditLogRow.event == "job.lease_recovered").all()
        assert len(audits) == 1

        claimed = claim_next_job(db, worker_id="healthy-worker:1")
        assert claimed is not None
        assert claimed.id == stale_id
        assert claimed.status == "running"
        assert claimed.attempts == 2

        queued2 = enqueue_job(db, job_type="investigate", incident_id=uuid.uuid4())
        assert queued2.status == "queued"


def test_slack_signature_pagerduty_webhook_and_chaos_isolation() -> None:
    secret = "slack-signing-secret-xyz"
    ts = str(int(time.time()))
    raw_body = json.dumps({"action_value": "approve:123", "user": "alice.sre"}).encode("utf-8")
    sig = "v0=" + hmac.new(
        secret.encode("utf-8"), b"v0:" + ts.encode("utf-8") + b":" + raw_body, hashlib.sha256
    ).hexdigest()

    assert verify_slack_signature(
        signing_secret=secret, timestamp=ts, raw_body=raw_body, signature=sig
    )
    assert not verify_slack_signature(
        signing_secret=secret, timestamp=ts, raw_body=raw_body, signature="v0=deadbeef"
    )

    cfg = Settings(
        database_url="sqlite:///:memory:",
        slack_signing_secret=secret,
        detector_enabled=False,
        job_worker_enabled=False,
    )
    app = create_app(cfg)
    Base.metadata.create_all(app.state.engine)
    app.state.job_worker_active = True  # avoid spawning async background task during unit test
    client = TestClient(app)

    pd_res = client.post(
        "/enterprise/webhooks/pagerduty",
        json={
            "summary": "Checkout 5xx spike",
            "service": "payments-service",
            "severity": "critical",
        },
    )
    assert pd_res.status_code == 200
    assert pd_res.json()["status"] == "accepted"

    # Chaos scenarios load 3 multi-fault suites without altering the 25 core eval scenarios
    chaos = load_chaos_scenarios()
    assert len(chaos) == 3
    assert "cascading_checkout_outage" in chaos
    assert len(load_eval_scenarios()) == 25
