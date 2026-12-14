"""Plug-and-play endpoints for connecting any live website, API, or webapp."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.investigator.prompts import sanitize_untrusted_text
from apps.api.audit import write_audit
from apps.api.db import get_db
from apps.api.errors import ApiError
from apps.api.models import MonitoredTargetRow, TargetEventRow, TargetProbeRow
from apps.api.monitor import (
    build_browser_sdk_js,
    diagnose_live_target,
    generate_ingest_key,
    probe_target_once,
    validate_target_url,
)

router = APIRouter(prefix="/connect", tags=["connect"])

_CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
}


class ConnectTargetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(default="", max_length=80)
    url: str = Field(..., min_length=3, max_length=500)
    kind: Literal["website", "api", "webapp"] = "website"
    interval_seconds: int = Field(default=15, ge=5, le=300)
    latency_threshold_ms: int = Field(default=1500, ge=100, le=30000)
    expected_status: int = Field(default=200, ge=100, le=599)
    webhook_url: str | None = Field(default=None, max_length=500)


class IngestEventBody(BaseModel):
    model_config = ConfigDict(extra="allow")

    source: Literal["browser_sdk", "webhook", "probe"] = "browser_sdk"
    level: Literal["error", "warning", "info", "critical"] = "error"
    event_type: str = Field(default="app_error", max_length=64)
    message: str = Field(..., min_length=1, max_length=1000)
    url: str | None = Field(default=None, max_length=500)
    stack: str | None = Field(default=None, max_length=1500)
    meta: dict[str, Any] = Field(default_factory=dict)


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).isoformat()
    return dt.astimezone(UTC).isoformat()


def _serialize_target(
    db: Session, row: MonitoredTargetRow, *, base_url: str
) -> dict[str, Any]:
    probes = list(
        db.execute(
            select(TargetProbeRow)
            .where(TargetProbeRow.target_id == row.id)
            .order_by(TargetProbeRow.id.desc())
            .limit(24)
        ).scalars()
    )
    events = list(
        db.execute(
            select(TargetEventRow)
            .where(TargetEventRow.target_id == row.id)
            .order_by(TargetEventRow.id.desc())
            .limit(10)
        ).scalars()
    )
    total_p = len(probes)
    ok_p = sum(1 for p in probes if p.ok)
    uptime_pct = round(ok_p * 100.0 / total_p, 1) if total_p > 0 else None
    spark = [
        {
            "ok": p.ok,
            "http_status": p.http_status,
            "latency_ms": p.latency_ms,
            "checked_at": _iso_utc(p.checked_at),
        }
        for p in reversed(probes)
    ]
    sdk_src = f"{base_url.rstrip('/')}/connect/sdk.js?key={row.ingest_key}"
    ingest_url = f"{base_url.rstrip('/')}/connect/ingest/{row.ingest_key}"
    return {
        "id": str(row.id),
        "name": row.name,
        "url": row.url,
        "kind": row.kind,
        "ingest_key": row.ingest_key,
        "interval_seconds": row.interval_seconds,
        "latency_threshold_ms": row.latency_threshold_ms,
        "expected_status": row.expected_status,
        "has_webhook": bool(row.webhook_url),
        "enabled": row.enabled,
        "last_status": row.last_status,
        "last_http_status": row.last_http_status,
        "last_latency_ms": row.last_latency_ms,
        "last_error": row.last_error,
        "consecutive_failures": row.consecutive_failures,
        "last_checked_at": _iso_utc(row.last_checked_at),
        "uptime_pct": uptime_pct,
        "probe_count": total_p,
        "event_count": len(events),
        "sparkline": spark,
        "script_snippet": f'<script src="{sdk_src}" defer></script>',
        "ingest_url": ingest_url,
    }


def _public_api_origin(request: Request) -> str:
    host = request.headers.get("host", "127.0.0.1:8000")
    if host.startswith("127.0.0.1:3000") or host.startswith("localhost:3000"):
        return "http://127.0.0.1:8000"
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme or "http")
    return f"{scheme}://{host}"


@router.get("/targets")
async def list_targets(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = list(
        db.execute(
            select(MonitoredTargetRow).order_by(MonitoredTargetRow.created_at.desc())
        ).scalars()
    )
    origin = _public_api_origin(request)
    return {"targets": [_serialize_target(db, r, base_url=origin) for r in rows]}


@router.post("/targets", status_code=201)
async def create_target(
    body: ConnectTargetBody, request: Request, db: Session = Depends(get_db)
) -> dict[str, Any]:
    try:
        normalized_url = validate_target_url(body.url)
        webhook = validate_target_url(body.webhook_url) if body.webhook_url else None
    except ValueError as exc:
        raise ApiError("INVALID_TARGET_URL", str(exc), status_code=400) from exc

    parsed = urlparse(normalized_url)
    derived_name = body.name.strip() or (parsed.netloc or normalized_url)

    row = MonitoredTargetRow(
        name=derived_name,
        url=normalized_url,
        kind=body.kind,
        ingest_key=generate_ingest_key(),
        interval_seconds=body.interval_seconds,
        latency_threshold_ms=body.latency_threshold_ms,
        expected_status=body.expected_status,
        webhook_url=webhook,
        enabled=True,
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    # Immediately run first live HTTP probe so the user gets instant feedback
    await probe_target_once(db, row)

    write_audit(
        db,
        event="target.connected",
        actor="operator",
        actor_type="human",
        payload={"target_id": str(row.id), "name": row.name, "url": row.url, "kind": row.kind},
    )
    db.commit()

    origin = _public_api_origin(request)
    return {"target": _serialize_target(db, row, base_url=origin)}


@router.delete("/targets/{target_id}")
async def delete_target(target_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, str]:
    row = db.get(MonitoredTargetRow, target_id)
    if row is None:
        raise ApiError("TARGET_NOT_FOUND", f"Target {target_id} not found", status_code=404)
    db.delete(row)
    db.commit()
    return {"status": "deleted"}


@router.post("/targets/{target_id}/probe")
async def probe_target_now(
    target_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
) -> dict[str, Any]:
    row = db.get(MonitoredTargetRow, target_id)
    if row is None:
        raise ApiError("TARGET_NOT_FOUND", f"Target {target_id} not found", status_code=404)
    probe = await probe_target_once(db, row)
    origin = _public_api_origin(request)
    return {
        "target": _serialize_target(db, row, base_url=origin),
        "probe": {
            "ok": probe.ok,
            "http_status": probe.http_status,
            "latency_ms": probe.latency_ms,
            "error_message": probe.error_message,
            "response_headers": probe.response_headers,
            "checked_at": _iso_utc(probe.checked_at),
        },
    }


@router.post("/targets/{target_id}/diagnose")
async def diagnose_target_now(
    target_id: uuid.UUID, request: Request, db: Session = Depends(get_db)
) -> dict[str, Any]:
    row = db.get(MonitoredTargetRow, target_id)
    if row is None:
        raise ApiError("TARGET_NOT_FOUND", f"Target {target_id} not found", status_code=404)
    if row.last_checked_at is None:
        await probe_target_once(db, row)
    result = await diagnose_live_target(
        cfg=request.app.state.settings,
        target_id=target_id,
        trigger="manual",
    )
    return result


@router.get("/targets/{target_id}/events")
async def list_target_events(
    target_id: uuid.UUID, db: Session = Depends(get_db)
) -> dict[str, Any]:
    row = db.get(MonitoredTargetRow, target_id)
    if row is None:
        raise ApiError("TARGET_NOT_FOUND", f"Target {target_id} not found", status_code=404)
    events = list(
        db.execute(
            select(TargetEventRow)
            .where(TargetEventRow.target_id == target_id)
            .order_by(TargetEventRow.id.desc())
            .limit(40)
        ).scalars()
    )
    probes = list(
        db.execute(
            select(TargetProbeRow)
            .where(TargetProbeRow.target_id == target_id)
            .order_by(TargetProbeRow.id.desc())
            .limit(20)
        ).scalars()
    )
    return {
        "events": [
            {
                "id": e.id,
                "source": e.source,
                "level": e.level,
                "event_type": e.event_type,
                "message": e.message,
                "url": e.url,
                "stack": e.stack,
                "meta": e.meta,
                "created_at": _iso_utc(e.created_at),
            }
            for e in events
        ],
        "probes": [
            {
                "id": p.id,
                "ok": p.ok,
                "http_status": p.http_status,
                "latency_ms": p.latency_ms,
                "error_message": p.error_message,
                "response_headers": p.response_headers,
                "checked_at": _iso_utc(p.checked_at),
            }
            for p in probes
        ],
    }


@router.post("/targets/{target_id}/execute-webhook")
async def execute_target_webhook(
    target_id: uuid.UUID,
    x_operator: str | None = Header(default=None, alias="X-Operator"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not x_operator or not x_operator.strip():
        raise ApiError("OPERATOR_HEADER_REQUIRED", "X-Operator header is required", status_code=400)
    row = db.get(MonitoredTargetRow, target_id)
    if row is None:
        raise ApiError("TARGET_NOT_FOUND", f"Target {target_id} not found", status_code=404)
    if not row.webhook_url:
        raise ApiError(
            "NO_WEBHOOK_CONFIGURED",
            "No webhook URL configured for target",
            status_code=400,
        )

    payload = {
        "source": "autonomous-sre",
        "approved_by": x_operator.strip(),
        "target": {"id": str(row.id), "name": row.name, "url": row.url},
        "ts": datetime.now(UTC).isoformat(),
    }
    async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
        resp = await client.post(row.webhook_url, json=payload)

    write_audit(
        db,
        event="target.webhook_executed",
        actor=x_operator.strip(),
        actor_type="human",
        payload={"target_id": str(row.id), "status_code": resp.status_code},
    )
    db.commit()
    return {"status_code": resp.status_code, "ok": 200 <= resp.status_code < 400}


@router.get("/sdk.js")
async def serve_browser_sdk(
    request: Request,
    key: str = Query(..., min_length=8),
) -> Response:
    origin = _public_api_origin(request)
    ingest_url = f"{origin}/connect/ingest/{key}"
    js = build_browser_sdk_js(ingest_url)
    return Response(
        content=js,
        media_type="application/javascript",
        headers={**_CORS_HEADERS, "Cache-Control": "no-store"},
    )


@router.options("/ingest/{ingest_key}")
async def ingest_preflight(ingest_key: str) -> Response:  # noqa: ARG001
    return Response(status_code=204, headers=_CORS_HEADERS)


@router.post("/ingest/{ingest_key}")
async def ingest_target_event(
    ingest_key: str,
    body: IngestEventBody,
    db: Session = Depends(get_db),
) -> Response:
    target = db.execute(
        select(MonitoredTargetRow).where(MonitoredTargetRow.ingest_key == ingest_key)
    ).scalar_one_or_none()
    if target is None:
        return PlainTextResponse(
            '{"error":"invalid ingest key"}',
            status_code=404,
            media_type="application/json",
            headers=_CORS_HEADERS,
        )

    ev = TargetEventRow(
        target_id=target.id,
        source=body.source,
        level=body.level,
        event_type=sanitize_untrusted_text(body.event_type, 64),
        message=sanitize_untrusted_text(body.message, 600),
        url=sanitize_untrusted_text(body.url, 300) if body.url else None,
        stack=sanitize_untrusted_text(body.stack, 1200) if body.stack else None,
        meta=dict(body.meta or {}),
    )
    db.add(ev)
    db.flush()
    stale_ids = list(
        db.execute(
            select(TargetEventRow.id)
            .where(TargetEventRow.target_id == target.id)
            .order_by(TargetEventRow.id.desc())
            .offset(200)
        ).scalars()
    )
    if stale_ids:
        db.query(TargetEventRow).filter(TargetEventRow.id.in_(stale_ids)).delete(
            synchronize_session=False
        )
    db.commit()

    return PlainTextResponse(
        '{"status":"ingested"}',
        status_code=202,
        media_type="application/json",
        headers=_CORS_HEADERS,
    )
