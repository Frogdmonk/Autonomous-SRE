"""Append-only audit trail writer."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from sqlalchemy.orm import Session

from apps.api.models import AuditLogRow

ActorType = Literal["agent", "human", "system"]

AUDIT_EVENTS = frozenset(
    {
        "incident.opened",
        "incident.resolved",
        "run.started",
        "evidence.collected",
        "history.retrieved",
        "hypotheses.validated",
        "proposal.created",
        "policy.rejected",
        "approval.requested",
        "approval.approved",
        "approval.rejected",
        "approval.expired",
        "execution.started",
        "execution.succeeded",
        "execution.failed",
        "execution.refused",
        "verification.passed",
        "verification.failed",
        "postmortem.generated",
        "run.completed",
        "run.escalated",
        "run.failed",
    }
)


def write_audit(
    db: Session,
    *,
    event: str,
    actor: str,
    actor_type: ActorType,
    incident_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> AuditLogRow:
    row = AuditLogRow(
        incident_id=incident_id,
        run_id=run_id,
        actor=actor,
        actor_type=actor_type,
        event=event,
        payload=payload or {},
    )
    db.add(row)
    db.flush()
    return row
