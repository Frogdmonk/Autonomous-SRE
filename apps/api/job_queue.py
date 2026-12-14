"""Database-backed durable job queue with worker leases, crash recovery, and dead-lettering."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from apps.api.audit import write_audit
from apps.api.config import Settings
from apps.api.models import AgentRun, DurableJobRow
from apps.api.workflow_runner import WorkflowService

logger = logging.getLogger(__name__)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def enqueue_job(
    db: Session,
    *,
    job_type: str,
    incident_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    proposal_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
    max_attempts: int = 3,
) -> DurableJobRow:
    job = DurableJobRow(
        job_type=job_type,
        incident_id=incident_id,
        run_id=run_id,
        proposal_id=proposal_id,
        payload=dict(payload or {}),
        status="queued",
        attempts=0,
        max_attempts=max_attempts,
    )
    db.add(job)
    db.flush()
    write_audit(
        db,
        event="job.enqueued",
        actor="durable-queue",
        actor_type="system",
        incident_id=incident_id,
        run_id=run_id,
        payload={"job_id": str(job.id), "job_type": job_type},
    )
    return job


def recover_stale_leases(session_factory: sessionmaker[Session]) -> int:
    """Re-queue any 'running' job whose lease expired (e.g. worker crash/restart)."""
    now = datetime.now(UTC)
    recovered = 0
    with session_factory() as db:
        running = list(
            db.execute(select(DurableJobRow).where(DurableJobRow.status == "running")).scalars()
        )
        for job in running:
            if job.lease_expires_at is None or _ensure_utc(job.lease_expires_at) <= now:
                job.status = "queued" if job.attempts < job.max_attempts else "dead_letter"
                job.worker_id = None
                job.lease_expires_at = None
                job.last_error = "Recovered after worker lease expiration"
                write_audit(
                    db,
                    event="job.lease_recovered",
                    actor="durable-queue",
                    actor_type="system",
                    incident_id=job.incident_id,
                    run_id=job.run_id,
                    payload={"job_id": str(job.id), "new_status": job.status},
                )
                recovered += 1
        db.commit()
    return recovered


def claim_next_job(
    db: Session,
    *,
    worker_id: str,
    lease_seconds: int = 120,
) -> DurableJobRow | None:
    job = (
        db.execute(
            select(DurableJobRow)
            .where(DurableJobRow.status == "queued")
            .order_by(DurableJobRow.created_at.asc())
            .limit(1)
        )
        .scalars()
        .first()
    )
    if job is None:
        return None
    now = datetime.now(UTC)
    job.status = "running"
    job.worker_id = worker_id
    job.attempts += 1
    job.started_at = now
    job.lease_expires_at = now + timedelta(seconds=lease_seconds)
    db.commit()
    db.refresh(job)
    return job


async def process_one_job(
    *,
    session_factory: sessionmaker[Session],
    workflow_service: WorkflowService,
    worker_id: str,
) -> bool:
    with session_factory() as db:
        job = claim_next_job(db, worker_id=worker_id)
        if job is None:
            return False
        job_id = job.id
        job_type = job.job_type
        incident_id = job.incident_id
        run_id = job.run_id
        proposal_id = job.proposal_id
        payload = dict(job.payload or {})
        attempts = job.attempts
        max_attempts = job.max_attempts

    try:
        if job_type == "investigate":
            if incident_id is None or run_id is None:
                raise ValueError("investigate job requires incident_id and run_id")
            await workflow_service.start_run(incident_id, run_id)
        elif job_type == "resume_remediation":
            if incident_id is None or run_id is None:
                raise ValueError("resume_remediation job requires incident_id and run_id")
            await workflow_service.resume_run(
                incident_id=incident_id,
                run_id=run_id,
                proposal_id=proposal_id,
                decision=str(payload.get("decision") or "approved"),
                operator=str(payload.get("operator") or "system"),
                reason=str(payload.get("reason") or ""),
            )
        else:
            raise ValueError(f"Unsupported job_type: {job_type!r}")

        with session_factory() as db:
            j = db.get(DurableJobRow, job_id)
            if j is not None:
                j.status = "completed"
                j.finished_at = datetime.now(UTC)
                j.lease_expires_at = None
            db.commit()
    except Exception as exc:
        logger.exception("Durable job %s (%s) attempt %d failed", job_id, job_type, attempts)
        with session_factory() as db:
            j = db.get(DurableJobRow, job_id)
            if j is not None:
                j.last_error = str(exc)
                j.lease_expires_at = None
                if attempts >= max_attempts:
                    j.status = "dead_letter"
                    j.finished_at = datetime.now(UTC)
                    if run_id is not None:
                        r_row = db.get(AgentRun, run_id)
                        if r_row is not None and r_row.status in ("queued", "running"):
                            r_row.status = "failed"
                            r_row.error_message = str(exc)
                            r_row.finished_at = datetime.now(UTC)
                else:
                    j.status = "queued"
            db.commit()
    return True


async def check_overdue_approvals(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> int:
    """Place a Twilio alert call for proposals waiting too long for human approval."""
    from apps.api.models import Incident, RemediationProposalRow
    from integrations.twilio_voice import place_oncall_alert_call

    cutoff = datetime.now(UTC) - timedelta(seconds=settings.approval_alert_wait_seconds)
    now_utc = datetime.now(UTC)
    triggered = 0
    with session_factory() as db:
        # Expire any proposals past their approval TTL so runs never stay stuck in awaiting_approval
        expired_props = list(
            db.execute(
                select(RemediationProposalRow).where(
                    RemediationProposalRow.status == "awaiting_approval",
                    RemediationProposalRow.expires_at.is_not(None),
                    RemediationProposalRow.expires_at <= now_utc,
                )
            ).scalars()
        )
        for ep in expired_props:
            ep.status = "expired"
            r_row = db.get(AgentRun, ep.run_id)
            if r_row is not None and r_row.status == "awaiting_approval":
                r_row.status = "escalated"
                r_row.finished_at = now_utc
            i_row = db.get(Incident, ep.incident_id)
            if i_row is not None and i_row.status == "awaiting_approval":
                i_row.status = "escalated"
        if expired_props:
            db.commit()

        waiting = list(
            db.execute(
                select(RemediationProposalRow).where(
                    RemediationProposalRow.status == "awaiting_approval",
                    RemediationProposalRow.created_at <= cutoff,
                )
            ).scalars()
        )
        for prop in waiting:
            inc = db.get(Incident, prop.incident_id)
            row = await place_oncall_alert_call(
                db,
                settings,
                incident_id=prop.incident_id,
                proposal_id=prop.id,
                trigger_reason="approval_timeout",
                incident_title=inc.title if inc else f"Approval pending on {prop.target_service}",
                service=prop.target_service,
                message=(
                    f"Remediation {prop.action_type} on {prop.target_service} "
                    f"has been waiting for approval."
                ),
            )
            if row.status == "initiated":
                triggered += 1
    return triggered


async def run_job_worker_loop(
    settings: Settings,
    session_factory: sessionmaker[Session],
    workflow_service: WorkflowService,
) -> None:
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    try:
        recovered = recover_stale_leases(session_factory)
        if recovered:
            logger.warning("Recovered %d stale durable jobs from previous worker", recovered)
    except Exception:
        logger.exception("Failed recovering stale durable job leases on startup")

    last_approval_check = 0.0
    while True:
        try:
            did_work = await process_one_job(
                session_factory=session_factory,
                workflow_service=workflow_service,
                worker_id=worker_id,
            )
            now_mono = asyncio.get_running_loop().time()
            if now_mono - last_approval_check >= 15.0:
                last_approval_check = now_mono
                await check_overdue_approvals(settings, session_factory)
            await asyncio.sleep(0.2 if did_work else 1.0)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Durable job worker loop iteration error")
            await asyncio.sleep(1.5)
