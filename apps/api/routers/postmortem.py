"""Incident postmortem retrieval and regeneration endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.db import get_db
from apps.api.errors import ApiError
from apps.api.models import Incident, PostmortemRow
from apps.api.postmortem import generate_postmortem_for_incident

router = APIRouter(prefix="/incidents", tags=["postmortem"])


@router.get("/{incident_id}/postmortem")
async def get_postmortem(incident_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    pm = (
        db.execute(
            select(PostmortemRow)
            .where(PostmortemRow.incident_id == incident_id)
            .order_by(PostmortemRow.version.desc())
        )
        .scalars()
        .first()
    )
    if pm is None:
        raise ApiError(
            "POSTMORTEM_NOT_FOUND",
            f"No postmortem generated yet for incident {incident_id}",
            status_code=404,
        )
    return {
        "id": str(pm.id),
        "incident_id": str(pm.incident_id),
        "run_id": str(pm.run_id) if pm.run_id else None,
        "version": pm.version,
        "summary": pm.summary,
        "markdown": pm.markdown,
        "generated_at": pm.generated_at.isoformat() if pm.generated_at else None,
    }


@router.post("/{incident_id}/postmortem/regenerate")
async def regenerate_postmortem(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    pm = await generate_postmortem_for_incident(db, incident_id=incident_id)
    return {
        "id": str(pm.id),
        "incident_id": str(pm.incident_id),
        "run_id": str(pm.run_id) if pm.run_id else None,
        "version": pm.version,
        "summary": pm.summary,
        "markdown": pm.markdown,
        "generated_at": pm.generated_at.isoformat() if pm.generated_at else None,
    }
