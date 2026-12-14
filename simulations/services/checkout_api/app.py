"""Simulated checkout-api microservice (entry service calling payments and inventory)."""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from simulations.services.common.fault_state import FaultState, create_internal_router
from simulations.services.common.telemetry import (
    ServiceMetrics,
    attach_telemetry,
    configure_service_logging,
    configure_tracing,
)

SERVICE_NAME = "checkout-api"


class CheckoutRequest(BaseModel):
    sku: str = "SKU-100"
    quantity: int = 1
    amount_cents: int = 2499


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
    dep_timeout = float(os.environ.get("DEPENDENCY_TIMEOUT_SECONDS", "2.5"))

    @app.get("/catalog")
    async def catalog(sku: str = "SKU-100") -> dict[str, Any]:
        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
                resp = await client.get(f"{inventory_url}/items/{sku}")
            outcome = "ok" if resp.status_code < 500 else "error"
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="inventory-service", outcome=outcome
            ).inc()
            if resp.status_code >= 500:
                raise HTTPException(status_code=502, detail="Inventory upstream error")
            return {"sku": sku, "inventory": resp.json()}
        except httpx.TimeoutException as exc:
            metrics.dependency_requests_total.labels(
                service=SERVICE_NAME, target="inventory-service", outcome="timeout"
            ).inc()
            logger.error(
                "Timeout calling inventory-service for catalog",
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
            raise HTTPException(status_code=504, detail="Inventory timeout") from exc

    @app.post("/checkout")
    async def checkout(req: CheckoutRequest) -> dict[str, Any]:
        latency_fault = fault_state.get_fault("latency")
        if latency_fault:
            await asyncio.sleep(float(latency_fault.params.get("delay_seconds", 1.5)))

        async with httpx.AsyncClient(timeout=dep_timeout, trust_env=False) as client:
            # 1. Reserve inventory
            inv_start = time.perf_counter()
            try:
                inv_resp = await client.post(
                    f"{inventory_url}/reserve",
                    json={"sku": req.sku, "quantity": req.quantity},
                )
                inv_outcome = "ok" if inv_resp.status_code < 500 else "error"
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="inventory-service", outcome=inv_outcome
                ).inc()
                if inv_resp.status_code >= 500:
                    raise HTTPException(status_code=502, detail="Inventory reservation failed")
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

            # 2. Charge payment
            pay_start = time.perf_counter()
            try:
                pay_resp = await client.post(
                    f"{payments_url}/charge",
                    json={"sku": req.sku, "amount_cents": req.amount_cents},
                )
                pay_outcome = "ok" if pay_resp.status_code < 500 else "error"
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="payments-service", outcome=pay_outcome
                ).inc()
                if pay_resp.status_code >= 500:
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
            except httpx.TimeoutException as exc:
                metrics.dependency_requests_total.labels(
                    service=SERVICE_NAME, target="payments-service", outcome="timeout"
                ).inc()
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

        return {
            "status": "completed",
            "sku": req.sku,
            "quantity": req.quantity,
            "inventory": inv_resp.json(),
            "payment": pay_resp.json(),
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_checkout_app()
