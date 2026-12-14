"""Enterprise API router: PII shield, RBAC/JWT, K8s dry-run, durable jobs, webhooks & chaos."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agents.remediation.schemas import compute_params_hash
from agents.security.pii_redactor import get_redaction_stats, redact_pii
from apps.api.audit import write_audit
from apps.api.db import get_db, get_session_factory
from apps.api.errors import ApiError
from apps.api.integrations_ops import (
    build_slack_approval_blocks,
    search_runbooks,
    verify_slack_signature,
)
from apps.api.job_queue import enqueue_job
from apps.api.models import (
    AgentRun,
    ApprovalRow,
    DurableJobRow,
    Incident,
    OperatorUserRow,
    RemediationProposalRow,
    RunbookRow,
    WebhookIntegrationRow,
)
from apps.api.security import (
    VALID_ROLES,
    create_operator_jwt,
    verify_operator_jwt,
)
from integrations.remediation_backends import build_k8s_patch_spec
from integrations.sim_controller.client import SimControllerClient, SimControllerError
from simulations.scenarios.loader import load_chaos_scenarios

router = APIRouter(prefix="/enterprise", tags=["enterprise"])


class PiiTestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20000)


class IssueTokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=100)


class CreateOperatorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=2, max_length=64)
    email: str = Field(min_length=3, max_length=120)
    role: Literal["viewer", "approver", "admin"] = "approver"
    tenant_id: str = Field(default="default", min_length=1, max_length=64)


class K8sPreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_type: Literal[
        "restart_service",
        "rollback_deployment",
        "scale_service",
        "clear_cache",
        "toggle_feature_flag",
    ]
    target_service: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    namespace: str = Field(default="production", min_length=1, max_length=64)
    dry_run: bool = True


class CreateRunbookBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(min_length=2, max_length=100)
    title: str = Field(min_length=3, max_length=200)
    service: str = Field(default="*", min_length=1, max_length=64)
    tags: list[str] = Field(default_factory=list)
    content_markdown: str = Field(min_length=10)


class CreateIntegrationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=100)
    kind: Literal["slack", "pagerduty", "jira", "generic"] = "slack"
    webhook_url: str = Field(min_length=8, max_length=500)
    events: list[str] = Field(default_factory=lambda: ["incident.opened", "approval.required"])


class PagerDutyInboundBody(BaseModel):
    model_config = ConfigDict(extra="allow")
    summary: str = Field(default="PagerDuty High Error Rate Alert", max_length=300)
    service: str = Field(default="payments-service", max_length=64)
    severity: Literal["info", "warning", "critical"] = "critical"
    dedup_key: str = Field(default="", max_length=120)
    source: str = Field(default="pagerduty-events-v2", max_length=80)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).isoformat()
    return dt.astimezone(UTC).isoformat()


@router.get("/status")
async def enterprise_status(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    cfg = request.app.state.settings
    users_count = db.execute(select(func.count(OperatorUserRow.id))).scalar() or 0
    jobs_total = db.execute(select(func.count(DurableJobRow.id))).scalar() or 0
    jobs_queued = (
        db.execute(
            select(func.count(DurableJobRow.id)).where(DurableJobRow.status == "queued")
        ).scalar()
        or 0
    )
    jobs_running = (
        db.execute(
            select(func.count(DurableJobRow.id)).where(DurableJobRow.status == "running")
        ).scalar()
        or 0
    )
    jobs_completed = (
        db.execute(
            select(func.count(DurableJobRow.id)).where(DurableJobRow.status == "completed")
        ).scalar()
        or 0
    )
    jobs_dead_letter = (
        db.execute(
            select(func.count(DurableJobRow.id)).where(DurableJobRow.status == "dead_letter")
        ).scalar()
        or 0
    )
    runbooks_count = db.execute(select(func.count(RunbookRow.id))).scalar() or 0
    webhooks_count = db.execute(select(func.count(WebhookIntegrationRow.id))).scalar() or 0
    chaos = load_chaos_scenarios()

    return {
        "pii_shield": {
            "enabled": True,
            "stats": get_redaction_stats(),
        },
        "remediation_backend": {
            "active": cfg.remediation_backend,
            "k8s_namespace": cfg.k8s_namespace,
            "k8s_dry_run": cfg.k8s_dry_run,
            "k8s_cluster_configured": bool(cfg.k8s_api_server),
        },
        "rbac": {
            "jwt_algorithm": "HS256",
            "strict_mode": cfg.rbac_strict_mode,
            "operators_count": int(users_count),
            "roles": list(VALID_ROLES),
        },
        "durable_jobs": {
            "worker_active": bool(getattr(request.app.state, "job_worker_active", False)),
            "total": int(jobs_total),
            "queued": int(jobs_queued),
            "running": int(jobs_running),
            "completed": int(jobs_completed),
            "dead_letter": int(jobs_dead_letter),
        },
        "integrations": {
            "runbooks_count": int(runbooks_count),
            "webhooks_count": int(webhooks_count),
            "slack_signing_configured": bool(cfg.slack_signing_secret),
            "chaos_scenarios_count": len(chaos),
        },
    }


@router.post("/pii/test")
async def test_pii_redaction(body: PiiTestBody) -> dict[str, Any]:
    report = redact_pii(body.text, track_stats=True)
    return {
        "redacted_text": report.redacted_text,
        "total_redactions": report.total_redactions,
        "counts_by_type": report.counts_by_type,
        "cumulative_stats": get_redaction_stats(),
    }


@router.post("/auth/token")
async def issue_operator_token(
    body: IssueTokenBody,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    user = db.execute(
        select(OperatorUserRow).where(OperatorUserRow.username == body.username.strip())
    ).scalar_one_or_none()
    if user is None or not user.active:
        raise ApiError(
            "OPERATOR_NOT_FOUND",
            f"Active operator {body.username!r} not found in RBAC directory",
            status_code=404,
        )
    token = create_operator_jwt(
        username=user.username,
        role=user.role,
        tenant_id=user.tenant_id,
        secret=cfg.auth_jwt_secret,
        ttl_minutes=cfg.auth_jwt_ttl_minutes,
    )
    return {
        "access_token": token,
        "token_type": "Bearer",
        "username": user.username,
        "role": user.role,
        "tenant_id": user.tenant_id,
        "expires_in_seconds": cfg.auth_jwt_ttl_minutes * 60,
    }


@router.get("/auth/me")
async def verify_token_me(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, Any]:
    if not authorization or not authorization.strip().lower().startswith("bearer "):
        raise ApiError("AUTH_REQUIRED", "Missing Bearer JWT token", status_code=401)
    tok = authorization.strip()[7:].strip()
    claims = verify_operator_jwt(tok, secret=request.app.state.settings.auth_jwt_secret)
    return {"valid": True, "claims": claims}


@router.get("/users")
async def list_operators(db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = list(
        db.execute(select(OperatorUserRow).order_by(OperatorUserRow.created_at.asc())).scalars()
    )
    return {
        "users": [
            {
                "id": str(u.id),
                "username": u.username,
                "email": u.email,
                "role": u.role,
                "tenant_id": u.tenant_id,
                "active": u.active,
                "created_at": _iso(u.created_at),
            }
            for u in rows
        ]
    }


@router.post("/users")
async def create_operator(
    body: CreateOperatorBody, db: Session = Depends(get_db)
) -> dict[str, Any]:
    uname = body.username.strip()
    existing = db.execute(
        select(OperatorUserRow).where(OperatorUserRow.username == uname)
    ).scalar_one_or_none()
    if existing is not None:
        raise ApiError("USER_EXISTS", f"Operator {uname!r} already exists", status_code=409)
    user = OperatorUserRow(
        username=uname,
        email=body.email.strip(),
        role=body.role,
        tenant_id=body.tenant_id.strip(),
        active=True,
    )
    db.add(user)
    write_audit(
        db,
        event="rbac.user_created",
        actor="rbac-admin",
        actor_type="human",
        payload={"username": uname, "role": body.role, "tenant_id": body.tenant_id},
    )
    db.commit()
    db.refresh(user)
    return {
        "id": str(user.id),
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "tenant_id": user.tenant_id,
        "active": user.active,
        "created_at": _iso(user.created_at),
    }


@router.post("/k8s/preview")
async def preview_k8s_patch(body: K8sPreviewBody) -> dict[str, Any]:
    return build_k8s_patch_spec(
        action_type=body.action_type,
        target_service=body.target_service,
        params=body.params,
        namespace=body.namespace,
        dry_run=body.dry_run,
    )


@router.get("/jobs")
async def list_durable_jobs(
    limit: int = Query(default=40, ge=1, le=200),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    jobs = list(
        db.execute(
            select(DurableJobRow).order_by(DurableJobRow.created_at.desc()).limit(limit)
        ).scalars()
    )
    return {
        "jobs": [
            {
                "id": str(j.id),
                "job_type": j.job_type,
                "incident_id": str(j.incident_id) if j.incident_id else None,
                "run_id": str(j.run_id) if j.run_id else None,
                "proposal_id": str(j.proposal_id) if j.proposal_id else None,
                "status": j.status,
                "attempts": j.attempts,
                "max_attempts": j.max_attempts,
                "worker_id": j.worker_id,
                "last_error": j.last_error,
                "created_at": _iso(j.created_at),
                "started_at": _iso(j.started_at),
                "finished_at": _iso(j.finished_at),
            }
            for j in jobs
        ]
    }


@router.post("/jobs/{job_id}/retry")
async def retry_durable_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    job = db.get(DurableJobRow, job_id)
    if job is None:
        raise ApiError("JOB_NOT_FOUND", f"Job {job_id} not found", status_code=404)
    job.status = "queued"
    job.attempts = 0
    job.last_error = None
    job.lease_expires_at = None
    write_audit(
        db,
        event="job.requeued",
        actor="operator",
        actor_type="human",
        incident_id=job.incident_id,
        run_id=job.run_id,
        payload={"job_id": str(job.id)},
    )
    db.commit()
    return {"id": str(job.id), "status": job.status}


@router.get("/runbooks")
async def list_runbooks(db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = list(db.execute(select(RunbookRow).order_by(RunbookRow.updated_at.desc())).scalars())
    return {
        "runbooks": [
            {
                "id": str(r.id),
                "slug": r.slug,
                "title": r.title,
                "service": r.service,
                "tags": r.tags,
                "content_markdown": r.content_markdown,
                "source": r.source,
                "updated_at": _iso(r.updated_at),
            }
            for r in rows
        ]
    }


@router.get("/runbooks/search")
async def search_runbooks_api(
    q: str = Query(default=""),
    service: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    matches = search_runbooks(db, q, service=service, limit=5)
    return {
        "runbooks": [
            {
                "id": str(r.id),
                "slug": r.slug,
                "title": r.title,
                "service": r.service,
                "tags": r.tags,
                "content_markdown": r.content_markdown,
            }
            for r in matches
        ]
    }


@router.post("/runbooks")
async def create_runbook(body: CreateRunbookBody, db: Session = Depends(get_db)) -> dict[str, Any]:
    rb = RunbookRow(
        slug=body.slug.strip().lower(),
        title=body.title.strip(),
        service=body.service.strip(),
        tags=[t.strip().lower() for t in body.tags if t.strip()],
        content_markdown=body.content_markdown,
        source="operator",
    )
    db.add(rb)
    db.commit()
    db.refresh(rb)
    return {
        "id": str(rb.id),
        "slug": rb.slug,
        "title": rb.title,
        "service": rb.service,
        "tags": rb.tags,
        "content_markdown": rb.content_markdown,
        "source": rb.source,
        "updated_at": _iso(rb.updated_at),
    }


@router.get("/integrations")
async def list_integrations(db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = list(
        db.execute(
            select(WebhookIntegrationRow).order_by(WebhookIntegrationRow.created_at.desc())
        ).scalars()
    )
    return {
        "integrations": [
            {
                "id": str(w.id),
                "name": w.name,
                "kind": w.kind,
                "webhook_url": w.webhook_url,
                "events": w.events,
                "enabled": w.enabled,
                "last_status": w.last_status,
                "last_delivered_at": _iso(w.last_delivered_at),
            }
            for w in rows
        ]
    }


@router.post("/integrations")
async def create_integration(
    body: CreateIntegrationBody, db: Session = Depends(get_db)
) -> dict[str, Any]:
    row = WebhookIntegrationRow(
        name=body.name.strip(),
        kind=body.kind,
        webhook_url=body.webhook_url.strip(),
        events=body.events,
        enabled=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": str(row.id),
        "name": row.name,
        "kind": row.kind,
        "webhook_url": row.webhook_url,
        "events": row.events,
        "enabled": row.enabled,
    }


@router.delete("/integrations/{integration_id}")
async def delete_integration(
    integration_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    row = db.get(WebhookIntegrationRow, integration_id)
    if row is None:
        raise ApiError("INTEGRATION_NOT_FOUND", "Webhook integration not found", status_code=404)
    db.delete(row)
    db.commit()
    return {"status": "deleted"}


@router.get("/slack/preview")
async def preview_slack_card(db: Session = Depends(get_db)) -> dict[str, Any]:
    prop = (
        db.execute(
            select(RemediationProposalRow)
            .where(RemediationProposalRow.status == "awaiting_approval")
            .order_by(RemediationProposalRow.created_at.desc())
        )
        .scalars()
        .first()
    )
    inc = db.get(Incident, prop.incident_id) if prop else None
    return build_slack_approval_blocks(proposal=prop, incident=inc)


@router.post("/webhooks/pagerduty")
async def pagerduty_inbound_webhook(
    body: PagerDutyInboundBody,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Receive PagerDuty webhook, open incident, and enqueue durable AI investigation."""
    inc = Incident(
        title=f"[PagerDuty] {body.summary}",
        primary_service=body.service,
        severity=body.severity,
        status="open",
    )
    db.add(inc)
    db.flush()

    run = AgentRun(incident_id=inc.id, status="queued")
    db.add(run)
    db.flush()

    job = enqueue_job(
        db,
        job_type="investigate",
        incident_id=inc.id,
        run_id=run.id,
        payload={"source": body.source, "dedup_key": body.dedup_key},
    )
    write_audit(
        db,
        event="webhook.pagerduty_received",
        actor=body.source,
        actor_type="system",
        incident_id=inc.id,
        run_id=run.id,
        payload={"summary": body.summary, "service": body.service, "job_id": str(job.id)},
    )
    db.commit()

    if not getattr(request.app.state, "job_worker_active", False):
        from apps.api.workflow_runner import WorkflowService

        svc = getattr(request.app.state, "workflow_service", None) or WorkflowService(
            settings=request.app.state.settings,
            session_factory=get_session_factory(),
        )
        request.app.state.workflow_service = svc

        async def _bg() -> None:
            try:
                await svc.start_run(inc.id, run.id)
            except Exception:
                pass

        asyncio.create_task(_bg())

    return {
        "status": "accepted",
        "incident_id": str(inc.id),
        "run_id": str(run.id),
        "job_id": str(job.id),
    }


@router.post("/webhooks/slack/interactive")
async def slack_interactive_callback(
    request: Request,
    x_slack_signature: str | None = Header(default=None, alias="X-Slack-Signature"),
    x_slack_request_timestamp: str | None = Header(
        default=None, alias="X-Slack-Request-Timestamp"
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Handle Slack interactive Block Kit approve:<id> / reject:<id> callbacks."""
    raw = await request.body()
    cfg = request.app.state.settings
    if cfg.slack_signing_secret:
        ok = verify_slack_signature(
            signing_secret=cfg.slack_signing_secret,
            timestamp=x_slack_request_timestamp or "",
            raw_body=raw,
            signature=x_slack_signature or "",
        )
        if not ok:
            raise ApiError(
                "INVALID_SLACK_SIGNATURE", "Slack signature check failed", status_code=401
            )

    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ApiError("INVALID_PAYLOAD", "Expected JSON payload", status_code=400) from exc

    action_val = str(data.get("action_value") or "")
    slack_user = str(data.get("user") or "slack-operator").strip()
    if ":" not in action_val:
        raise ApiError(
            "INVALID_ACTION_VALUE",
            "Expected 'approve:<uuid>' or 'reject:<uuid>'",
            status_code=400,
        )
    verb, raw_id = action_val.split(":", 1)
    if verb not in ("approve", "reject"):
        raise ApiError("INVALID_ACTION_VERB", f"Unsupported verb {verb!r}", status_code=400)

    prop = db.get(RemediationProposalRow, uuid.UUID(raw_id))
    if prop is None:
        raise ApiError("PROPOSAL_NOT_FOUND", "Proposal not found", status_code=404)
    if prop.status != "awaiting_approval":
        raise ApiError(
            "PROPOSAL_NOT_AWAITING_APPROVAL", f"Status is {prop.status!r}", status_code=409
        )

    decision = "approved" if verb == "approve" else "rejected"
    current_hash = compute_params_hash(
        prop.action_type, prop.target_service, dict(prop.params or {})
    )
    db.add(
        ApprovalRow(
            proposal_id=prop.id,
            decision=decision,
            operator=slack_user,
            reason=f"Decided via Slack Block Kit ({slack_user})",
            params_hash=current_hash,
        )
    )
    prop.status = decision
    job = enqueue_job(
        db,
        job_type="resume_remediation",
        incident_id=prop.incident_id,
        run_id=prop.run_id,
        proposal_id=prop.id,
        payload={"decision": decision, "operator": slack_user, "reason": "Slack interactive"},
    )
    write_audit(
        db,
        event=f"approval.{decision}",
        actor=slack_user,
        actor_type="human",
        incident_id=prop.incident_id,
        run_id=prop.run_id,
        payload={"proposal_id": str(prop.id), "channel": "slack", "job_id": str(job.id)},
    )
    db.commit()
    return {"status": decision, "proposal_id": str(prop.id), "job_id": str(job.id)}


@router.get("/chaos")
async def list_chaos() -> dict[str, Any]:
    chaos = load_chaos_scenarios()
    return {
        "scenarios": [
            {
                "name": s.name,
                "description": s.description,
                "expected_alerts": s.expected_alerts,
                "fault_steps": [st.model_dump() for st in s.fault_steps],
            }
            for s in chaos.values()
        ]
    }


@router.post("/chaos/{name}/trigger")
async def trigger_chaos_scenario(
    name: str,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    chaos = load_chaos_scenarios()
    spec = chaos.get(name)
    if spec is None:
        raise ApiError(
            "UNKNOWN_CHAOS_SCENARIO", f"Unknown chaos scenario {name!r}", status_code=404
        )

    cfg = request.app.state.settings
    sim = SimControllerClient(cfg.sim_controller_url, cfg.sim_controller_token)
    applied: list[dict[str, Any]] = []
    try:
        for step in spec.fault_steps:
            res = await sim.inject_fault(
                step.service,
                step.kind,
                duration_seconds=step.duration_seconds,
            )
            applied.append({"service": step.service, "kind": step.kind, "result": res})
    except SimControllerError as exc:
        raise ApiError(
            "SIM_CONTROLLER_ERROR", str(exc), status_code=exc.status_code or 502
        ) from exc

    await asyncio.sleep(4.0)

    primary_svc = spec.fault_steps[0].service if spec.fault_steps else "checkout-api"
    inc = Incident(
        title=f"[Multi-Fault Chaos] {name} across {len(spec.fault_steps)} services",
        primary_service=primary_svc,
        severity="critical",
        status="open",
    )
    db.add(inc)
    db.flush()
    run = AgentRun(incident_id=inc.id, status="queued")
    db.add(run)
    db.flush()
    job = enqueue_job(
        db,
        job_type="investigate",
        incident_id=inc.id,
        run_id=run.id,
        payload={"chaos_scenario": name, "steps": len(applied)},
    )
    write_audit(
        db,
        event="chaos.triggered",
        actor="chaos-engine",
        actor_type="system",
        incident_id=inc.id,
        run_id=run.id,
        payload={"scenario": name, "applied": [f"{a['service']}:{a['kind']}" for a in applied]},
    )
    db.commit()

    return {
        "scenario": name,
        "incident_id": str(inc.id),
        "run_id": str(run.id),
        "job_id": str(job.id),
        "applied": applied,
    }
