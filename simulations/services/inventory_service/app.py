"""Simulated inventory-service reading sim-db with an in-memory cache."""

from __future__ import annotations

import asyncio
import os
import time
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

SERVICE_NAME = "inventory-service"
tracer = trace.get_tracer(__name__)


class ReserveRequest(BaseModel):
    sku: str = "SKU-100"
    quantity: int = 1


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
                    CREATE TABLE IF NOT EXISTS sim_inventory (
                        sku TEXT PRIMARY KEY,
                        available INT NOT NULL DEFAULT 1000
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "INSERT INTO sim_inventory (sku, available) "
                    "VALUES ('SKU-100', 1000), ('SKU-200', 500), ('SKU-300', 250) "
                    "ON CONFLICT (sku) DO NOTHING"
                )
            )
        return engine
    except Exception:
        return None


def create_inventory_app() -> FastAPI:
    fault_state = FaultState(service_name=SERVICE_NAME)
    metrics = ServiceMetrics(service_name=SERVICE_NAME)
    logger = configure_service_logging(SERVICE_NAME, fault_state)
    sim_engine = _init_sim_db()
    cache: dict[str, int] = {"SKU-100": 1000, "SKU-200": 500, "SKU-300": 250}

    def _clear_cache() -> None:
        cache.clear()
        logger.info(
            "In-memory inventory cache cleared",
            extra={"telemetry": {"event": "cache_cleared", "route": "/internal/remediate"}},
        )

    app = FastAPI(title="inventory-service (simulated)")
    configure_tracing(app, SERVICE_NAME, fault_state.version)
    attach_telemetry(
        app,
        service_name=SERVICE_NAME,
        fault_state=fault_state,
        metrics=metrics,
        logger=logger,
    )
    app.include_router(
        create_internal_router(
            fault_state,
            on_cache_clear=_clear_cache,
            on_state_change=metrics.sync_fault_state,
        )
    )

    async def _query_stock(sku: str, route: str) -> int:
        start = time.perf_counter()
        db_fault = fault_state.get_fault("db_down")
        if db_fault:
            metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(10)
            metrics.db_errors_total.labels(service=SERVICE_NAME, type="connection").inc()
            with tracer.start_as_current_span("db.select_inventory") as span:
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
            delay = float(latency_fault.params.get("delay_seconds", 1.5))
            with tracer.start_as_current_span("db.select_inventory_full_scan") as span:
                span.set_attribute("db.system", "postgresql")
                span.set_attribute("db.statement", "SELECT * FROM sim_inventory WHERE sku = $1")
                span.set_attribute("db.slow_query", True)
                metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(8)
                await asyncio.sleep(delay)
            logger.warning(
                "Slow query detected on sim_inventory (full table scan, %.0fms)",
                delay * 1000.0,
                extra={
                    "telemetry": {
                        "event": "slow_query",
                        "route": route,
                        "status": 200,
                        "duration_ms": round(delay * 1000.0, 2),
                        "error_type": "",
                    }
                },
            )

        cpu_fault = fault_state.get_fault("cpu_burn")
        if cpu_fault:
            await asyncio.sleep(0.15)

        if sku in cache and latency_fault is None:
            metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(1)
            return cache[sku]

        available = 1000
        if sim_engine is not None:
            with tracer.start_as_current_span("db.select_inventory") as span:
                span.set_attribute("db.system", "postgresql")
                try:
                    with sim_engine.connect() as conn:
                        row = conn.execute(
                            text("SELECT available FROM sim_inventory WHERE sku = :sku"),
                            {"sku": sku},
                        ).fetchone()
                        available = int(row[0]) if row else 100
                except Exception as exc:
                    metrics.db_errors_total.labels(service=SERVICE_NAME, type="connection").inc()
                    span.record_exception(exc)
                    raise HTTPException(status_code=503, detail="sim-db read failed") from exc
        cache[sku] = available
        metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(1)
        return available

    @app.get("/items/{sku}")
    async def get_item(sku: str) -> dict[str, Any]:
        available = await _query_stock(sku, "/items/{sku}")
        return {"sku": sku, "available": available, "version": fault_state.version}

    @app.post("/reserve")
    async def reserve(req: ReserveRequest) -> dict[str, Any]:
        available = await _query_stock(req.sku, "/reserve")
        return {
            "sku": req.sku,
            "reserved": req.quantity,
            "remaining": max(0, available - req.quantity),
            "version": fault_state.version,
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_inventory_app()
