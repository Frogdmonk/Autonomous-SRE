"""Production-grade simulated checkout-api (edge BFF & 5-step order saga orchestrator)."""

from __future__ import annotations

import asyncio
import os
import random
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from simulations.services.common.ecom_data import (
    CATALOG_BY_SKU,
    CUSTOMER_BY_ID,
    PROMO_CODES,
    SEED_CUSTOMERS,
    calculate_order_totals,
    generate_seed_orders,
    region_to_warehouse,
)
from simulations.services.common.fault_state import FaultState, create_internal_router
from simulations.services.common.telemetry import (
    ServiceMetrics,
    attach_telemetry,
    configure_service_logging,
    configure_tracing,
)

SERVICE_NAME = "checkout-api"


class OrderLineInput(BaseModel):
    sku: str = "SKU-100"
    quantity: int = Field(default=1, ge=1, le=50)


class CheckoutRequest(BaseModel):
    sku: str = "SKU-100"
    quantity: int = Field(default=1, ge=1, le=50)
    amount_cents: int | None = None
    items: list[OrderLineInput] | None = None
    customer_id: str | None = None
    region: str | None = None
    payment_method: str | None = None
    promo_code: str | None = None
    carrier: str | None = None
    service_level: str | None = None
    shipping_fee_override_cents: int | None = None
    idempotency_key: str | None = None


class ShippingRateInput(BaseModel):
    region: str = "US"
    weight_kg: float = Field(default=1.2, ge=0.1, le=100.0)
    subtotal_cents: int = Field(default=5000, ge=0)


def create_checkout_app() -> FastAPI:
    fault_state = FaultState(service_name=SERVICE_NAME)
    metrics = ServiceMetrics(service_name=SERVICE_NAME)
    logger = configure_service_logging(SERVICE_NAME, fault_state)

    app = FastAPI(title="checkout-api (simulated)")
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

    payments_url = os.environ.get("PAYMENTS_SERVICE_URL", "http://payments-service:8102")
    inventory_url = os.environ.get("INVENTORY_SERVICE_URL", "http://inventory-service:8103")
    catalog_search_url = os.environ.get("CATALOG_SEARCH_URL", "http://catalog-search-service:8104")
    cart_url = os.environ.get("CART_SERVICE_URL", "http://cart-service:8105")
    shipping_url = os.environ.get("SHIPPING_SERVICE_URL", "http://shipping-service:8106")
    notifications_url = os.environ.get("NOTIFICATIONS_SERVICE_URL", "http://notifications-service:8107")
    dep_timeout = float(os.environ.get("DEPENDENCY_TIMEOUT_SECONDS", "2.5"))

    # Seed historical e-commerce orders ledger
    orders: deque[dict[str, Any]] = deque(maxlen=300)
    orders_by_id: dict[str, dict[str, Any]] = {}
    order_seq = {"n": 90100}
    for ord_rec in generate_seed_orders(35):
        orders.append(ord_rec)
        orders_by_id[ord_rec["order_id"]] = ord_rec

    async def _release_inventory_best_effort(reservation_id: str) -> None:
        if not reservation_id:
            return
        try:
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                await client.post(f"{inventory_url}/reservations/{reservation_id}/release")
            logger.info(
                "Saga compensation released inventory reservation %s",
                reservation_id,
                extra={
                    "telemetry": {
                        "event": "saga_compensation",
                        "route": "/checkout",
                        "status": 200,
                    }
                },
            )
        except Exception:
            pass

    @app.get("/catalog")
    async def catalog(
        sku: str | None = Query(default=None),
        q: str = Query(default=""),
        category: str = Query(default=""),
        sort: str = Query(default="relevance"),
        limit: int = Query(default=24, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                if sku:
                    resp = await client.get(f"{inventory_url}/items/{sku}")
                    outcome = "ok" if resp.status_code < 500 else "error"
                    metrics.dependency_requests_total.labels(
                        service=SERVICE_NAME, target="inventory-service", outcome=outcome
                    ).inc()
                    if resp.status_code >= 500:
                        raise HTTPException(status_code=502, detail="Inventory upstream error")
                    return {"sku": sku, "inventory": resp.json()}

                # Try catalog-search-service first for search queries, fallback to inventory
                try:
                    search_resp = await client.get(
                        f"{catalog_search_url}/search",
                        params={"q": q, "category": category, "sort": sort, "limit": limit},
                    )
                    metrics.dependency_requests_total.labels(
                        service=SERVICE_NAME,
                        target="catalog-search-service",
                        outcome="ok" if search_resp.status_code < 500 else "error",
                    ).inc()
                    if search_resp.status_code < 500:
                        return search_resp.json()
                    if search_resp.status_code >= 500:
                        raise HTTPException(status_code=502, detail="Catalog search upstream error")
                except httpx.ConnectError:
                    pass

                resp = await client.get(
                    f"{inventory_url}/items",
                    params={"q": q, "category": category, "limit": limit, "offset": offset},
                )
                outcome = "ok" if resp.status_code < 500 else "error"
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="inventory-service", outcome=outcome
                ).inc()
                if resp.status_code >= 500:
                    raise HTTPException(status_code=502, detail="Inventory upstream error")
                return resp.json()
        except httpx.TimeoutException as exc:
            target = "inventory-service" if sku else "catalog-search-service"
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target=target, outcome="timeout"
            ).inc()
            logger.error(
                "Timeout calling %s for catalog",
                target,
                extra={
                    "telemetry": {
                        "event": "dependency_timeout",
                        "route": "/catalog",
                        "status": 504,
                        "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                        "error_type": "TimeoutException",
                    }
                },
            )
            raise HTTPException(status_code=504, detail=f"{target} timeout") from exc

    @app.get("/catalog/search")
    async def search_catalog_proxy(
        q: str = Query(default=""),
        category: str = Query(default=""),
        sort: str = Query(default="relevance"),
        limit: int = Query(default=24, ge=1, le=100),
    ) -> dict[str, Any]:
        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                resp = await client.get(
                    f"{catalog_search_url}/search",
                    params={"q": q, "category": category, "sort": sort, "limit": limit},
                )
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME,
                target="catalog-search-service",
                outcome="ok" if resp.status_code < 500 else "error",
            ).inc()
            if resp.status_code >= 500:
                raise HTTPException(status_code=502, detail="Catalog search upstream 5xx")
            return resp.json()
        except httpx.TimeoutException as exc:
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="catalog-search-service", outcome="timeout"
            ).inc()
            logger.error(
                "Timeout calling catalog-search-service /search",
                extra={
                    "telemetry": {
                        "event": "dependency_timeout",
                        "route": "/catalog/search",
                        "status": 504,
                        "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                        "error_type": "TimeoutException",
                    }
                },
            )
            raise HTTPException(status_code=504, detail="Catalog search timeout") from exc

    @app.get("/catalog/trending")
    async def trending_proxy(limit: int = Query(default=8, ge=1, le=20)) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                resp = await client.get(f"{catalog_search_url}/trending", params={"limit": limit})
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME,
                target="catalog-search-service",
                outcome="ok" if resp.status_code < 500 else "error",
            ).inc()
            if resp.status_code >= 500:
                raise HTTPException(status_code=502, detail="Catalog search trending 5xx")
            return resp.json()
        except httpx.TimeoutException as exc:
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="catalog-search-service", outcome="timeout"
            ).inc()
            raise HTTPException(status_code=504, detail="Catalog search trending timeout") from exc

    @app.get("/catalog/recommendations/{sku}")
    async def recommendations_proxy(
        sku: str, limit: int = Query(default=4, ge=1, le=12)
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                resp = await client.get(
                    f"{catalog_search_url}/recommendations/{sku}", params={"limit": limit}
                )
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME,
                target="catalog-search-service",
                outcome="ok" if resp.status_code < 500 else "error",
            ).inc()
            if resp.status_code >= 500:
                raise HTTPException(status_code=502, detail="Recommendations 5xx")
            if resp.status_code == 404:
                raise HTTPException(status_code=404, detail=f"SKU {sku} not found")
            return resp.json()
        except httpx.TimeoutException as exc:
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="catalog-search-service", outcome="timeout"
            ).inc()
            raise HTTPException(status_code=504, detail="Recommendations timeout") from exc

    @app.get("/carts")
    async def carts_proxy(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                resp = await client.get(f"{cart_url}/carts", params={"limit": limit})
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME,
                target="cart-service",
                outcome="ok" if resp.status_code < 500 else "error",
            ).inc()
            if resp.status_code >= 500:
                raise HTTPException(status_code=502, detail="Cart service upstream 5xx")
            return resp.json()
        except httpx.TimeoutException as exc:
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="cart-service", outcome="timeout"
            ).inc()
            raise HTTPException(status_code=504, detail="Cart service timeout") from exc

    @app.post("/shipping/rates")
    async def shipping_rates_proxy(req: ShippingRateInput) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                resp = await client.post(f"{shipping_url}/rates", json=req.model_dump())
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME,
                target="shipping-service",
                outcome="ok" if resp.status_code < 500 else "error",
            ).inc()
            if resp.status_code >= 500:
                raise HTTPException(status_code=502, detail="Shipping rate upstream 5xx")
            return resp.json()
        except httpx.TimeoutException as exc:
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="shipping-service", outcome="timeout"
            ).inc()
            raise HTTPException(status_code=504, detail="Shipping rate timeout") from exc

    @app.get("/shipments")
    async def shipments_proxy(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                resp = await client.get(f"{shipping_url}/shipments", params={"limit": limit})
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME,
                target="shipping-service",
                outcome="ok" if resp.status_code < 500 else "error",
            ).inc()
            if resp.status_code >= 500:
                raise HTTPException(status_code=502, detail="Shipping upstream 5xx")
            return resp.json()
        except httpx.TimeoutException as exc:
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="shipping-service", outcome="timeout"
            ).inc()
            raise HTTPException(status_code=504, detail="Shipping service timeout") from exc

    @app.get("/shipments/{tracking_number}")
    async def track_shipment_proxy(tracking_number: str) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                resp = await client.get(f"{shipping_url}/track/{tracking_number}")
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME,
                target="shipping-service",
                outcome="ok" if resp.status_code < 500 else "error",
            ).inc()
            if resp.status_code == 404:
                raise HTTPException(status_code=404, detail="Tracking number not found")
            if resp.status_code >= 500:
                raise HTTPException(status_code=502, detail="Shipping tracking 5xx")
            return resp.json()
        except httpx.TimeoutException as exc:
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="shipping-service", outcome="timeout"
            ).inc()
            raise HTTPException(status_code=504, detail="Shipping tracking timeout") from exc

    @app.get("/notifications")
    async def notifications_proxy(
        limit: int = Query(default=30, ge=1, le=100),
        channel: str = Query(default=""),
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                resp = await client.get(
                    f"{notifications_url}/notifications",
                    params={"limit": limit, "channel": channel},
                )
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME,
                target="notifications-service",
                outcome="ok" if resp.status_code < 500 else "error",
            ).inc()
            if resp.status_code >= 500:
                raise HTTPException(status_code=502, detail="Notifications upstream 5xx")
            return resp.json()
        except httpx.TimeoutException as exc:
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="notifications-service", outcome="timeout"
            ).inc()
            raise HTTPException(status_code=504, detail="Notifications service timeout") from exc

    @app.post("/checkout")
    async def checkout(req: CheckoutRequest) -> dict[str, Any]:
        latency_fault = fault_state.get_fault("latency")
        if latency_fault:
            await asyncio.sleep(float(latency_fault.params.get("delay_seconds", 1.5)))

        customer = CUSTOMER_BY_ID.get(req.customer_id or "") or random.choice(SEED_CUSTOMERS)
        region = (req.region or customer["region"]).upper()
        pay_method = req.payment_method or customer["default_payment_method"]

        lines = req.items or [OrderLineInput(sku=req.sku, quantity=req.quantity)]
        resolved_items: list[dict[str, Any]] = []
        subtotal_cents = 0
        total_weight_grams = 0
        for line in lines:
            prod = CATALOG_BY_SKU.get(line.sku)
            unit_price = (
                req.amount_cents
                if (len(lines) == 1 and req.amount_cents is not None and not req.items)
                else (prod["price_cents"] if prod else 2499)
            )
            subtotal_cents += unit_price * line.quantity
            total_weight_grams += (int(prod["weight_grams"]) if prod else 350) * line.quantity
            resolved_items.append(
                {
                    "sku": line.sku,
                    "name": prod["name"] if prod else line.sku,
                    "quantity": line.quantity,
                    "unit_price_cents": unit_price,
                }
            )
        weight_kg = round(max(0.2, total_weight_grams / 1000.0), 2)

        order_seq["n"] += 1
        order_id = f"ORD-{order_seq['n']}"
        idem_key = req.idempotency_key or f"idem_{order_id}_{uuid.uuid4().hex[:8]}"

        async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
            # 1. Price cart via cart-service (graceful fallback if unconfigured in isolated test)
            totals = calculate_order_totals(
                subtotal_cents=subtotal_cents,
                region=region,
                promo_code=req.promo_code,
            )
            try:
                cart_resp = await client.post(
                    f"{cart_url}/carts/price",
                    json={
                        "items": [
                            {
                                "sku": it["sku"],
                                "quantity": it["quantity"],
                                "unit_price_cents": it["unit_price_cents"],
                            }
                            for it in resolved_items
                        ],
                        "promo_code": req.promo_code,
                        "region": region,
                        "shipping_fee_override_cents": req.shipping_fee_override_cents,
                    },
                )
                cart_outcome = "ok" if cart_resp.status_code < 500 else "error"
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="cart-service", outcome=cart_outcome
                ).inc()
                if cart_resp.status_code >= 500:
                    raise HTTPException(status_code=502, detail="Cart pricing upstream 5xx")
                cart_data = cart_resp.json()
                for k in (
                    "subtotal_cents",
                    "discount_cents",
                    "tax_cents",
                    "shipping_cents",
                    "total_cents",
                    "applied_promo",
                ):
                    if k in cart_data:
                        totals[k] = cart_data[k]
                weight_kg = float(cart_data.get("weight_kg", weight_kg))
            except httpx.ConnectError:
                pass
            except httpx.TimeoutException as exc:
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="cart-service", outcome="timeout"
                ).inc()
                logger.error(
                    "Timeout waiting on cart-service /carts/price",
                    extra={
                        "telemetry": {
                            "event": "dependency_timeout",
                            "route": "/checkout",
                            "status": 504,
                            "error_type": "TimeoutException",
                        }
                    },
                )
                raise HTTPException(status_code=504, detail="Cart service timed out") from exc

            # Preserve exact legacy amount_cents when caller passed it explicitly with 1 item
            charge_amount_cents = (
                req.amount_cents
                if (
                    len(lines) == 1
                    and req.amount_cents is not None
                    and not req.items
                    and not req.promo_code
                )
                else totals["total_cents"]
            )

            # 2. Reserve inventory
            inv_start = time.perf_counter()
            try:
                inv_resp = await client.post(
                    f"{inventory_url}/reserve",
                    json={
                        "sku": lines[0].sku,
                        "quantity": lines[0].quantity,
                        "items": [
                            {"sku": it["sku"], "quantity": it["quantity"]} for it in resolved_items
                        ],
                        "region": region,
                        "order_id": order_id,
                    },
                )
                inv_outcome = "ok" if inv_resp.status_code < 500 else "error"
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="inventory-service", outcome=inv_outcome
                ).inc()
                if inv_resp.status_code >= 500:
                    raise HTTPException(status_code=502, detail="Inventory reservation failed")
                inv_data = inv_resp.json()
            except httpx.TimeoutException as exc:
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="inventory-service", outcome="timeout"
                ).inc()
                logger.error(
                    "Circuit timeout waiting on inventory-service",
                    extra={
                        "telemetry": {
                            "event": "dependency_timeout",
                            "route": "/checkout",
                            "status": 504,
                            "duration_ms": round((time.perf_counter() - inv_start) * 1000.0, 2),
                            "error_type": "TimeoutException",
                        }
                    },
                )
                raise HTTPException(status_code=504, detail="Inventory service timed out") from exc

            reservation_id = str(inv_data.get("reservation_id") or "")

            # 3. Charge payment (compensate inventory on upstream failure/timeout)
            pay_start = time.perf_counter()
            try:
                pay_resp = await client.post(
                    f"{payments_url}/charge",
                    json={
                        "sku": lines[0].sku,
                        "amount_cents": charge_amount_cents,
                        "order_id": order_id,
                        "customer_id": customer["id"],
                        "payment_method": pay_method,
                        "region": region,
                        "idempotency_key": idem_key,
                    },
                )
                pay_outcome = "ok" if pay_resp.status_code < 500 else "error"
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="payments-service", outcome=pay_outcome
                ).inc()
                if pay_resp.status_code >= 500:
                    await _release_inventory_best_effort(reservation_id)
                    logger.error(
                        "payments-service returned %s on /charge",
                        pay_resp.status_code,
                        extra={
                            "telemetry": {
                                "event": "dependency_error",
                                "route": "/checkout",
                                "status": 502,
                                "duration_ms": round((time.perf_counter() - pay_start) * 1000.0, 2),
                                "error_type": "Upstream5xx",
                            }
                        },
                    )
                    raise HTTPException(status_code=502, detail="Payments upstream 5xx")
                pay_data = pay_resp.json()
            except httpx.TimeoutException as exc:
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="payments-service", outcome="timeout"
                ).inc()
                await _release_inventory_best_effort(reservation_id)
                logger.error(
                    "Circuit breaker timeout waiting on payments-service",
                    extra={
                        "telemetry": {
                            "event": "dependency_timeout",
                            "route": "/checkout",
                            "status": 504,
                            "duration_ms": round((time.perf_counter() - pay_start) * 1000.0, 2),
                            "error_type": "TimeoutException",
                        }
                    },
                )
                raise HTTPException(status_code=504, detail="Payments service timed out") from exc

            # 4. Create shipping label via shipping-service
            warehouse = str(inv_data.get("warehouse") or region_to_warehouse(region))
            tracking_number = f"TRK-{850000 + order_seq['n']}"
            shipment_data: dict[str, Any] = {}
            try:
                shp_resp = await client.post(
                    f"{shipping_url}/shipments",
                    json={
                        "order_id": order_id,
                        "customer_name": customer["name"],
                        "destination_region": region,
                        "warehouse": warehouse,
                        "carrier": req.carrier,
                        "service_level": req.service_level,
                        "weight_kg": weight_kg,
                    },
                )
                shp_outcome = "ok" if shp_resp.status_code < 500 else "error"
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="shipping-service", outcome=shp_outcome
                ).inc()
                if shp_resp.status_code >= 500:
                    raise HTTPException(status_code=502, detail="Shipping label upstream 5xx")
                shipment_data = shp_resp.json()
                tracking_number = str(shipment_data.get("tracking_number") or tracking_number)
            except httpx.ConnectError:
                pass
            except httpx.TimeoutException as exc:
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="shipping-service", outcome="timeout"
                ).inc()
                logger.error(
                    "Timeout waiting on shipping-service /shipments",
                    extra={
                        "telemetry": {
                            "event": "dependency_timeout",
                            "route": "/checkout",
                            "status": 504,
                            "error_type": "TimeoutException",
                        }
                    },
                )
                raise HTTPException(status_code=504, detail="Shipping service timed out") from exc

            # 5. Dispatch transactional confirmation via notifications-service
            notification_data: dict[str, Any] = {}
            try:
                ntf_resp = await client.post(
                    f"{notifications_url}/send",
                    json={
                        "channel": "email",
                        "template": "order_confirmation",
                        "recipient": customer["email"],
                        "order_id": order_id,
                        "subject": f"Order Confirmation · {order_id}",
                        "preview": (
                            f"Confirmed {len(resolved_items)} item(s) · Tracking {tracking_number}"
                        ),
                    },
                )
                ntf_outcome = "ok" if ntf_resp.status_code < 500 else "error"
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="notifications-service", outcome=ntf_outcome
                ).inc()
                if ntf_resp.status_code >= 500:
                    raise HTTPException(status_code=502, detail="Notifications upstream 5xx")
                notification_data = ntf_resp.json()
            except httpx.ConnectError:
                pass
            except httpx.TimeoutException as exc:
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="notifications-service", outcome="timeout"
                ).inc()
                logger.error(
                    "Timeout waiting on notifications-service /send",
                    extra={
                        "telemetry": {
                            "event": "dependency_timeout",
                            "route": "/checkout",
                            "status": 504,
                            "error_type": "TimeoutException",
                        }
                    },
                )
                raise HTTPException(
                    status_code=504, detail="Notifications service timed out"
                ) from exc

        order_record = {
            "order_id": order_id,
            "customer_id": customer["id"],
            "customer_name": customer["name"],
            "customer_tier": customer["tier"],
            "region": region,
            "warehouse": warehouse,
            "payment_method": pay_method,
            "gateway": pay_data.get("gateway", "stripe_us"),
            "fraud_score": pay_data.get("fraud_score", 4),
            "carrier": shipment_data.get("carrier", req.carrier or "FedEx"),
            "service_level": shipment_data.get("service_level", req.service_level or "2-Day Air"),
            "items": resolved_items,
            **totals,
            "total_cents": charge_amount_cents,
            "status": "confirmed",
            "tracking_number": tracking_number,
            "reservation_id": reservation_id,
            "charge_id": pay_data.get("charge_id"),
            "created_at": datetime.now(UTC).isoformat(),
        }
        orders.append(order_record)
        orders_by_id[order_id] = order_record

        return {
            "status": "completed",
            "sku": lines[0].sku,
            "quantity": sum(it["quantity"] for it in resolved_items),
            "inventory": inv_data,
            "payment": pay_data,
            "shipment": shipment_data,
            "notification": notification_data,
            "order": order_record,
        }

    @app.get("/orders")
    async def list_orders(
        limit: int = Query(default=30, ge=1, le=100),
        status: str = Query(default=""),
        customer_id: str = Query(default=""),
    ) -> dict[str, Any]:
        items = list(reversed(orders))
        if status:
            items = [o for o in items if o["status"] == status]
        if customer_id:
            items = [o for o in items if o["customer_id"] == customer_id]
        return {"orders": items[:limit], "total": len(items), "version": fault_state.version}

    @app.get("/orders/{order_id}")
    async def get_order(order_id: str) -> dict[str, Any]:
        ord_rec = orders_by_id.get(order_id)
        if ord_rec is None:
            raise HTTPException(status_code=404, detail=f"Order {order_id} not found")
        return ord_rec

    @app.post("/orders/{order_id}/refund")
    async def refund_order(order_id: str) -> dict[str, Any]:
        ord_rec = orders_by_id.get(order_id)
        if ord_rec is None:
            raise HTTPException(status_code=404, detail=f"Order {order_id} not found")
        if ord_rec["status"] == "refunded":
            return {"order": ord_rec, "status": "already_refunded"}

        async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
            if ord_rec.get("charge_id"):
                try:
                    await client.post(
                        f"{payments_url}/refunds",
                        json={"charge_id": ord_rec["charge_id"], "reason": "operator_or_customer"},
                    )
                except Exception:
                    pass
            if ord_rec.get("reservation_id"):
                await _release_inventory_best_effort(str(ord_rec["reservation_id"]))
            try:
                cust = CUSTOMER_BY_ID.get(str(ord_rec.get("customer_id", "")))
                await client.post(
                    f"{notifications_url}/send",
                    json={
                        "channel": "email",
                        "template": "refund_processed",
                        "recipient": cust["email"] if cust else "customer@example.com",
                        "order_id": order_id,
                        "subject": f"Refund Processed · {order_id}",
                        "preview": (
                            f"Refunded ${ord_rec['total_cents'] / 100:.2f} "
                            f"to {ord_rec['payment_method']}"
                        ),
                    },
                )
            except Exception:
                pass

        ord_rec["status"] = "refunded"
        return {"order": ord_rec, "status": "refunded"}

    @app.get("/customers")
    async def list_customers() -> dict[str, Any]:
        return {"customers": SEED_CUSTOMERS, "total": len(SEED_CUSTOMERS)}

    @app.get("/promos")
    async def list_promos() -> dict[str, Any]:
        return {"promos": list(PROMO_CODES.values())}

    @app.get("/store/overview")
    async def store_overview() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
            wh_summary: dict[str, Any] = {}
            pay_stats: dict[str, Any] = {}
            search_stats: dict[str, Any] = {}
            cart_stats: dict[str, Any] = {}
            shipping_stats: dict[str, Any] = {}
            notifications_stats: dict[str, Any] = {}

            async def _get_json(url: str) -> dict[str, Any]:
                try:
                    r = await client.get(url)
                    return r.json() if r.status_code == 200 else {}
                except Exception:
                    return {}

            (
                wh_summary,
                pay_stats,
                search_stats,
                cart_stats,
                shipping_stats,
                notifications_stats,
            ) = await asyncio.gather(
                _get_json(f"{inventory_url}/warehouses/summary"),
                _get_json(f"{payments_url}/stats"),
                _get_json(f"{catalog_search_url}/stats"),
                _get_json(f"{cart_url}/stats"),
                _get_json(f"{shipping_url}/stats"),
                _get_json(f"{notifications_url}/stats"),
            )

        recent = list(reversed(orders))[:20]
        confirmed_n = sum(1 for o in orders if o["status"] == "confirmed")
        refunded_n = sum(1 for o in orders if o["status"] == "refunded")
        return {
            "orders_total": len(orders),
            "orders_confirmed": confirmed_n,
            "orders_refunded": refunded_n,
            "recent_orders": recent,
            "inventory": wh_summary,
            "payments": pay_stats,
            "search": search_stats,
            "carts": cart_stats,
            "shipping": shipping_stats,
            "notifications": notifications_stats,
            "customers_count": len(SEED_CUSTOMERS),
            "promos_count": len([p for p in PROMO_CODES.values() if p["active"]]),
            "version": fault_state.version,
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_checkout_app()
