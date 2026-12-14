"""Incident management, investigation trigger, evidence, hypotheses, and similar-incident routes."""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.audit import write_audit
from apps.api.db import get_db, get_session_factory
from apps.api.errors import ApiError
from apps.api.models import (
    AgentRun,
    Alert,
    DecisionLogRow,
    EvidenceItemRow,
    HistoricalIncidentRow,
    HistoricalMatchRow,
    HypothesisRow,
    Incident,
)
from apps.api.workflow_runner import WorkflowService
from integrations.twilio_voice import place_oncall_alert_call

router = APIRouter(prefix="/incidents", tags=["incidents"])


class CreateIncidentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=200)
    primary_service: str = Field(default="inventory-service")
    severity: str = Field(default="warning")


def _get_workflow_service(request: Request) -> WorkflowService:
    svc = getattr(request.app.state, "workflow_service", None)
    if svc is None:
        svc = WorkflowService(
            settings=request.app.state.settings,
            session_factory=get_session_factory(),
        )
        request.app.state.workflow_service = svc
    return svc


def _serialize_incident(inc: Incident, latest_run: AgentRun | None = None) -> dict[str, Any]:
    return {
        "id": str(inc.id),
        "title": inc.title,
        "status": inc.status,
        "severity": inc.severity,
        "primary_service": inc.primary_service,
        "fingerprint": inc.fingerprint,
        "opened_at": inc.opened_at.isoformat() if inc.opened_at else None,
        "resolved_at": inc.resolved_at.isoformat() if inc.resolved_at else None,
        "latest_run_id": str(latest_run.id) if latest_run else None,
        "latest_run_status": latest_run.status if latest_run else None,
    }


@router.get("")
async def list_incidents(
    status: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Incident).order_by(Incident.opened_at.desc())
    if status == "active":
        stmt = stmt.where(
            Incident.status.in_(
                ("open", "investigating", "awaiting_approval", "remediating", "escalated")
            )
        )
    elif status == "resolved":
        stmt = stmt.where(Incident.status.in_(("resolved", "closed")))
    elif status:
        stmt = stmt.where(Incident.status == status)

    incidents = list(db.execute(stmt).scalars())
    items: list[dict[str, Any]] = []
    for inc in incidents:
        latest = (
            db.execute(
                select(AgentRun)
                .where(AgentRun.incident_id == inc.id)
                .order_by(AgentRun.started_at.desc())
            )
            .scalars()
            .first()
        )
        items.append(_serialize_incident(inc, latest))
    return {"incidents": items, "total": len(items)}


@router.post("", status_code=201)
async def create_incident(
    body: CreateIncidentRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    severity = body.severity if body.severity in ("info", "warning", "critical") else "warning"
    inc = Incident(
        title=body.title,
        primary_service=body.primary_service,
        severity=severity,
        status="open",
    )
    db.add(inc)
    db.flush()
    write_audit(
        db,
        event="incident.opened",
        actor="operator-api",
        actor_type="human",
        incident_id=inc.id,
        payload={"title": inc.title, "primary_service": inc.primary_service},
    )
    db.commit()
    db.refresh(inc)
    if severity == "critical":
        logging.getLogger("apps.api.incidents").critical(
            "Incident reported on %s: %s", inc.primary_service, inc.title
        )
        await place_oncall_alert_call(
            db,
            request.app.state.settings,
            incident_id=inc.id,
            trigger_reason="critical_incident",
            incident_title=inc.title,
            service=inc.primary_service,
            message=f"Critical incident opened on {inc.primary_service}: {inc.title}",
        )
    return _serialize_incident(inc)


@router.get("/{incident_id}/decisions")
async def get_incident_decisions(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    rows = list(
        db.execute(
            select(DecisionLogRow)
            .where(DecisionLogRow.incident_id == incident_id)
            .order_by(DecisionLogRow.created_at.asc())
        ).scalars()
    )
    return {
        "incident_id": str(incident_id),
        "decisions": [
            {
                "id": str(d.id),
                "run_id": str(d.run_id) if d.run_id else None,
                "proposal_id": str(d.proposal_id) if d.proposal_id else None,
                "stage": d.stage,
                "chosen_action": d.chosen_action,
                "rationale": d.rationale,
                "rejected_options": d.rejected_options,
                "confidence": d.confidence,
                "policy_status": d.policy_status,
                "policy_reasons": d.policy_reasons,
                "langfuse_trace_id": d.langfuse_trace_id,
                "langfuse_url": d.langfuse_url,
                "grafana_trace_id": d.grafana_trace_id,
                "grafana_url": d.grafana_url,
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in rows
        ],
    }


@router.get("/{incident_id}")
async def get_incident(incident_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    inc = db.get(Incident, incident_id)
    if inc is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    runs = list(
        db.execute(
            select(AgentRun)
            .where(AgentRun.incident_id == incident_id)
            .order_by(AgentRun.started_at.desc())
        ).scalars()
    )
    alerts = list(
        db.execute(
            select(Alert).where(Alert.incident_id == incident_id).order_by(Alert.fired_at.desc())
        ).scalars()
    )
    return {
        **_serialize_incident(inc, runs[0] if runs else None),
        "alerts": [
            {
                "id": str(a.id),
                "alert_name": a.alert_name,
                "status": a.status,
                "labels": a.labels,
                "fired_at": a.fired_at.isoformat() if a.fired_at else None,
            }
            for a in alerts
        ],
        "runs": [
            {
                "id": str(r.id),
                "status": r.status,
                "model": r.model,
                "error_message": r.error_message,
                "started_at": r.started_at.isoformat() if r.started_at else None,
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in runs
        ],
    }


@router.post("/{incident_id}/investigate", status_code=202)
async def start_investigation(
    incident_id: uuid.UUID,
    request: Request,
    background_tasks: BackgroundTasks,
    sync: bool = Query(default=False, description="Await completion synchronously (tests/CLI)"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    inc = db.get(Incident, incident_id)
    if inc is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)

    run = AgentRun(incident_id=incident_id, status="queued")
    db.add(run)
    db.commit()
    db.refresh(run)

    svc = _get_workflow_service(request)
    if sync:
        await svc.start_run(incident_id, run.id)
        db.refresh(run)
        return {"run_id": str(run.id), "incident_id": str(incident_id), "status": run.status}

    async def _run_bg(inc_id: uuid.UUID, r_id: uuid.UUID) -> None:
        try:
            await svc.start_run(inc_id, r_id)
        except Exception as exc:
            from datetime import UTC, datetime

            with get_session_factory()() as err_db:
                r_row = err_db.get(AgentRun, r_id)
                if r_row is not None:
                    r_row.status = "failed"
                    r_row.error_message = str(exc)
                    r_row.finished_at = datetime.now(UTC)
                err_db.commit()

    asyncio.create_task(_run_bg(incident_id, run.id))
    return {"run_id": str(run.id), "incident_id": str(incident_id), "status": run.status}


def _latest_run_id(db: Session, incident_id: uuid.UUID) -> uuid.UUID | None:
    run = (
        db.execute(
            select(AgentRun)
            .where(AgentRun.incident_id == incident_id)
            .order_by(AgentRun.started_at.desc())
        )
        .scalars()
        .first()
    )
    return run.id if run else None


@router.get("/{incident_id}/evidence")
async def get_incident_evidence(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    run_id = _latest_run_id(db, incident_id)
    if run_id is None:
        return {"incident_id": str(incident_id), "run_id": None, "evidence": []}
    rows = list(
        db.execute(
            select(EvidenceItemRow)
            .where(EvidenceItemRow.run_id == run_id)
            .order_by(EvidenceItemRow.evidence_code.asc())
        ).scalars()
    )
    return {
        "incident_id": str(incident_id),
        "run_id": str(run_id),
        "evidence": [
            {
                "id": r.evidence_code,
                "db_id": str(r.id),
                "source": r.source,
                "template_id": r.template_id,
                "params": r.params,
                "time_range": r.time_range,
                "query": r.query,
                "summary": r.summary,
                "data": r.data,
                "retrieved_at": r.retrieved_at.isoformat() if r.retrieved_at else None,
            }
            for r in rows
        ],
    }


@router.get("/{incident_id}/hypotheses")
async def get_incident_hypotheses(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    run_id = _latest_run_id(db, incident_id)
    if run_id is None:
        return {"incident_id": str(incident_id), "run_id": None, "hypotheses": []}
    rows = list(
        db.execute(
            select(HypothesisRow)
            .where(HypothesisRow.run_id == run_id)
            .order_by(HypothesisRow.rank.asc())
        ).scalars()
    )
    return {
        "incident_id": str(incident_id),
        "run_id": str(run_id),
        "hypotheses": [
            {
                "id": str(r.id),
                "rank": r.rank,
                "category": r.category,
                "culprit_service": r.culprit_service,
                "statement": r.statement,
                "confidence": r.confidence,
                "confidence_level": r.confidence_level,
                "supporting_evidence_ids": r.supporting_evidence_ids,
                "contradicting_evidence_ids": r.contradicting_evidence_ids,
                "historical_support_ids": r.historical_support_ids,
                "missing_evidence": r.missing_evidence,
                "validated": r.validated,
            }
            for r in rows
        ],
    }


@router.get("/{incident_id}/similar")
async def get_similar_incidents(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    run_id = _latest_run_id(db, incident_id)
    if run_id is None:
        return {"incident_id": str(incident_id), "matches": []}
    rows = list(
        db.execute(
            select(HistoricalMatchRow, HistoricalIncidentRow)
            .join(
                HistoricalIncidentRow,
                HistoricalMatchRow.historical_id == HistoricalIncidentRow.id,
            )
            .where(HistoricalMatchRow.run_id == run_id)
            .order_by(HistoricalMatchRow.score.desc())
        ).all()
    )
    return {
        "incident_id": str(incident_id),
        "run_id": str(run_id),
        "matches": [
            {
                "historical_incident_id": str(h.id),
                "slug": h.slug,
                "title": h.title,
                "root_cause_category": h.root_cause_category,
                "culprit_service": h.culprit_service,
                "resolution": h.resolution,
                "score": m.score,
                "mode": m.mode,
                "matched_fields": m.matched_fields,
                "source": h.source,
            }
            for m, h in rows
        ],
    }
