"""Simulated payments-service writing charge records to sim-db."""

from __future__ import annotations

import asyncio
import os
import random
import time
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException
from opentelemetry import trace
from pydantic import BaseModel
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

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
    logger = configure_service_logging(SERVICE_NAME, fault_state)
    sim_engine = _init_sim_db()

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
        return {
            "charge_id": charge_id,
            "sku": req.sku,
            "amount_cents": req.amount_cents,
            "version": fault_state.version,
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_payments_app()
