"""Vobiz webhook endpoints (/vobiz/answer and /vobiz/hangup) returning VobizXML."""

from __future__ import annotations

import hmac
import json
import logging
import threading
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from alerting.vobizCaller import (
    build_vobiz_speak_xml,
    escalateNextOnCall,
    get_alert_summary,
    is_unanswered_hangup,
    record_hangup_outcome,
    sanitize_alert_summary,
)

logger = logging.getLogger("apps.api.routers.vobiz_webhooks")
router = APIRouter(prefix="/vobiz", tags=["vobiz"])


class TestCriticalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(
        default="Simulated critical database connection pool exhaustion",
        min_length=3,
        max_length=300,
    )


def _parse_webhook_payload(raw_body: str, content_type: str) -> dict[str, Any]:
    if not raw_body.strip():
        return {}
    if "application/json" in content_type.lower():
        try:
            parsed = json.loads(raw_body)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    parsed_qs = parse_qs(raw_body)
    return {k: v[0] if len(v) == 1 else v for k, v in parsed_qs.items()}


@router.api_route("/answer", methods=["GET", "POST"])
async def vobiz_answer(
    request: Request,
    alert_id: str = Query(default="", max_length=64),
    summary: str = Query(default="", max_length=200),
) -> Response:
    """Return VobizXML <Speak> instructions for an answered outbound alert call."""
    resolved_summary = get_alert_summary(alert_id) if alert_id else None
    if not resolved_summary:
        resolved_summary = summary or "Critical infrastructure alert detected"
    app_name = getattr(request.app.state.settings, "app_name", "Autonomous SRE")
    if app_name == "autonomous-sre-api":
        app_name = "Autonomous SRE"
    xml_body = build_vobiz_speak_xml(
        summary=sanitize_alert_summary(resolved_summary),
        app_name=app_name,
    )
    return Response(content=xml_body, media_type="application/xml")


@router.api_route("/hangup", methods=["GET", "POST"])
async def vobiz_hangup(
    request: Request,
    alert_id: str = Query(default="", max_length=64),
) -> dict[str, Any]:
    """Log Vobiz call completion status and hangup cause."""
    expected_auth_id = getattr(request.app.state.settings, "vobiz_auth_id", "")
    supplied_auth_id = request.headers.get("X-Auth-ID") or request.headers.get("X-Vobiz-Auth-ID")
    if expected_auth_id and supplied_auth_id:
        if not hmac.compare_digest(supplied_auth_id, expected_auth_id):
            logger.warning("Vobiz hangup webhook auth header mismatch for alert_id=%s", alert_id)
            return {"status": "ignored", "reason": "auth_mismatch"}

    raw_body = (await request.body()).decode("utf-8", errors="ignore")
    data = _parse_webhook_payload(raw_body, request.headers.get("content-type", ""))
    call_uuid = str(data.get("CallUUID") or data.get("call_uuid") or "")
    call_status = str(data.get("CallStatus") or data.get("Event") or "completed")
    hangup_cause = str(data.get("HangupCause") or data.get("hangup_cause") or "")
    duration = str(data.get("Duration") or data.get("BillDuration") or "")

    logger.info(
        "Vobiz call hangup: alert_id=%s call_uuid=%s status=%s cause=%s duration=%s",
        alert_id,
        call_uuid,
        call_status,
        hangup_cause,
        duration,
    )

    escalated = False
    if alert_id and is_unanswered_hangup(
        call_status=call_status,
        hangup_cause=hangup_cause,
        duration=duration,
    ):
        escalated = True
        threading.Thread(
            target=escalateNextOnCall,
            args=(alert_id,),
            daemon=True,
            name=f"vobiz-escalate-{alert_id}",
        ).start()

    record_hangup_outcome(
        alert_id,
        call_status=call_status,
        hangup_cause=hangup_cause,
        escalated=escalated,
    )

    return {
        "ok": True,
        "alert_id": alert_id,
        "call_uuid": call_uuid,
        "call_status": call_status,
        "hangup_cause": hangup_cause,
        "escalated_to_backup": escalated,
    }


@router.post("/test-critical")
async def trigger_test_critical_log(body: TestCriticalRequest) -> dict[str, Any]:
    """Emit a CRITICAL log entry to exercise the Vobiz alert logger hook."""
    test_logger = logging.getLogger("apps.api.test_critical")
    test_logger.critical(body.message)
    return {"logged": True, "level": "CRITICAL", "message": body.message}
