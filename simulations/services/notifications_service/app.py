"""Simulated notifications-service (order emails, SMS alerts, webhook dispatches)."""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from opentelemetry import trace
from prometheus_client import Counter
from pydantic import BaseModel

from simulations.services.common.ecom_data import CUSTOMER_BY_ID, generate_seed_orders
from simulations.services.common.fault_state import FaultState, create_internal_router
from simulations.services.common.telemetry import (
    ServiceMetrics,
    attach_telemetry,
    configure_service_logging,
    configure_tracing,
)

SERVICE_NAME = "notifications-service"
tracer = trace.get_tracer(__name__)


class SendNotificationRequest(BaseModel):
    channel: Literal["email", "sms", "webhook"] = "email"
    template: str = "order_confirmation"
    recipient: str
    order_id: str | None = None
    subject: str = "Order update"
    preview: str = ""
    metadata: dict[str, Any] = {}


async def _apply_faults(
    fault_state: FaultState,
    metrics: ServiceMetrics,
    logger: Any,
    *,
    route: str,
    start: float,
) -> None:
    hang_fault = fault_state.get_fault("hang")
    if hang_fault:
        delay = float(hang_fault.params.get("delay_seconds", 8.0))
        logger.warning(
            "notifications-service stalled on SMTP/SMS relay",
            extra={
                "telemetry": {
                    "event": "handler_hang",
                    "route": route,
                    "status": 504,
                    "duration_ms": round(delay * 1000.0, 2),
                    "error_type": "ServiceHang",
                }
            },
        )
        await asyncio.sleep(delay)

    err_fault = fault_state.get_fault("error_rate")
    if err_fault and random.random() < float(err_fault.params.get("rate", 0.5)):
        logger.error(
            "Notification delivery failed in notifications-service version=%s",
            fault_state.version,
            extra={
                "telemetry": {
                    "event": "notification_exception",
                    "route": route,
                    "status": 500,
                    "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                    "error_type": "RuntimeError",
                }
            },
        )
        raise HTTPException(
            status_code=500,
            detail=f"Notification dispatch error in {fault_state.version}",
        )

    db_fault = fault_state.get_fault("db_down")
    if db_fault:
        metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(10)
        metrics.db_errors_total.labels(service=SERVICE_NAME, type="connection").inc()
        with tracer.start_as_current_span("db.insert_notification") as span:
            span.set_attribute("db.system", "postgresql")
            span.set_attribute("error", True)
            span.record_exception(ConnectionRefusedError("sim-db connection refused"))
        logger.error(
            "Connection refused connecting to sim-db:5432",
            extra={
                "telemetry": {
                    "event": "db_connection_error",
                    "route": route,
                    "status": 503,
                    "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                    "error_type": "ConnectionRefusedError",
                }
            },
        )
        raise HTTPException(status_code=503, detail="Database connection refused")

    latency_fault = fault_state.get_fault("latency")
    if latency_fault:
        delay = float(latency_fault.params.get("delay_seconds", 1.6))
        with tracer.start_as_current_span("relay.smtp_dispatch") as span:
            span.set_attribute("smtp.slow_relay", True)
            await asyncio.sleep(delay)


def create_notifications_app() -> FastAPI:
    fault_state = FaultState(service_name=SERVICE_NAME)
    metrics = ServiceMetrics(service_name=SERVICE_NAME)
    sent_counter = Counter(
        "notifications_dispatched_total",
        "Total transactional notifications dispatched",
        labelnames=["service", "channel", "template"],
        registry=metrics.registry,
    )
    logger = configure_service_logging(SERVICE_NAME, fault_state)

    notifications: deque[dict[str, Any]] = deque(maxlen=300)
    now = datetime.now(UTC)
    channels = ["email", "email", "sms", "webhook"]
    templates = [
        "order_confirmation",
        "shipment_dispatched",
        "payment_receipt",
        "order_confirmation",
    ]
    for idx, ord_rec in enumerate(generate_seed_orders(20)):
        cust = CUSTOMER_BY_ID.get(ord_rec["customer_id"])
        ch = channels[idx % len(channels)]
        tmpl = (
            "refund_processed"
            if ord_rec["status"] == "refunded"
            else templates[idx % len(templates)]
        )
        recipient = (
            cust["email"]
            if (cust and ch == "email")
            else (f"+1-555-01{10 + idx:02d}" if ch == "sms" else "https://hooks.store.local/orders")
        )
        notifications.append(
            {
                "notification_id": f"ntf_seed_{idx + 1:04d}",
                "channel": ch,
                "template": tmpl,
                "recipient": recipient,
                "order_id": ord_rec["order_id"],
                "subject": (
                    f"{tmpl.replace('_', ' ').title()} · {ord_rec['order_id']}"
                ),
                "preview": (
                    f"Confirmed {len(ord_rec['items'])} item(s) "
                    f"· Tracking {ord_rec['tracking_number']}"
                ),
                "status": "delivered",
                "provider": (
                    "SendGrid"
                    if ch == "email"
                    else ("Twilio" if ch == "sms" else "WebhookQueue")
                ),
                "version": fault_state.version,
                "created_at": (now - timedelta(minutes=(20 - idx) * 2)).isoformat(),
            }
        )

    app = FastAPI(title="notifications-service (simulated)")
    configure_tracing(app, SERVICE_NAME, fault_state.version)
    attach_telemetry(
        app,
        service_name=SERVICE_NAME,
        fault_state=fault_state,
        metrics=metrics,
        logger=logger,
    )
    app.include_router(
        create_internal_router(fault_state, on_state_change=metrics.sync_fault_state)
    )

    @app.post("/send")
    async def send_notification(req: SendNotificationRequest) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/send", start=start)

        provider = (
            "SendGrid"
            if req.channel == "email"
            else ("Twilio" if req.channel == "sms" else "WebhookQueue")
        )
        rec = {
            "notification_id": f"ntf_{uuid.uuid4().hex[:10]}",
            "channel": req.channel,
            "template": req.template,
            "recipient": req.recipient,
            "order_id": req.order_id,
            "subject": req.subject,
            "preview": req.preview,
            "status": "delivered",
            "provider": provider,
            "metadata": req.metadata,
            "version": fault_state.version,
            "created_at": datetime.now(UTC).isoformat(),
        }
        notifications.append(rec)
        sent_counter.labels(
            service=SERVICE_NAME, channel=req.channel, template=req.template
        ).inc()
        logger.info(
            "Dispatched %s notification (%s) to %s",
            req.channel,
            req.template,
            req.recipient,
            extra={"telemetry": {"event": "notification_sent", "route": "/send", "status": 200}},
        )
        return rec

    @app.get("/notifications")
    async def list_notifications(
        limit: int = Query(default=30, ge=1, le=100),
        channel: str = Query(default=""),
    ) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/notifications", start=start)
        items = list(reversed(notifications))
        if channel:
            items = [n for n in items if n["channel"] == channel]
        return {
            "notifications": items[:limit],
            "total": len(items),
            "version": fault_state.version,
        }

    @app.get("/stats")
    async def notification_stats() -> dict[str, Any]:
        all_n = list(notifications)
        by_channel: dict[str, int] = {}
        by_template: dict[str, int] = {}
        delivered = 0
        for n in all_n:
            by_channel[n["channel"]] = by_channel.get(n["channel"], 0) + 1
            by_template[n["template"]] = by_template.get(n["template"], 0) + 1
            if n["status"] == "delivered":
                delivered += 1
        rate = round((delivered / len(all_n)) * 100.0, 1) if all_n else 100.0
        return {
            "total_sent": len(all_n),
            "delivered_count": delivered,
            "delivery_rate_pct": rate,
            "queue_depth": 0,
            "by_channel": by_channel,
            "by_template": by_template,
            "version": fault_state.version,
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_notifications_app()
