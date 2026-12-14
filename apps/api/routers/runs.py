"""Agent run status and step-trace endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.db import get_db
from apps.api.errors import ApiError
from apps.api.models import AgentRun, AgentStep

router = APIRouter(prefix="/runs", tags=["runs"])


@router.get("/{run_id}")
async def get_run(run_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise ApiError("RUN_NOT_FOUND", f"Run {run_id} not found", status_code=404)
    return {
        "id": str(run.id),
        "incident_id": str(run.incident_id),
        "status": run.status,
        "model": run.model,
        "error_message": run.error_message,
        "report": run.report,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


@router.get("/{run_id}/steps")
async def get_run_steps(run_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise ApiError("RUN_NOT_FOUND", f"Run {run_id} not found", status_code=404)
    steps = list(
        db.execute(
            select(AgentStep).where(AgentStep.run_id == run_id).order_by(AgentStep.created_at.asc())
        ).scalars()
    )
    return {
        "run_id": str(run_id),
        "status": run.status,
        "steps": [
            {
                "id": str(s.id),
                "node": s.node,
                "status": s.status,
                "latency_ms": s.latency_ms,
                "output_ref": s.output_ref,
                "error": s.error,
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in steps
        ],
    }
