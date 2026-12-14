"""Production-grade simulated payments-service with ledger, gateways, fraud & refunds."""

from __future__ import annotations

import asyncio
import os
import random
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from opentelemetry import trace
from prometheus_client import Counter
from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from simulations.services.common.ecom_data import (
    compute_fraud_score,
    generate_seed_orders,
    region_to_gateway,
)
from simulations.services.common.fault_state import FaultState, create_internal_router
from simulations.services.common.telemetry import (
    ServiceMetrics,
    attach_telemetry,
    configure_service_logging,
    configure_tracing,
)

SERVICE_NAME = "payments-service"
tracer = trace.get_tracer(__name__)


class ChargeRequest(BaseModel):
    sku: str = "SKU-100"
    amount_cents: int = 2499
    order_id: str | None = None
    customer_id: str | None = None
    payment_method: str = "visa_4242"
    currency: str = "USD"
    region: str = "US"
    idempotency_key: str | None = None


class RefundRequest(BaseModel):
    charge_id: str
    reason: str = "customer_requested"
    amount_cents: int | None = None


def _init_sim_db() -> Engine | None:
    db_url = os.environ.get("SIM_DB_URL", "").strip()
    if not db_url:
        return None
    try:
        engine = create_engine(db_url, pool_size=5, max_overflow=5, pool_pre_ping=True)
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS sim_charges (
                        id TEXT PRIMARY KEY,
                        sku TEXT NOT NULL,
                        amount_cents INT NOT NULL,
                        created_at TIMESTAMPTZ DEFAULT now()
                    )
                    """
                )
            )
        return engine
    except Exception:
        return None


def create_payments_app() -> FastAPI:
    fault_state = FaultState(service_name=SERVICE_NAME)
    metrics = ServiceMetrics(service_name=SERVICE_NAME)
    gmv_cents_counter = Counter(
        "payments_gmv_cents_total",
        "Total gross merchandise value charged in cents",
        labelnames=["service", "gateway"],
        registry=metrics.registry,
    )
    gateway_reqs_counter = Counter(
        "payments_gateway_requests_total",
        "Payment gateway authorizations by outcome",
        labelnames=["service", "gateway", "outcome"],
        registry=metrics.registry,
    )

    logger = configure_service_logging(SERVICE_NAME, fault_state)
    sim_engine = _init_sim_db()

    # Pre-seed charge ledger from deterministic production-like orders
    charges: deque[dict[str, Any]] = deque(maxlen=300)
    charges_by_id: dict[str, dict[str, Any]] = {}
    idempotency_cache: dict[str, dict[str, Any]] = {}
    for ord_rec in generate_seed_orders(35):
        fee = int(round(ord_rec["total_cents"] * 0.029)) + 30
        c_rec = {
            "charge_id": ord_rec["charge_id"],
            "order_id": ord_rec["order_id"],
            "customer_id": ord_rec["customer_id"],
            "sku": ord_rec["items"][0]["sku"],
            "amount_cents": ord_rec["total_cents"],
            "fee_cents": fee,
            "currency": "USD",
            "payment_method": ord_rec["payment_method"],
            "gateway": ord_rec["gateway"],
            "fraud_score": ord_rec["fraud_score"],
            "status": "refunded" if ord_rec["status"] == "refunded" else "captured",
            "refunded_cents": ord_rec["total_cents"] if ord_rec["status"] == "refunded" else 0,
            "version": fault_state.version,
            "created_at": ord_rec["created_at"],
        }
        charges.append(c_rec)
        charges_by_id[c_rec["charge_id"]] = c_rec

    app = FastAPI(title="payments-service (simulated)")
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

    @app.post("/charge")
    async def charge(req: ChargeRequest) -> dict[str, Any]:
        start = time.perf_counter()

        hang_fault = fault_state.get_fault("hang")
        if hang_fault:
            delay = float(hang_fault.params.get("delay_seconds", 8.0))
            logger.warning(
                "payments-service handler stalled waiting on lock",
                extra={
                    "telemetry": {
                        "event": "handler_hang",
                        "route": "/charge",
                        "status": 504,
                        "duration_ms": round(delay * 1000.0, 2),
                        "error_type": "ServiceHang",
                    }
                },
            )
            await asyncio.sleep(delay)

        err_fault = fault_state.get_fault("error_rate")
        if err_fault:
            prob = float(err_fault.params.get("rate", 0.5))
            if random.random() < prob:
                try:
                    raise RuntimeError(
                        f"Unhandled null dereference in charge_pipeline ({fault_state.version})"
                    )
                except RuntimeError as exc:
                    logger.error(
                        "Charge failed in payments-service version=%s",
                        fault_state.version,
                        exc_info=True,
                        extra={
                            "telemetry": {
                                "event": "charge_exception",
                                "route": "/charge",
                                "status": 500,
                                "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                                "error_type": "RuntimeError",
                            }
                        },
                    )
                    raise HTTPException(
                        status_code=500,
                        detail=f"Charge exception in {fault_state.version}",
                    ) from exc

        db_fault = fault_state.get_fault("db_down")
        if db_fault:
            metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(10)
            metrics.db_errors_total.labels(service=SERVICE_NAME, type="connection").inc()
            with tracer.start_as_current_span("db.insert_charge") as span:
                span.set_attribute("db.system", "postgresql")
                span.set_attribute("error", True)
                span.record_exception(ConnectionRefusedError("sim-db connection refused"))
            logger.error(
                "Connection refused connecting to sim-db:5432",
                extra={
                    "telemetry": {
                        "event": "db_connection_error",
                        "route": "/charge",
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
            with tracer.start_as_current_span("db.insert_charge") as span:
                span.set_attribute("db.system", "postgresql")
                span.set_attribute("db.slow_query", True)
                await asyncio.sleep(delay)

        if req.idempotency_key and req.idempotency_key in idempotency_cache:
            return idempotency_cache[req.idempotency_key]

        gateway = region_to_gateway(req.region, req.payment_method)
        fraud_score = compute_fraud_score(
            amount_cents=req.amount_cents,
            payment_method=req.payment_method,
            region=req.region,
        )
        fee_cents = int(round(req.amount_cents * 0.029)) + 30
        charge_id = f"chg_{uuid.uuid4().hex[:12]}"

        metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(2)
        if sim_engine is not None:
            with tracer.start_as_current_span("db.insert_charge") as span:
                span.set_attribute("db.system", "postgresql")
                try:
                    with sim_engine.begin() as conn:
                        conn.execute(
                            text(
                                "INSERT INTO sim_charges (id, sku, amount_cents) "
                                "VALUES (:id, :sku, :amount)"
                            ),
                            {"id": charge_id, "sku": req.sku, "amount": req.amount_cents},
                        )
                except Exception as exc:
                    metrics.db_errors_total.labels(service=SERVICE_NAME, type="connection").inc()
                    span.record_exception(exc)
                    raise HTTPException(status_code=503, detail="sim-db write failed") from exc

        metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(1)
        gmv_cents_counter.labels(service=SERVICE_NAME, gateway=gateway).inc(req.amount_cents)
        gateway_reqs_counter.labels(
            service=SERVICE_NAME, gateway=gateway, outcome="captured"
        ).inc()

        record = {
            "charge_id": charge_id,
            "order_id": req.order_id,
            "customer_id": req.customer_id or "guest",
            "sku": req.sku,
            "amount_cents": req.amount_cents,
            "fee_cents": fee_cents,
            "currency": req.currency,
            "payment_method": req.payment_method,
            "gateway": gateway,
            "fraud_score": fraud_score,
            "status": "captured",
            "refunded_cents": 0,
            "version": fault_state.version,
            "created_at": datetime.now(UTC).isoformat(),
        }
        charges.append(record)
        charges_by_id[charge_id] = record
        if req.idempotency_key:
            idempotency_cache[req.idempotency_key] = record
            if len(idempotency_cache) > 500:
                idempotency_cache.pop(next(iter(idempotency_cache)), None)

        return record

    @app.post("/refunds")
    async def create_refund(req: RefundRequest) -> dict[str, Any]:
        c_rec = charges_by_id.get(req.charge_id)
        if c_rec is None:
            raise HTTPException(status_code=404, detail=f"Charge {req.charge_id} not found")
        refund_amt = req.amount_cents or c_rec["amount_cents"]
        c_rec["status"] = "refunded"
        c_rec["refunded_cents"] = refund_amt
        gateway_reqs_counter.labels(
            service=SERVICE_NAME, gateway=c_rec["gateway"], outcome="refunded"
        ).inc()
        logger.info(
            "Refund processed for charge %s (%s cents)",
            req.charge_id,
            refund_amt,
            extra={"telemetry": {"event": "payment_refunded", "route": "/refunds", "status": 200}},
        )
        return {
            "refund_id": f"ref_{uuid.uuid4().hex[:10]}",
            "charge_id": req.charge_id,
            "amount_cents": refund_amt,
            "status": "refunded",
        }

    @app.get("/charges")
    async def list_charges(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
        items = list(reversed(charges))[:limit]
        return {"charges": items, "total": len(charges), "version": fault_state.version}

    @app.get("/stats")
    async def payment_stats() -> dict[str, Any]:
        all_c = list(charges)
        total = len(all_c)
        gmv = sum(int(c["amount_cents"]) for c in all_c)
        refunded = sum(int(c.get("refunded_cents", 0)) for c in all_c)
        fees = sum(int(c.get("fee_cents", 0)) for c in all_c)
        avg_order = int(round(gmv / total)) if total > 0 else 0
        avg_fraud = (
            round(sum(int(c.get("fraud_score", 0)) for c in all_c) / total, 1) if total else 0.0
        )
        by_gw: dict[str, dict[str, Any]] = {}
        for c in all_c:
            gw = str(c["gateway"])
            bucket = by_gw.setdefault(gw, {"gateway": gw, "count": 0, "gmv_cents": 0})
            bucket["count"] += 1
            bucket["gmv_cents"] += int(c["amount_cents"])

        return {
            "total_charges": total,
            "gmv_cents": gmv,
            "net_revenue_cents": max(0, gmv - refunded - fees),
            "refunded_cents": refunded,
            "avg_order_cents": avg_order,
            "avg_fraud_score": avg_fraud,
            "gateways": list(by_gw.values()),
            "version": fault_state.version,
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_payments_app()
