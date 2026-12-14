"""Proxy endpoints exposing live e-commerce storefront data from simulated microservices."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Query, Request

from apps.api.errors import ApiError

router = APIRouter(prefix="/store", tags=["store"])


def _checkout_base(request: Request) -> str:
    cfg = request.app.state.settings
    return str(getattr(cfg, "checkout_api_url", "http://127.0.0.1:8101")).rstrip("/")


async def _proxy_get(url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=6.0, trust_env=False) as client:
            resp = await client.get(url, params=params)
        if resp.status_code >= 400:
            raise ApiError(
                "STORE_UPSTREAM_ERROR",
                f"checkout-api returned HTTP {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
            )
        return resp.json()
    except ApiError:
        raise
    except Exception as exc:
        raise ApiError("STORE_UNREACHABLE", str(exc), status_code=502) from exc


async def _proxy_post(url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=8.0, trust_env=False) as client:
            resp = await client.post(url, json=payload)
        if resp.status_code >= 400:
            raise ApiError(
                "STORE_UPSTREAM_ERROR",
                f"checkout-api returned HTTP {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
            )
        return resp.json()
    except ApiError:
        raise
    except Exception as exc:
        raise ApiError("STORE_UNREACHABLE", str(exc), status_code=502) from exc


@router.get("/overview")
async def get_store_overview(request: Request) -> dict[str, Any]:
    return await _proxy_get(f"{_checkout_base(request)}/store/overview")


@router.get("/catalog")
async def get_store_catalog(
    request: Request,
    q: str = Query(default=""),
    category: str = Query(default=""),
    sort: str = Query(default="relevance"),
    limit: int = Query(default=60, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    return await _proxy_get(
        f"{_checkout_base(request)}/catalog",
        params={"q": q, "category": category, "sort": sort, "limit": limit, "offset": offset},
    )


@router.get("/trending")
async def get_store_trending(
    request: Request,
    limit: int = Query(default=8, ge=1, le=20),
) -> dict[str, Any]:
    return await _proxy_get(
        f"{_checkout_base(request)}/catalog/trending",
        params={"limit": limit},
    )


@router.get("/recommendations/{sku}")
async def get_store_recommendations(
    sku: str,
    request: Request,
    limit: int = Query(default=4, ge=1, le=12),
) -> dict[str, Any]:
    return await _proxy_get(
        f"{_checkout_base(request)}/catalog/recommendations/{sku}",
        params={"limit": limit},
    )


@router.get("/carts")
async def get_store_carts(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    return await _proxy_get(f"{_checkout_base(request)}/carts", params={"limit": limit})


@router.post("/shipping/rates")
async def post_store_shipping_rates(request: Request) -> dict[str, Any]:
    body = await request.json()
    return await _proxy_post(f"{_checkout_base(request)}/shipping/rates", payload=body)


@router.get("/shipments")
async def get_store_shipments(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    return await _proxy_get(f"{_checkout_base(request)}/shipments", params={"limit": limit})


@router.get("/notifications")
async def get_store_notifications(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
    channel: str = Query(default=""),
) -> dict[str, Any]:
    return await _proxy_get(
        f"{_checkout_base(request)}/notifications",
        params={"limit": limit, "channel": channel},
    )


@router.get("/orders")
async def get_store_orders(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    return await _proxy_get(f"{_checkout_base(request)}/orders", params={"limit": limit})


@router.get("/customers")
async def get_store_customers(request: Request) -> dict[str, Any]:
    return await _proxy_get(f"{_checkout_base(request)}/customers")


@router.get("/promos")
async def get_store_promos(request: Request) -> dict[str, Any]:
    return await _proxy_get(f"{_checkout_base(request)}/promos")


@router.post("/checkout")
async def post_store_checkout(request: Request) -> dict[str, Any]:
    body = await request.json()
    return await _proxy_post(f"{_checkout_base(request)}/checkout", payload=body)


@router.post("/orders/{order_id}/refund")
async def post_store_refund(order_id: str, request: Request) -> dict[str, Any]:
    return await _proxy_post(f"{_checkout_base(request)}/orders/{order_id}/refund")
