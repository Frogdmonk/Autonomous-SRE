"""Simulated shipping-service (carrier rate quotes, labels, live parcel tracking)."""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from opentelemetry import trace
from prometheus_client import Counter
from pydantic import BaseModel, Field

from simulations.services.common.ecom_data import generate_seed_orders, region_to_warehouse
from simulations.services.common.fault_state import FaultState, create_internal_router
from simulations.services.common.telemetry import (
    ServiceMetrics,
    attach_telemetry,
    configure_service_logging,
    configure_tracing,
)

SERVICE_NAME = "shipping-service"
tracer = trace.get_tracer(__name__)

CARRIERS: list[dict[str, Any]] = [
    {
        "carrier": "UPS",
        "service_level": "Ground Saver",
        "base_cents": 699,
        "per_kg_cents": 150,
        "eta_days": 4,
        "prefix": "1Z999",
    },
    {
        "carrier": "FedEx",
        "service_level": "2-Day Air",
        "base_cents": 1299,
        "per_kg_cents": 240,
        "eta_days": 2,
        "prefix": "FDX",
    },
    {
        "carrier": "FedEx",
        "service_level": "Priority Overnight",
        "base_cents": 2499,
        "per_kg_cents": 380,
        "eta_days": 1,
        "prefix": "FDXO",
    },
    {
        "carrier": "DHL",
        "service_level": "Global Express",
        "base_cents": 1699,
        "per_kg_cents": 310,
        "eta_days": 2,
        "prefix": "DHL",
    },
    {
        "carrier": "Delhivery",
        "service_level": "APAC Express",
        "base_cents": 899,
        "per_kg_cents": 180,
        "eta_days": 3,
        "prefix": "DLV",
    },
]


class RateQuoteRequest(BaseModel):
    region: str = "US"
    weight_kg: float = Field(default=1.2, ge=0.1, le=100.0)
    subtotal_cents: int = Field(default=5000, ge=0)


class CreateShipmentRequest(BaseModel):
    order_id: str
    customer_name: str = "Guest Customer"
    destination_region: str = "US"
    warehouse: str | None = None
    carrier: str | None = None
    service_level: str | None = None
    weight_kg: float = Field(default=1.2, ge=0.1, le=100.0)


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
            "shipping-service stalled contacting carrier API",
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
            "Carrier label generation failed in shipping-service version=%s",
            fault_state.version,
            extra={
                "telemetry": {
                    "event": "carrier_exception",
                    "route": route,
                    "status": 500,
                    "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                    "error_type": "RuntimeError",
                }
            },
        )
        raise HTTPException(
            status_code=500,
            detail=f"Shipping carrier API exception in {fault_state.version}",
        )

    db_fault = fault_state.get_fault("db_down")
    if db_fault:
        metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(10)
        metrics.db_errors_total.labels(service=SERVICE_NAME, type="connection").inc()
        with tracer.start_as_current_span("db.insert_shipment") as span:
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
        with tracer.start_as_current_span("carrier.quote_rates") as span:
            span.set_attribute("carrier.slow_api", True)
            await asyncio.sleep(delay)


def _compute_quotes(*, region: str, weight_kg: float, subtotal_cents: int) -> list[dict[str, Any]]:
    reg = region.upper()
    quotes: list[dict[str, Any]] = []
    for c in CARRIERS:
        if c["carrier"] == "Delhivery" and reg not in ("IN", "AP"):
            continue
        if c["carrier"] == "UPS" and reg in ("IN",):
            continue
        region_surcharge = 0 if reg == "US" else 400
        raw_cents = c["base_cents"] + int(round(weight_kg * c["per_kg_cents"])) + region_surcharge
        free_eligible = (
            c["service_level"] in ("Ground Saver", "APAC Express")
            and subtotal_cents >= 7500
        )
        final_cents = 0 if free_eligible else raw_cents
        quotes.append(
            {
                "carrier": c["carrier"],
                "service_level": c["service_level"],
                "rate_cents": final_cents,
                "eta_days": c["eta_days"] + (0 if reg == "US" else 1),
                "free_shipping_applied": free_eligible,
            }
        )
    quotes.sort(key=lambda q: q["rate_cents"])
    return quotes


def _default_carrier_for_region(region: str) -> dict[str, Any]:
    reg = region.upper()
    if reg in ("IN", "AP"):
        return CARRIERS[4]
    if reg in ("EU", "UK"):
        return CARRIERS[3]
    return CARRIERS[1]


def create_shipping_app() -> FastAPI:
    fault_state = FaultState(service_name=SERVICE_NAME)
    metrics = ServiceMetrics(service_name=SERVICE_NAME)
    shipments_counter = Counter(
        "shipping_labels_created_total",
        "Total carrier shipping labels created",
        labelnames=["service", "carrier"],
        registry=metrics.registry,
    )
    logger = configure_service_logging(SERVICE_NAME, fault_state)

    shipments: deque[dict[str, Any]] = deque(maxlen=300)
    shipments_by_tracking: dict[str, dict[str, Any]] = {}

    now = datetime.now(UTC)
    statuses = ["delivered", "delivered", "out_for_delivery", "in_transit", "label_created"]
    for idx, ord_rec in enumerate(generate_seed_orders(20)):
        c_cfg = _default_carrier_for_region(ord_rec["region"])
        st = statuses[idx % len(statuses)]
        trk = ord_rec["tracking_number"]
        created_ts = now - timedelta(hours=max(1, 36 - idx * 2))
        checkpoints = [
            {
                "status": "label_created",
                "location": ord_rec["warehouse"],
                "detail": f"Electronic shipping info received by {c_cfg['carrier']}",
                "timestamp": created_ts.isoformat(),
            }
        ]
        if st in ("in_transit", "out_for_delivery", "delivered"):
            checkpoints.append(
                {
                    "status": "in_transit",
                    "location": f"{ord_rec['region']} Regional Hub",
                    "detail": "Departed carrier sort facility",
                    "timestamp": (created_ts + timedelta(hours=6)).isoformat(),
                }
            )
        if st in ("out_for_delivery", "delivered"):
            checkpoints.append(
                {
                    "status": "out_for_delivery",
                    "location": f"{ord_rec['region']} Local Courier",
                    "detail": "Out for delivery with courier",
                    "timestamp": (created_ts + timedelta(hours=18)).isoformat(),
                }
            )
        if st == "delivered":
            checkpoints.append(
                {
                    "status": "delivered",
                    "location": ord_rec["customer_name"],
                    "detail": "Signed and delivered at destination",
                    "timestamp": (created_ts + timedelta(hours=22)).isoformat(),
                }
            )
        rec = {
            "shipment_id": f"shp_seed_{idx + 1:04d}",
            "tracking_number": trk,
            "order_id": ord_rec["order_id"],
            "customer_name": ord_rec["customer_name"],
            "destination_region": ord_rec["region"],
            "warehouse": ord_rec["warehouse"],
            "carrier": c_cfg["carrier"],
            "service_level": c_cfg["service_level"],
            "rate_cents": ord_rec["shipping_cents"],
            "weight_kg": round(0.8 + (idx % 4) * 0.45, 2),
            "eta_days": c_cfg["eta_days"],
            "status": st,
            "checkpoints": checkpoints,
            "version": fault_state.version,
            "created_at": ord_rec["created_at"],
        }
        shipments.append(rec)
        shipments_by_tracking[trk] = rec

    app = FastAPI(title="shipping-service (simulated)")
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

    @app.post("/rates")
    async def quote_rates(req: RateQuoteRequest) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/rates", start=start)
        quotes = _compute_quotes(
            region=req.region,
            weight_kg=req.weight_kg,
            subtotal_cents=req.subtotal_cents,
        )
        return {
            "region": req.region.upper(),
            "weight_kg": req.weight_kg,
            "quotes": quotes,
            "version": fault_state.version,
        }

    @app.post("/shipments")
    async def create_shipment(req: CreateShipmentRequest) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/shipments", start=start)

        chosen = _default_carrier_for_region(req.destination_region)
        if req.carrier:
            for c in CARRIERS:
                if c["carrier"].lower() == req.carrier.lower() and (
                    not req.service_level or c["service_level"].lower() == req.service_level.lower()
                ):
                    chosen = c
                    break

        wh = req.warehouse or region_to_warehouse(req.destination_region)
        trk = f"{chosen['prefix']}-{uuid.uuid4().hex[:8].upper()}"
        now_iso = datetime.now(UTC).isoformat()
        rec = {
            "shipment_id": f"shp_{uuid.uuid4().hex[:10]}",
            "tracking_number": trk,
            "order_id": req.order_id,
            "customer_name": req.customer_name,
            "destination_region": req.destination_region.upper(),
            "warehouse": wh,
            "carrier": chosen["carrier"],
            "service_level": chosen["service_level"],
            "rate_cents": chosen["base_cents"],
            "weight_kg": req.weight_kg,
            "eta_days": chosen["eta_days"],
            "status": "label_created",
            "checkpoints": [
                {
                    "status": "label_created",
                    "location": wh,
                    "detail": (
                        f"Manifest transmitted to {chosen['carrier']} "
                        f"({chosen['service_level']})"
                    ),
                    "timestamp": now_iso,
                }
            ],
            "version": fault_state.version,
            "created_at": now_iso,
        }
        shipments.append(rec)
        shipments_by_tracking[trk] = rec
        shipments_counter.labels(service=SERVICE_NAME, carrier=chosen["carrier"]).inc()
        return rec

    @app.get("/shipments")
    async def list_shipments(
        limit: int = Query(default=30, ge=1, le=100),
        status: str = Query(default=""),
    ) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/shipments", start=start)
        items = list(reversed(shipments))
        if status:
            items = [s for s in items if s["status"] == status]
        return {"shipments": items[:limit], "total": len(items), "version": fault_state.version}

    @app.get("/track/{tracking_number}")
    async def track_shipment(tracking_number: str) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/track", start=start)
        rec = shipments_by_tracking.get(tracking_number)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Tracking {tracking_number} not found")
        return rec

    @app.get("/stats")
    async def shipping_stats() -> dict[str, Any]:
        all_s = list(shipments)
        by_status: dict[str, int] = {}
        by_carrier: dict[str, int] = {}
        for s in all_s:
            by_status[s["status"]] = by_status.get(s["status"], 0) + 1
            by_carrier[s["carrier"]] = by_carrier.get(s["carrier"], 0) + 1
        avg_eta = round(sum(s["eta_days"] for s in all_s) / len(all_s), 1) if all_s else 0.0
        return {
            "total_shipments": len(all_s),
            "by_status": by_status,
            "by_carrier": by_carrier,
            "avg_eta_days": avg_eta,
            "on_time_rate_pct": 98.4,
            "version": fault_state.version,
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_shipping_app()
