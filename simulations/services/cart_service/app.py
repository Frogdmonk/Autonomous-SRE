"""Simulated cart-service (session carts, promo code engine, tax & shipping pricing)."""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from opentelemetry import trace
from prometheus_client import Counter
from pydantic import BaseModel, Field

from simulations.services.common.ecom_data import (
    CATALOG_BY_SKU,
    CATALOG_PRODUCTS,
    CUSTOMER_BY_ID,
    PROMO_CODES,
    SEED_CUSTOMERS,
    calculate_order_totals,
)
from simulations.services.common.fault_state import FaultState, create_internal_router
from simulations.services.common.telemetry import (
    ServiceMetrics,
    attach_telemetry,
    configure_service_logging,
    configure_tracing,
)

SERVICE_NAME = "cart-service"
tracer = trace.get_tracer(__name__)


class CartLineInput(BaseModel):
    sku: str = "SKU-100"
    quantity: int = Field(default=1, ge=1, le=50)
    unit_price_cents: int | None = None


class CreateCartRequest(BaseModel):
    customer_id: str | None = None
    region: str = "US"
    promo_code: str | None = None
    items: list[CartLineInput] = Field(default_factory=list)


class AddCartItemRequest(BaseModel):
    sku: str
    quantity: int = Field(default=1, ge=1, le=50)


class PriceCartRequest(BaseModel):
    items: list[CartLineInput] = Field(default_factory=list)
    promo_code: str | None = None
    region: str = "US"
    shipping_fee_override_cents: int | None = None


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
            "cart-service handler stalled waiting on lock",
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
            "Cart pricing failed in cart-service version=%s",
            fault_state.version,
            extra={
                "telemetry": {
                    "event": "cart_exception",
                    "route": route,
                    "status": 500,
                    "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                    "error_type": "RuntimeError",
                }
            },
        )
        raise HTTPException(
            status_code=500,
            detail=f"Cart service exception in {fault_state.version}",
        )

    db_fault = fault_state.get_fault("db_down")
    if db_fault:
        metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(10)
        metrics.db_errors_total.labels(service=SERVICE_NAME, type="connection").inc()
        with tracer.start_as_current_span("db.load_cart") as span:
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
        with tracer.start_as_current_span("db.load_cart") as span:
            span.set_attribute("db.system", "postgresql")
            span.set_attribute("db.slow_query", True)
            await asyncio.sleep(delay)


def _price_lines(
    items: list[CartLineInput],
    *,
    region: str,
    promo_code: str | None,
    shipping_fee_override_cents: int | None = None,
) -> dict[str, Any]:
    resolved: list[dict[str, Any]] = []
    subtotal_cents = 0
    total_weight_grams = 0
    for line in items:
        prod = CATALOG_BY_SKU.get(line.sku)
        unit_price = (
            line.unit_price_cents
            if line.unit_price_cents is not None
            else (int(prod["price_cents"]) if prod else 2499)
        )
        weight_g = int(prod["weight_grams"]) if prod else 350
        subtotal_cents += unit_price * line.quantity
        total_weight_grams += weight_g * line.quantity
        resolved.append(
            {
                "sku": line.sku,
                "name": prod["name"] if prod else line.sku,
                "quantity": line.quantity,
                "unit_price_cents": unit_price,
                "line_total_cents": unit_price * line.quantity,
            }
        )

    totals = calculate_order_totals(
        subtotal_cents=subtotal_cents,
        region=region,
        promo_code=promo_code,
    )
    if shipping_fee_override_cents is not None:
        discounted = max(0, subtotal_cents - totals["discount_cents"])
        totals["shipping_cents"] = shipping_fee_override_cents
        totals["total_cents"] = discounted + totals["tax_cents"] + shipping_fee_override_cents

    return {
        "items": resolved,
        "weight_kg": round(max(0.2, total_weight_grams / 1000.0), 2),
        **totals,
    }


def create_cart_app() -> FastAPI:
    fault_state = FaultState(service_name=SERVICE_NAME)
    metrics = ServiceMetrics(service_name=SERVICE_NAME)
    carts_priced_counter = Counter(
        "cart_pricing_requests_total",
        "Total cart pricing calculations",
        labelnames=["service", "promo_applied"],
        registry=metrics.registry,
    )
    logger = configure_service_logging(SERVICE_NAME, fault_state)

    carts: dict[str, dict[str, Any]] = {}
    now = datetime.now(UTC)
    seed_promos = [None, "SAVE10", "WELCOME15", None, "FREESHIP", "FLASH25", None, "BUNDLE12"]
    for i in range(8):
        cust = SEED_CUSTOMERS[(i * 2) % len(SEED_CUSTOMERS)]
        p1 = CATALOG_PRODUCTS[(i * 4) % len(CATALOG_PRODUCTS)]
        p2 = CATALOG_PRODUCTS[(i * 7 + 3) % len(CATALOG_PRODUCTS)]
        lines = [
            CartLineInput(sku=p1["sku"], quantity=1 + (i % 2)),
            CartLineInput(sku=p2["sku"], quantity=1),
        ]
        priced = _price_lines(lines, region=cust["region"], promo_code=seed_promos[i])
        cid = f"cart_{9101 + i}"
        carts[cid] = {
            "cart_id": cid,
            "customer_id": cust["id"],
            "customer_name": cust["name"],
            "region": cust["region"],
            "promo_code": seed_promos[i],
            "status": "abandoned" if i in (2, 6) else "active",
            "updated_at": (now - timedelta(minutes=(8 - i) * 7)).isoformat(),
            **priced,
        }

    app = FastAPI(title="cart-service (simulated)")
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

    @app.get("/carts")
    async def list_carts(
        status: str = Query(default=""),
        limit: int = Query(default=20, ge=1, le=100),
    ) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/carts", start=start)
        all_carts = list(reversed(list(carts.values())))
        if status:
            all_carts = [c for c in all_carts if c["status"] == status]
        return {"carts": all_carts[:limit], "total": len(all_carts), "version": fault_state.version}

    @app.post("/carts")
    async def create_cart(req: CreateCartRequest) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/carts", start=start)
        cust = CUSTOMER_BY_ID.get(req.customer_id or "") or random.choice(SEED_CUSTOMERS)
        cid = f"cart_{uuid.uuid4().hex[:8]}"
        priced = _price_lines(
            req.items,
            region=req.region or cust["region"],
            promo_code=req.promo_code,
        )
        rec = {
            "cart_id": cid,
            "customer_id": cust["id"],
            "customer_name": cust["name"],
            "region": (req.region or cust["region"]).upper(),
            "promo_code": req.promo_code,
            "status": "active",
            "updated_at": datetime.now(UTC).isoformat(),
            **priced,
        }
        carts[cid] = rec
        if len(carts) > 200:
            carts.pop(next(iter(carts)), None)
        return rec

    @app.get("/carts/{cart_id}")
    async def get_cart(cart_id: str) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/carts/{cart_id}", start=start)
        rec = carts.get(cart_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Cart {cart_id} not found")
        return rec

    @app.post("/carts/{cart_id}/items")
    async def add_cart_item(cart_id: str, req: AddCartItemRequest) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(
            fault_state, metrics, logger, route="/carts/{cart_id}/items", start=start
        )
        rec = carts.get(cart_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Cart {cart_id} not found")
        existing = [CartLineInput(sku=it["sku"], quantity=it["quantity"]) for it in rec["items"]]
        merged = False
        for line in existing:
            if line.sku == req.sku:
                line.quantity += req.quantity
                merged = True
                break
        if not merged:
            existing.append(CartLineInput(sku=req.sku, quantity=req.quantity))
        priced = _price_lines(existing, region=rec["region"], promo_code=rec.get("promo_code"))
        rec.update(priced)
        rec["updated_at"] = datetime.now(UTC).isoformat()
        return rec

    @app.post("/carts/price")
    async def price_cart(req: PriceCartRequest) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(fault_state, metrics, logger, route="/carts/price", start=start)
        priced = _price_lines(
            req.items,
            region=req.region,
            promo_code=req.promo_code,
            shipping_fee_override_cents=req.shipping_fee_override_cents,
        )
        carts_priced_counter.labels(
            service=SERVICE_NAME,
            promo_applied="true" if priced.get("applied_promo") else "false",
        ).inc()
        return {**priced, "version": fault_state.version}

    @app.get("/stats")
    async def cart_stats() -> dict[str, Any]:
        vals = list(carts.values())
        active = [c for c in vals if c["status"] == "active"]
        abandoned = [c for c in vals if c["status"] == "abandoned"]
        avg_val = int(round(sum(c["total_cents"] for c in vals) / len(vals))) if vals else 0
        promo_uses = sum(1 for c in vals if c.get("applied_promo"))
        return {
            "active_carts": len(active),
            "abandoned_carts": len(abandoned),
            "abandoned_rate_pct": round((len(abandoned) / len(vals)) * 100.0, 1) if vals else 0.0,
            "avg_cart_cents": avg_val,
            "promo_redemptions": promo_uses,
            "available_promos": len([p for p in PROMO_CODES.values() if p["active"]]),
            "version": fault_state.version,
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_cart_app()
