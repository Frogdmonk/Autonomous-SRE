"""Twilio Voice Alerting with PostgreSQL/SQLite cooldown anti-spam and keypad gather."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from twilio.rest import Client as TwilioRestClient
from twilio.twiml.voice_response import Gather, VoiceResponse

from apps.api.audit import write_audit
from apps.api.config import Settings
from apps.api.models import PhoneCallLogRow

logger = logging.getLogger(__name__)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def build_voice_prompt_twiml(
    *,
    incident_title: str,
    service: str,
    gather_action_url: str,
) -> str:
    """Build TwiML asking the on-call engineer to press 1 (approve) or 2 (acknowledge)."""
    resp = VoiceResponse()
    gather = Gather(num_digits=1, action=gather_action_url, method="POST", timeout=10)
    gather.say(
        f"Autonomous S R E alert for {service}. {incident_title}. "
        "Press 1 to approve the proposed remediation, or press 2 to acknowledge this alert.",
        voice="Polly.Matthew",
    )
    resp.append(gather)
    resp.say("No input received. Please check the Autonomous S R E dashboard. Goodbye.")
    return str(resp)


def build_gather_response_twiml(message: str) -> str:
    resp = VoiceResponse()
    resp.say(message, voice="Polly.Matthew")
    resp.hangup()
    return str(resp)


def has_recent_call(
    db: Session,
    *,
    incident_id: uuid.UUID,
    trigger_reason: str,
    cooldown_seconds: int,
) -> PhoneCallLogRow | None:
    if cooldown_seconds <= 0:
        return None
    cutoff = datetime.now(UTC) - timedelta(seconds=cooldown_seconds)
    recent = (
        db.execute(
            select(PhoneCallLogRow)
            .where(
                PhoneCallLogRow.incident_id == incident_id,
                PhoneCallLogRow.trigger_reason == trigger_reason,
                PhoneCallLogRow.status.notin_(("skipped_cooldown", "skipped_unconfigured", "failed")),
            )
            .order_by(PhoneCallLogRow.created_at.desc())
        )
        .scalars()
        .first()
    )
    if recent is not None and _ensure_utc(recent.created_at) >= cutoff:
        return recent
    return None


async def place_oncall_alert_call(
    db: Session,
    settings: Settings,
    *,
    incident_id: uuid.UUID,
    trigger_reason: str,
    incident_title: str,
    service: str,
    message: str,
    proposal_id: uuid.UUID | None = None,
    force: bool = False,
    twilio_client: Any | None = None,
) -> PhoneCallLogRow:
    """Place an outbound Twilio voice call with DB cooldown deduplication."""
    to_number = settings.twilio_oncall_number or "unconfigured"

    if not force:
        recent = has_recent_call(
            db,
            incident_id=incident_id,
            trigger_reason=trigger_reason,
            cooldown_seconds=settings.twilio_call_cooldown_seconds,
        )
        if recent is not None:
            skipped = PhoneCallLogRow(
                incident_id=incident_id,
                proposal_id=proposal_id,
                trigger_reason=trigger_reason,
                to_number=to_number,
                status="skipped_cooldown",
                message=f"Suppressed by {settings.twilio_call_cooldown_seconds}s cooldown",
            )
            db.add(skipped)
            db.commit()
            db.refresh(skipped)
            return skipped

    if not settings.twilio_enabled and twilio_client is None:
        unconfigured = PhoneCallLogRow(
            incident_id=incident_id,
            proposal_id=proposal_id,
            trigger_reason=trigger_reason,
            to_number=to_number,
            status="skipped_unconfigured",
            message=message,
        )
        db.add(unconfigured)
        db.commit()
        db.refresh(unconfigured)
        return unconfigured

    client = twilio_client or TwilioRestClient(
        settings.twilio_account_sid,
        settings.twilio_auth_token,
    )
    from_number = settings.twilio_from_number or "+15005550006"

    base_url = (settings.twilio_webhook_base_url or "").rstrip("/")
    gather_url = (
        f"{base_url}/twilio/voice/gather?incident_id={incident_id}&proposal_id={proposal_id or ''}"
        if base_url
        else f"/twilio/voice/gather?incident_id={incident_id}&proposal_id={proposal_id or ''}"
    )

    row = PhoneCallLogRow(
        incident_id=incident_id,
        proposal_id=proposal_id,
        trigger_reason=trigger_reason,
        to_number=to_number,
        status="queued",
        message=message,
    )
    db.add(row)
    db.flush()

    try:
        if base_url:
            prompt_url = (
                f"{base_url}/twilio/voice/prompt"
                f"?incident_id={incident_id}&proposal_id={proposal_id or ''}"
            )
            call = await asyncio.to_thread(
                client.calls.create,
                to=to_number,
                from_=from_number,
                url=prompt_url,
            )
        else:
            twiml = build_voice_prompt_twiml(
                incident_title=incident_title,
                service=service,
                gather_action_url=gather_url,
            )
            call = await asyncio.to_thread(
                client.calls.create,
                to=to_number,
                from_=from_number,
                twiml=twiml,
            )

        row.call_sid = getattr(call, "sid", None)
        row.status = "initiated"
        row.updated_at = datetime.now(UTC)
        write_audit(
            db,
            event="phone_call.initiated",
            actor="twilio-alerter",
            actor_type="system",
            incident_id=incident_id,
            payload={
                "call_log_id": str(row.id),
                "call_sid": row.call_sid,
                "trigger_reason": trigger_reason,
                "to_number": to_number,
            },
        )
    except Exception as exc:
        logger.warning("Twilio call failed for incident=%s: %s", incident_id, exc)
        row.status = "failed"
        row.message = f"{message} | error={exc}"
        row.updated_at = datetime.now(UTC)
        write_audit(
            db,
            event="phone_call.failed",
            actor="twilio-alerter",
            actor_type="system",
            incident_id=incident_id,
            payload={"trigger_reason": trigger_reason, "error": str(exc)},
        )

    db.commit()
    db.refresh(row)
    return row
