"""Twilio Voice webhook routes, DTMF keypad approval/acknowledgment, and call logs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.audit import write_audit
from apps.api.db import get_db, get_session_factory
from apps.api.decision_logger import record_decision_log
from apps.api.errors import ApiError
from apps.api.job_queue import enqueue_job
from apps.api.models import (
    AgentRun,
    ApprovalRow,
    Incident,
    PhoneCallLogRow,
    RemediationProposalRow,
)
from integrations.twilio_voice import (
    build_gather_response_twiml,
    build_voice_prompt_twiml,
    place_oncall_alert_call,
)

router = APIRouter(tags=["twilio"])


class TestCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: uuid.UUID
    proposal_id: uuid.UUID | None = None
    trigger_reason: str = Field(default="manual_test", max_length=64)
    force: bool = True


@router.post("/twilio/voice/prompt")
async def twilio_voice_prompt(
    request: Request,
    incident_id: uuid.UUID | None = Query(default=None),
    proposal_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> Response:
    inc = db.get(Incident, incident_id) if incident_id else None
    title = inc.title if inc else "Active infrastructure incident"
    service = inc.primary_service if inc else "production-service"
    base_url = (request.app.state.settings.twilio_webhook_base_url or "").rstrip("/")
    gather_url = (
        f"{base_url}/twilio/voice/gather?incident_id={incident_id or ''}&proposal_id={proposal_id or ''}"
        if base_url
        else f"/twilio/voice/gather?incident_id={incident_id or ''}&proposal_id={proposal_id or ''}"
    )
    twiml = build_voice_prompt_twiml(
        incident_title=title,
        service=service,
        gather_action_url=gather_url,
    )
    return Response(content=twiml, media_type="application/xml")


@router.post("/twilio/voice/gather")
async def twilio_voice_gather(
    request: Request,
    incident_id: str = Query(default=""),
    proposal_id: str = Query(default=""),
    db: Session = Depends(get_db),
) -> Response:
    raw_body = (await request.body()).decode("utf-8", errors="ignore")
    form_data = parse_qs(raw_body)
    Digits = (form_data.get("Digits") or [""])[0]
    CallSid = (form_data.get("CallSid") or [""])[0]
    digit = Digits.strip()
    inc_uuid: uuid.UUID | None = None
    prop_uuid: uuid.UUID | None = None
    try:
        if incident_id:
            inc_uuid = uuid.UUID(incident_id)
    except ValueError:
        inc_uuid = None
    try:
        if proposal_id:
            prop_uuid = uuid.UUID(proposal_id)
    except ValueError:
        prop_uuid = None

    call_row: PhoneCallLogRow | None = None
    if CallSid:
        call_row = db.execute(
            select(PhoneCallLogRow).where(PhoneCallLogRow.call_sid == CallSid)
        ).scalar_one_or_none()
    if call_row is None and inc_uuid is not None:
        call_row = (
            db.execute(
                select(PhoneCallLogRow)
                .where(PhoneCallLogRow.incident_id == inc_uuid)
                .order_by(PhoneCallLogRow.created_at.desc())
            )
            .scalars()
            .first()
        )

    if digit == "1":
        if prop_uuid is None and inc_uuid is not None:
            pending_prop = (
                db.execute(
                    select(RemediationProposalRow)
                    .where(
                        RemediationProposalRow.incident_id == inc_uuid,
                        RemediationProposalRow.status == "awaiting_approval",
                        RemediationProposalRow.policy_status == "accepted",
                    )
                    .order_by(RemediationProposalRow.created_at.desc())
                )
                .scalars()
                .first()
            )
            if pending_prop is not None:
                prop_uuid = pending_prop.id

        if prop_uuid is not None:
            proposal = db.get(RemediationProposalRow, prop_uuid)
            if proposal is not None and proposal.status == "awaiting_approval":
                existing_app = db.execute(
                    select(ApprovalRow).where(ApprovalRow.proposal_id == proposal.id)
                ).scalar_one_or_none()
                if existing_app is None:
                    db.add(
                        ApprovalRow(
                            proposal_id=proposal.id,
                            decision="approved",
                            operator="oncall-phone",
                            reason="Approved via Twilio voice keypad (1)",
                            params_hash=proposal.params_hash,
                        )
                    )
                proposal.status = "approved"
                inc = db.get(Incident, proposal.incident_id)
                if inc is not None:
                    inc.status = "remediating"
                run_row = db.get(AgentRun, proposal.run_id)
                if run_row is not None:
                    run_row.status = "running"

                write_audit(
                    db,
                    event="approval.approved",
                    actor="oncall-phone",
                    actor_type="human",
                    incident_id=proposal.incident_id,
                    run_id=proposal.run_id,
                    payload={"proposal_id": str(proposal.id), "via": "twilio_dtmf_1", "call_sid": CallSid},
                )
                record_decision_log(
                    db,
                    request.app.state.settings,
                    incident_id=proposal.incident_id,
                    run_id=proposal.run_id,
                    proposal_id=proposal.id,
                    stage="human_approval",
                    chosen_action=f"approved:{proposal.action_type} on {proposal.target_service}",
                    rationale="On-call engineer pressed 1 via Twilio voice prompt.",
                    confidence=1.0,
                    policy_status="accepted",
                    service=proposal.target_service,
                )
                if getattr(request.app.state, "job_worker_active", False):
                    enqueue_job(
                        db,
                        job_type="resume_remediation",
                        incident_id=proposal.incident_id,
                        run_id=proposal.run_id,
                        proposal_id=proposal.id,
                        payload={
                            "decision": "approved",
                            "operator": "oncall-phone",
                            "reason": "Approved via Twilio voice keypad (1)",
                        },
                    )
                if call_row is not None:
                    call_row.status = "approved"
                    call_row.dtmf_digit = "1"
                    call_row.updated_at = datetime.now(UTC)
                db.commit()
                return Response(
                    content=build_gather_response_twiml(
                        "Remediation approved. Autonomous S R E is executing the fix now. Goodbye."
                    ),
                    media_type="application/xml",
                )

        if call_row is not None:
            call_row.status = "acknowledged"
            call_row.dtmf_digit = "1"
            call_row.updated_at = datetime.now(UTC)
            db.commit()
        return Response(
            content=build_gather_response_twiml(
                "No pending remediation proposal was found to approve. Please check the dashboard."
            ),
            media_type="application/xml",
        )

    if digit == "2":
        if call_row is not None:
            call_row.status = "acknowledged"
            call_row.dtmf_digit = "2"
            call_row.updated_at = datetime.now(UTC)
        if inc_uuid is not None:
            write_audit(
                db,
                event="phone_call.acknowledged",
                actor="oncall-phone",
                actor_type="human",
                incident_id=inc_uuid,
                payload={"call_sid": CallSid, "dtmf_digit": "2"},
            )
        db.commit()
        return Response(
            content=build_gather_response_twiml("Alert acknowledged. Thank you. Goodbye."),
            media_type="application/xml",
        )

    return Response(
        content=build_gather_response_twiml(
            "Unrecognized keypad input. Please check the Autonomous S R E dashboard. Goodbye."
        ),
        media_type="application/xml",
    )


@router.get("/incidents/{incident_id}/calls")
async def list_incident_calls(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    if db.get(Incident, incident_id) is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {incident_id} not found", status_code=404)
    rows = list(
        db.execute(
            select(PhoneCallLogRow)
            .where(PhoneCallLogRow.incident_id == incident_id)
            .order_by(PhoneCallLogRow.created_at.desc())
        ).scalars()
    )
    return {
        "incident_id": str(incident_id),
        "calls": [
            {
                "id": str(c.id),
                "proposal_id": str(c.proposal_id) if c.proposal_id else None,
                "trigger_reason": c.trigger_reason,
                "to_number": c.to_number,
                "call_sid": c.call_sid,
                "status": c.status,
                "dtmf_digit": c.dtmf_digit,
                "message": c.message,
                "created_at": c.created_at.isoformat() if c.created_at else None,
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            }
            for c in rows
        ],
    }


@router.post("/integrations/twilio/test-call")
async def trigger_test_call(
    body: TestCallRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    inc = db.get(Incident, body.incident_id)
    if inc is None:
        raise ApiError("INCIDENT_NOT_FOUND", f"Incident {body.incident_id} not found", status_code=404)
    row = await place_oncall_alert_call(
        db,
        request.app.state.settings,
        incident_id=inc.id,
        proposal_id=body.proposal_id,
        trigger_reason=body.trigger_reason,
        incident_title=inc.title,
        service=inc.primary_service,
        message=f"On-call alert for {inc.primary_service}: {inc.title}",
        force=body.force,
    )
    return {
        "id": str(row.id),
        "status": row.status,
        "call_sid": row.call_sid,
        "trigger_reason": row.trigger_reason,
        "to_number": row.to_number,
    }
