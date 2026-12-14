"""Human approval, rejection, execution history, and audit log endpoints."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.remediation.executor import ExecutionRefusedError, rollback_execution
from agents.remediation.schemas import compute_params_hash
from apps.api.audit import write_audit
from apps.api.db import get_db, get_session_factory
from apps.api.decision_logger import record_decision_log
from apps.api.errors import ApiError
from apps.api.job_queue import enqueue_job
from apps.api.models import (
    AgentRun,
    ApprovalRow,
    AuditLogRow,
    ExecutionRow,
    Incident,
    RemediationProposalRow,
    VerificationRow,
)
from apps.api.security import resolve_operator_context
from apps.api.workflow_runner import WorkflowService
from integrations.sim_controller.client import SimControllerClient

logger = logging.getLogger(__name__)
router = APIRouter(tags=["remediation"])


def _spawn_resume_task(
    request: Request,
    *,
    svc: WorkflowService,
    incident_id: uuid.UUID,
    run_id: uuid.UUID,
    proposal_id: uuid.UUID,
    decision: str,
    operator: str,
    reason: str,
) -> None:
    tasks: set[asyncio.Task[Any]] = getattr(request.app.state, "_bg_tasks", None) or set()
    request.app.state._bg_tasks = tasks

    async def _runner() -> None:
        try:
            await svc.resume_run(
                incident_id=incident_id,
                run_id=run_id,
                proposal_id=proposal_id,
                decision=decision,
                operator=operator,
                reason=reason,
            )
        except Exception:
            logger.exception(
                "Background resume_run failed for incident=%s run=%s proposal=%s",
                incident_id,
                run_id,
                proposal_id,
            )

    task = asyncio.create_task(_runner())
    tasks.add(task)
    task.add_done_callback(tasks.discard)


class ApprovalDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", max_length=500)


def _require_operator(x_operator: str | None) -> str:
    if not x_operator or not x_operator.strip():
        raise ApiError(
            "OPERATOR_HEADER_REQUIRED",
            "X-Operator header with non-empty operator identity is required",
            status_code=400,
        )
    return x_operator.strip()


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _iso_utc(dt: datetime | None) -> str | None:
    return _ensure_utc(dt).isoformat() if dt is not None else None


def _get_workflow_service(request: Request) -> WorkflowService:
    svc = getattr(request.app.state, "workflow_service", None)
    if svc is None:
        svc = WorkflowService(
            settings=request.app.state.settings,
            session_factory=get_session_factory(),
        )
        request.app.state.workflow_service = svc
    return svc


@router.get("/incidents/{incident_id}/remediation")
async def list_remediation_proposals(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    proposals = list(
        db.execute(
            select(RemediationProposalRow)
            .where(RemediationProposalRow.incident_id == incident_id)
            .order_by(RemediationProposalRow.created_at.desc())
        ).scalars()
    )
    items: list[dict[str, Any]] = []
    for p in proposals:
        approval = db.execute(
            select(ApprovalRow).where(ApprovalRow.proposal_id == p.id)
        ).scalar_one_or_none()
        items.append(
            {
                "id": str(p.id),
                "run_id": str(p.run_id),
                "rank": p.rank,
                "action_type": p.action_type,
                "target_service": p.target_service,
                "params": p.params,
                "params_hash": p.params_hash,
                "protected": p.protected,
                "risk_level": p.risk_level,
                "rationale": p.rationale,
                "expected_outcome": p.expected_outcome,
                "rollback_plan": p.rollback_plan,
                "policy_status": p.policy_status,
                "policy_reasons": p.policy_reasons,
                "status": p.status,
                "expires_at": _iso_utc(p.expires_at),
                "created_at": _iso_utc(p.created_at),
                "approval": (
                    {
                        "id": str(approval.id),
                        "decision": approval.decision,
                        "operator": approval.operator,
                        "reason": approval.reason,
                        "decided_at": _iso_utc(approval.decided_at),
                    }
                    if approval
                    else None
                ),
            }
        )
    return {"incident_id": str(incident_id), "proposals": items}


@router.post("/remediations/{proposal_id}/approve")
async def approve_remediation(
    proposal_id: uuid.UUID,
    request: Request,
    body: ApprovalDecisionBody | None = None,
    async_exec: bool = Query(default=False),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_operator: str | None = Header(default=None, alias="X-Operator"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    op_ctx = resolve_operator_context(
        authorization=authorization,
        x_operator=x_operator,
        db=db,
        settings=request.app.state.settings,
        required_roles=("approver", "admin"),
    )
    operator = op_ctx.username
    reason = body.reason if body else ""

    proposal = db.get(RemediationProposalRow, proposal_id)
    if proposal is None:
        raise ApiError("PROPOSAL_NOT_FOUND", f"Proposal {proposal_id} not found", status_code=404)

    if proposal.policy_status != "accepted":
        raise ApiError(
            "PROPOSAL_POLICY_REJECTED",
            "Cannot approve a proposal rejected by the policy engine",
            status_code=409,
        )

    existing = db.execute(
        select(ApprovalRow).where(ApprovalRow.proposal_id == proposal_id)
    ).scalar_one_or_none()
    if existing is not None:
        raise ApiError(
            "APPROVAL_ALREADY_DECIDED",
            f"Proposal {proposal_id} already decided ({existing.decision} by {existing.operator})",
            status_code=409,
        )

    if proposal.status != "awaiting_approval":
        raise ApiError(
            "PROPOSAL_NOT_AWAITING_APPROVAL",
            f"Proposal status is {proposal.status!r}, not 'awaiting_approval'",
            status_code=409,
        )

    now = datetime.now(UTC)
    if proposal.expires_at is not None and _ensure_utc(proposal.expires_at) <= now:
        proposal.status = "expired"
        write_audit(
            db,
            event="approval.expired",
            actor=operator,
            actor_type="system",
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            payload={"proposal_id": str(proposal.id)},
        )
        db.commit()
        raise ApiError("APPROVAL_EXPIRED", "Approval TTL has expired", status_code=409)

    current_hash = compute_params_hash(
        proposal.action_type, proposal.target_service, dict(proposal.params or {})
    )
    if current_hash != proposal.params_hash:
        raise ApiError(
            "PARAMS_HASH_MISMATCH",
            "Proposal parameters hash mismatch",
            status_code=409,
        )

    approval = ApprovalRow(
        proposal_id=proposal.id,
        decision="approved",
        operator=operator,
        reason=reason,
        params_hash=current_hash,
    )
    db.add(approval)
    proposal.status = "approved"
    inc = db.get(Incident, proposal.incident_id)
    if inc is not None:
        inc.status = "remediating"
    run_row = db.get(AgentRun, proposal.run_id)
    if run_row is not None and async_exec:
        run_row.status = "running"
    write_audit(
        db,
        event="approval.approved",
        actor=operator,
        actor_type="human",
        incident_id=proposal.incident_id,
        run_id=proposal.run_id,
        payload={
            "proposal_id": str(proposal.id),
            "params_hash": current_hash,
            "reason": reason,
            "role": op_ctx.role,
            "tenant_id": op_ctx.tenant_id,
            "auth_method": op_ctx.auth_method,
        },
    )
    record_decision_log(
        db,
        request.app.state.settings,
        incident_id=proposal.incident_id,
        run_id=proposal.run_id,
        proposal_id=proposal.id,
        stage="human_approval",
        chosen_action=f"approved:{proposal.action_type} on {proposal.target_service}",
        rationale=reason or f"Approved by {operator} ({op_ctx.role})",
        confidence=1.0,
        policy_status="accepted",
        service=proposal.target_service,
    )
    if async_exec and getattr(request.app.state, "job_worker_active", False):
        enqueue_job(
            db,
            job_type="resume_remediation",
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            proposal_id=proposal.id,
            payload={"decision": "approved", "operator": operator, "reason": reason},
        )
    db.commit()
    db.refresh(approval)

    svc = _get_workflow_service(request)
    if async_exec:
        if not getattr(request.app.state, "job_worker_active", False):
            _spawn_resume_task(
                request,
                svc=svc,
                incident_id=proposal.incident_id,
                run_id=proposal.run_id,
                proposal_id=proposal.id,
                decision="approved",
                operator=operator,
                reason=reason,
            )
    else:
        await svc.resume_run(
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            proposal_id=proposal.id,
            decision="approved",
            operator=operator,
            reason=reason,
        )

    return {
        "approval_id": str(approval.id),
        "proposal_id": str(proposal.id),
        "decision": "approved",
        "operator": operator,
        "params_hash": current_hash,
        "async": async_exec,
    }


@router.post("/remediations/{proposal_id}/reject")
async def reject_remediation(
    proposal_id: uuid.UUID,
    request: Request,
    body: ApprovalDecisionBody | None = None,
    async_exec: bool = Query(default=False),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_operator: str | None = Header(default=None, alias="X-Operator"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    op_ctx = resolve_operator_context(
        authorization=authorization,
        x_operator=x_operator,
        db=db,
        settings=request.app.state.settings,
        required_roles=("approver", "admin"),
    )
    operator = op_ctx.username
    reason = body.reason if body else ""

    proposal = db.get(RemediationProposalRow, proposal_id)
    if proposal is None:
        raise ApiError("PROPOSAL_NOT_FOUND", f"Proposal {proposal_id} not found", status_code=404)

    existing = db.execute(
        select(ApprovalRow).where(ApprovalRow.proposal_id == proposal_id)
    ).scalar_one_or_none()
    if existing is not None:
        raise ApiError(
            "APPROVAL_ALREADY_DECIDED",
            f"Proposal {proposal_id} already decided ({existing.decision})",
            status_code=409,
        )

    if proposal.status != "awaiting_approval":
        raise ApiError(
            "PROPOSAL_NOT_AWAITING_APPROVAL",
            f"Proposal status is {proposal.status!r}, not 'awaiting_approval'",
            status_code=409,
        )

    approval = ApprovalRow(
        proposal_id=proposal.id,
        decision="rejected",
        operator=operator,
        reason=reason,
        params_hash=proposal.params_hash,
    )
    db.add(approval)
    proposal.status = "rejected"
    inc = db.get(Incident, proposal.incident_id)
    if inc is not None:
        inc.status = "escalated"
    write_audit(
        db,
        event="approval.rejected",
        actor=operator,
        actor_type="human",
        incident_id=proposal.incident_id,
        run_id=proposal.run_id,
        payload={
            "proposal_id": str(proposal.id),
            "reason": reason,
            "role": op_ctx.role,
            "tenant_id": op_ctx.tenant_id,
            "auth_method": op_ctx.auth_method,
        },
    )
    if async_exec and getattr(request.app.state, "job_worker_active", False):
        enqueue_job(
            db,
            job_type="resume_remediation",
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            proposal_id=proposal.id,
            payload={"decision": "rejected", "operator": operator, "reason": reason},
        )
    db.commit()
    db.refresh(approval)

    svc = _get_workflow_service(request)
    if async_exec:
        if not getattr(request.app.state, "job_worker_active", False):
            _spawn_resume_task(
                request,
                svc=svc,
                incident_id=proposal.incident_id,
                run_id=proposal.run_id,
                proposal_id=proposal.id,
                decision="rejected",
                operator=operator,
                reason=reason,
            )
    else:
        await svc.resume_run(
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            proposal_id=proposal.id,
            decision="rejected",
            operator=operator,
            reason=reason,
        )

    return {
        "approval_id": str(approval.id),
        "proposal_id": str(proposal.id),
        "decision": "rejected",
        "operator": operator,
        "async": async_exec,
    }


@router.get("/incidents/{incident_id}/executions")
async def get_incident_executions(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    rows = list(
        db.execute(
            select(ExecutionRow, RemediationProposalRow)
            .join(
                RemediationProposalRow,
                ExecutionRow.proposal_id == RemediationProposalRow.id,
            )
            .where(RemediationProposalRow.incident_id == incident_id)
            .order_by(ExecutionRow.started_at.desc())
        ).all()
    )
    items: list[dict[str, Any]] = []
    for ex, prop in rows:
        ver = (
            db.execute(
                select(VerificationRow)
                .where(VerificationRow.execution_id == ex.id)
                .order_by(VerificationRow.verified_at.desc())
            )
            .scalars()
            .first()
        )
        items.append(
            {
                "id": str(ex.id),
                "proposal_id": str(ex.proposal_id),
                "action_type": prop.action_type,
                "target_service": prop.target_service,
                "idempotency_key": ex.idempotency_key,
                "status": ex.status,
                "result": ex.result,
                "previous_state": ex.previous_state,
                "rollback_status": ex.rollback_status,
                "rollback_result": ex.rollback_result,
                "rolled_back_at": _iso_utc(ex.rolled_back_at),
                "error": ex.error,
                "started_at": _iso_utc(ex.started_at),
                "finished_at": _iso_utc(ex.finished_at),
                "verification": (
                    {
                        "id": str(ver.id),
                        "recovered": ver.recovered,
                        "consecutive_healthy": ver.consecutive_healthy,
                        "checks": ver.checks,
                        "summary": ver.summary,
                        "verified_at": _iso_utc(ver.verified_at),
                    }
                    if ver
                    else None
                ),
            }
        )
    return {"incident_id": str(incident_id), "executions": items}


@router.get("/incidents/{incident_id}/audit")
async def get_incident_audit(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    rows = list(
        db.execute(
            select(AuditLogRow)
            .where(AuditLogRow.incident_id == incident_id)
            .order_by(AuditLogRow.id.asc())
        ).scalars()
    )
    return {
        "incident_id": str(incident_id),
        "audit": [
            {
                "id": r.id,
                "run_id": str(r.run_id) if r.run_id else None,
                "actor": r.actor,
                "actor_type": r.actor_type,
                "event": r.event,
                "payload": r.payload,
                "ts": _iso_utc(r.ts),
            }
            for r in rows
        ],
    }


@router.post("/executions/{execution_id}/rollback")
async def manual_rollback_execution(
    execution_id: uuid.UUID,
    request: Request,
    body: ApprovalDecisionBody | None = None,
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_operator: str | None = Header(default=None, alias="X-Operator"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    op_ctx = resolve_operator_context(
        authorization=authorization,
        x_operator=x_operator,
        db=db,
        settings=request.app.state.settings,
        required_roles=("approver", "admin"),
    )
    operator = op_ctx.username
    reason = (body.reason if body else "") or f"Manual rollback triggered by {operator}"

    ex = db.get(ExecutionRow, execution_id)
    if ex is None:
        raise ApiError("EXECUTION_NOT_FOUND", f"Execution {execution_id} not found", status_code=404)

    prop = db.get(RemediationProposalRow, ex.proposal_id)
    cfg = request.app.state.settings
    sim_client = SimControllerClient(
        base_url=cfg.sim_controller_url,
        token=cfg.sim_controller_token,
    )
    try:
        updated = await rollback_execution(
            db,
            execution_id=execution_id,
            sim_client=sim_client,
            actor=operator,
            actor_type="human",
            reason=reason,
            timeout_seconds=float(cfg.execution_timeout_seconds),
        )
    except ExecutionRefusedError as exc:
        raise ApiError(exc.code, exc.message, status_code=409) from exc

    if prop is not None:
        record_decision_log(
            db,
            cfg,
            incident_id=prop.incident_id,
            run_id=prop.run_id,
            proposal_id=prop.id,
            stage="manual_rollback",
            chosen_action=f"rollback({prop.action_type} on {prop.target_service})",
            rationale=reason,
            confidence=1.0,
            policy_status=updated.rollback_status,
            service=prop.target_service,
        )
        if updated.rollback_status != "succeeded":
            from integrations.twilio_voice import place_oncall_alert_call

            inc = db.get(Incident, prop.incident_id)
            await place_oncall_alert_call(
                db,
                cfg,
                incident_id=prop.incident_id,
                proposal_id=prop.id,
                trigger_reason="rollback_failed",
                incident_title=inc.title if inc else f"Rollback failed on {prop.target_service}",
                service=prop.target_service,
                message=f"Manual rollback failed on {prop.target_service}",
            )
        db.commit()

    return {
        "execution_id": str(updated.id),
        "proposal_id": str(updated.proposal_id),
        "rollback_status": updated.rollback_status,
        "rollback_result": updated.rollback_result,
        "rolled_back_at": _iso_utc(updated.rolled_back_at),
    }
