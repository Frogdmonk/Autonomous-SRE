"""Dashboard overview summary endpoint."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.db import check_database_ready, get_db
from apps.api.models import AgentRun, Incident, RemediationProposalRow

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary")
async def dashboard_summary(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    all_incidents = list(db.execute(select(Incident).order_by(Incident.opened_at.desc())).scalars())
    today_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)

    active_count = sum(
        1
        for i in all_incidents
        if i.status in ("open", "investigating", "awaiting_approval", "remediating", "escalated")
    )
    awaiting_count = len(
        list(
            db.execute(
                select(RemediationProposalRow.id).where(
                    RemediationProposalRow.status == "awaiting_approval"
                )
            ).scalars()
        )
    )
    resolved_today = sum(
        1
        for i in all_incidents
        if i.resolved_at is not None
        and (
            i.resolved_at.replace(tzinfo=UTC)
            if i.resolved_at.tzinfo is None
            else i.resolved_at.astimezone(UTC)
        )
        >= today_start
    )

    recent: list[dict[str, Any]] = []
    for inc in all_incidents[:8]:
        latest = (
            db.execute(
                select(AgentRun)
                .where(AgentRun.incident_id == inc.id)
                .order_by(AgentRun.started_at.desc())
            )
            .scalars()
            .first()
        )
        recent.append(
            {
                "id": str(inc.id),
                "title": inc.title,
                "status": inc.status,
                "severity": inc.severity,
                "primary_service": inc.primary_service,
                "opened_at": inc.opened_at.isoformat() if inc.opened_at else None,
                "latest_run_id": str(latest.id) if latest else None,
                "latest_run_status": latest.status if latest else None,
            }
        )

    db_ok = check_database_ready(getattr(request.app.state, "engine", None))
    return {
        "counts": {
            "active": active_count,
            "awaiting_approval": awaiting_count,
            "resolved_today": resolved_today,
            "total": len(all_incidents),
        },
        "health": {
            "api": "ok",
            "database": "ok" if db_ok else "unavailable",
        },
        "recent_incidents": recent,
    }
