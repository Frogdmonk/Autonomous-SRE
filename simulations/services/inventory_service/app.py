"""Production-grade simulated inventory-service with 60 SKUs, 4 warehouses, cache & ledger."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from opentelemetry import trace
from prometheus_client import Counter
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from simulations.services.common.ecom_data import (
    CATALOG_BY_SKU,
    CATALOG_PRODUCTS,
    WAREHOUSE_REGIONS,
    region_to_warehouse,
)
from simulations.services.common.fault_state import FaultState, create_internal_router
from simulations.services.common.telemetry import (
    ServiceMetrics,
    attach_telemetry,
    configure_service_logging,
    configure_tracing,
)

SERVICE_NAME = "inventory-service"
tracer = trace.get_tracer(__name__)


class ReserveLineItem(BaseModel):
    sku: str = "SKU-100"
    quantity: int = Field(default=1, ge=1, le=50)


class ReserveRequest(BaseModel):
    sku: str = "SKU-100"
    quantity: int = Field(default=1, ge=1, le=50)
    items: list[ReserveLineItem] | None = None
    region: str = "US"
    order_id: str | None = None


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
            for prod in CATALOG_PRODUCTS:
                total_qty = sum(int(v) for v in prod["warehouses"].values())
                conn.execute(
                    text(
                        "INSERT INTO sim_inventory (sku, available) "
                        "VALUES (:sku, :qty) "
                        "ON CONFLICT (sku) DO NOTHING"
                    ),
                    {"sku": prod["sku"], "qty": total_qty},
                )
        return engine
    except Exception:
        return None


def create_inventory_app() -> FastAPI:
    fault_state = FaultState(service_name=SERVICE_NAME)
    metrics = ServiceMetrics(service_name=SERVICE_NAME)
    cache_hits_total = Counter(
        "inventory_cache_hits_total",
        "Inventory in-memory cache hits",
        labelnames=["service"],
        registry=metrics.registry,
    )
    cache_misses_total = Counter(
        "inventory_cache_misses_total",
        "Inventory in-memory cache misses",
        labelnames=["service"],
        registry=metrics.registry,
    )
    reservations_total = Counter(
        "inventory_reservations_total",
        "Inventory reservation outcomes",
        labelnames=["service", "warehouse", "outcome"],
        registry=metrics.registry,
    )

    logger = configure_service_logging(SERVICE_NAME, fault_state)
    sim_engine = _init_sim_db()

    # Live per-warehouse stock for all 60 products
    stock_by_sku: dict[str, dict[str, int]] = {
        p["sku"]: {wh: int(qty) for wh, qty in p["warehouses"].items()}
        for p in CATALOG_PRODUCTS
    }
    cache: dict[str, int] = {sku: sum(wh.values()) for sku, wh in stock_by_sku.items()}
    reservations: dict[str, dict[str, Any]] = {}
    cache_stats = {"hits": 0, "misses": 0}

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

    async def _query_stock(sku: str, route: str) -> tuple[int, bool]:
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
                span.set_attribute(
                    "db.statement",
                    "SELECT sku, warehouses FROM sim_inventory WHERE sku = $1",
                )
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
            cache_stats["hits"] += 1
            cache_hits_total.labels(service=SERVICE_NAME).inc()
            metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(1)
            return cache[sku], True

        cache_stats["misses"] += 1
        cache_misses_total.labels(service=SERVICE_NAME).inc()
        available = sum(stock_by_sku.get(sku, {"us-east-1": 100}).values())
        if sim_engine is not None:
            with tracer.start_as_current_span("db.select_inventory") as span:
                span.set_attribute("db.system", "postgresql")
                try:
                    with sim_engine.connect() as conn:
                        row = conn.execute(
                            text("SELECT available FROM sim_inventory WHERE sku = :sku"),
                            {"sku": sku},
                        ).fetchone()
                        if row is not None:
                            available = int(row[0])
                except Exception as exc:
                    metrics.db_errors_total.labels(service=SERVICE_NAME, type="connection").inc()
                    span.record_exception(exc)
                    raise HTTPException(status_code=503, detail="sim-db read failed") from exc

        cache[sku] = available
        metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(1)
        return available, False

    def _enrich_product(prod: dict[str, Any]) -> dict[str, Any]:
        wh_map = dict(stock_by_sku.get(prod["sku"], prod["warehouses"]))
        total_avail = sum(wh_map.values())
        return {
            **prod,
            "warehouses": wh_map,
            "available": total_avail,
            "low_stock": total_avail <= int(prod.get("reorder_point", 25)),
        }

    @app.get("/items")
    async def list_items(
        q: str = Query(default=""),
        category: str = Query(default=""),
        warehouse: str = Query(default=""),
        in_stock_only: bool = Query(default=False),
        limit: int = Query(default=24, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        # Check db_down/latency once on catalog list so faults affect browsing realistically
        await _query_stock("SKU-100", "/items")
        q_low = q.strip().lower()
        cat_low = category.strip().lower()
        filtered: list[dict[str, Any]] = []
        for prod in CATALOG_PRODUCTS:
            enriched = _enrich_product(prod)
            if cat_low and cat_low != "all" and enriched["category"].lower() != cat_low:
                continue
            if warehouse and enriched["warehouses"].get(warehouse, 0) <= 0:
                continue
            if in_stock_only and enriched["available"] <= 0:
                continue
            if q_low:
                hay = (
                    f"{enriched['sku']} {enriched['name']} {enriched['brand']} "
                    f"{enriched['category']} {' '.join(enriched['tags'])}"
                ).lower()
                if q_low not in hay:
                    continue
            filtered.append(enriched)

        return {
            "items": filtered[offset : offset + limit],
            "total": len(filtered),
            "limit": limit,
            "offset": offset,
            "categories": sorted({p["category"] for p in CATALOG_PRODUCTS}),
            "version": fault_state.version,
        }

    @app.get("/items/{sku}")
    async def get_item(sku: str) -> dict[str, Any]:
        available, cache_hit = await _query_stock(sku, "/items/{sku}")
        prod = CATALOG_BY_SKU.get(sku)
        if prod is None:
            return {
                "sku": sku,
                "available": available,
                "cache_hit": cache_hit,
                "version": fault_state.version,
            }
        enriched = _enrich_product(prod)
        enriched["available"] = available
        enriched["cache_hit"] = cache_hit
        enriched["version"] = fault_state.version
        return enriched

    @app.post("/reserve")
    async def reserve(req: ReserveRequest) -> dict[str, Any]:
        lines = req.items or [ReserveLineItem(sku=req.sku, quantity=req.quantity)]
        preferred_wh = region_to_warehouse(req.region)
        reserved_lines: list[dict[str, Any]] = []
        primary_remaining = 0

        for line in lines:
            available, _ = await _query_stock(line.sku, "/reserve")
            wh_map = stock_by_sku.get(line.sku)
            selected_wh = preferred_wh
            if wh_map is not None:
                if wh_map.get(preferred_wh, 0) >= line.quantity:
                    wh_map[preferred_wh] -= line.quantity
                else:
                    # Fallback to warehouse with highest available stock
                    best_wh = max(wh_map.keys(), key=lambda w: wh_map[w])
                    selected_wh = best_wh
                    wh_map[best_wh] = max(0, wh_map[best_wh] - line.quantity)
                    # Replenish synthetic demo stock cleanly if it runs near zero during load tests
                    if sum(wh_map.values()) < 5:
                        wh_map[best_wh] += 40
                new_total = sum(wh_map.values())
                cache[line.sku] = new_total
                remaining = new_total
            else:
                remaining = max(0, available - line.quantity)
                cache[line.sku] = remaining

            if line.sku == lines[0].sku:
                primary_remaining = remaining
            reservations_total.labels(
                service=SERVICE_NAME, warehouse=selected_wh, outcome="reserved"
            ).inc()
            reserved_lines.append(
                {
                    "sku": line.sku,
                    "quantity": line.quantity,
                    "warehouse": selected_wh,
                    "remaining": remaining,
                }
            )

        res_id = f"res_{uuid.uuid4().hex[:12]}"
        reservations[res_id] = {
            "reservation_id": res_id,
            "order_id": req.order_id,
            "items": reserved_lines,
            "status": "active",
            "created_at": time.time(),
        }
        if len(reservations) > 500:
            oldest = next(iter(reservations))
            reservations.pop(oldest, None)

        total_qty = sum(line.quantity for line in lines)
        return {
            "reservation_id": res_id,
            "sku": lines[0].sku,
            "reserved": total_qty,
            "remaining": primary_remaining,
            "warehouse": reserved_lines[0]["warehouse"],
            "items": reserved_lines,
            "version": fault_state.version,
        }

    @app.post("/reservations/{reservation_id}/release")
    async def release_reservation(reservation_id: str) -> dict[str, Any]:
        rec = reservations.get(reservation_id)
        if rec is None:
            return {"reservation_id": reservation_id, "status": "not_found"}
        if rec["status"] == "released":
            return {"reservation_id": reservation_id, "status": "already_released"}
        for item in rec["items"]:
            wh_map = stock_by_sku.get(item["sku"])
            if wh_map is not None:
                wh = item["warehouse"]
                wh_map[wh] = wh_map.get(wh, 0) + int(item["quantity"])
                cache[item["sku"]] = sum(wh_map.values())
        rec["status"] = "released"
        logger.info(
            "Released inventory reservation %s",
            reservation_id,
            extra={"telemetry": {"event": "inventory_released", "route": "/reservations/release"}},
        )
        return {"reservation_id": reservation_id, "status": "released"}

    @app.get("/warehouses/summary")
    async def warehouses_summary() -> dict[str, Any]:
        by_wh: dict[str, dict[str, Any]] = {
            wh: {"warehouse": wh, "total_units": 0, "low_stock_skus": 0}
            for wh in WAREHOUSE_REGIONS
        }
        total_units = 0
        low_stock_count = 0
        for prod in CATALOG_PRODUCTS:
            wh_map = stock_by_sku[prod["sku"]]
            sku_sum = sum(wh_map.values())
            total_units += sku_sum
            if sku_sum <= int(prod.get("reorder_point", 25)):
                low_stock_count += 1
            for wh in WAREHOUSE_REGIONS:
                qty = wh_map.get(wh, 0)
                by_wh[wh]["total_units"] += qty
                if qty <= 8:
                    by_wh[wh]["low_stock_skus"] += 1

        active_res = sum(1 for r in reservations.values() if r["status"] == "active")
        return {
            "total_skus": len(CATALOG_PRODUCTS),
            "total_units": total_units,
            "low_stock_skus": low_stock_count,
            "active_reservations": active_res,
            "cache_hits": cache_stats["hits"],
            "cache_misses": cache_stats["misses"],
            "warehouses": list(by_wh.values()),
            "version": fault_state.version,
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_inventory_app()
