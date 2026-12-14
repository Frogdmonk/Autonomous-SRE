"""Simulated catalog-search-service (full-text search, autocomplete, recommendations & trending)."""

from __future__ import annotations

import asyncio
import random
import time
from collections import Counter as PyCounter
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from opentelemetry import trace
from prometheus_client import Counter

from simulations.services.common.ecom_data import CATALOG_BY_SKU, CATALOG_PRODUCTS
from simulations.services.common.fault_state import FaultState, create_internal_router
from simulations.services.common.telemetry import (
    ServiceMetrics,
    attach_telemetry,
    configure_service_logging,
    configure_tracing,
)

SERVICE_NAME = "catalog-search-service"
tracer = trace.get_tracer(__name__)


async def _apply_faults(
    fault_state: FaultState,
    metrics: ServiceMetrics,
    logger: Any,
    *,
    route: str,
    start: float,
    db_span_name: str,
) -> None:
    hang_fault = fault_state.get_fault("hang")
    if hang_fault:
        delay = float(hang_fault.params.get("delay_seconds", 8.0))
        logger.warning(
            "catalog-search-service handler stalled",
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
            "Search index query crashed in catalog-search-service version=%s",
            fault_state.version,
            extra={
                "telemetry": {
                    "event": "search_exception",
                    "route": route,
                    "status": 500,
                    "duration_ms": round((time.perf_counter() - start) * 1000.0, 2),
                    "error_type": "RuntimeError",
                }
            },
        )
        raise HTTPException(
            status_code=500,
            detail=f"Catalog search exception in {fault_state.version}",
        )

    db_fault = fault_state.get_fault("db_down")
    if db_fault:
        metrics.db_pool_in_use.labels(service=SERVICE_NAME).set(10)
        metrics.db_errors_total.labels(service=SERVICE_NAME, type="connection").inc()
        with tracer.start_as_current_span(db_span_name) as span:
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
        with tracer.start_as_current_span(db_span_name) as span:
            span.set_attribute("db.system", "postgresql")
            span.set_attribute("db.slow_query", True)
            await asyncio.sleep(delay)


def _score_product(prod: dict[str, Any], q_lower: str) -> int:
    if not q_lower:
        return 10
    score = 0
    sku_l = prod["sku"].lower()
    name_l = prod["name"].lower()
    brand_l = prod["brand"].lower()
    cat_l = prod["category"].lower()
    tags_l = [t.lower() for t in prod.get("tags", [])]

    if q_lower == sku_l:
        score += 100
    elif q_lower in sku_l:
        score += 45
    if name_l.startswith(q_lower):
        score += 60
    elif q_lower in name_l:
        score += 35
    if q_lower in brand_l:
        score += 25
    if q_lower in cat_l:
        score += 20
    if any(q_lower in t for t in tags_l):
        score += 18
    return score


def create_catalog_search_app() -> FastAPI:
    fault_state = FaultState(service_name=SERVICE_NAME)
    metrics = ServiceMetrics(service_name=SERVICE_NAME)
    search_queries_counter = Counter(
        "catalog_search_queries_total",
        "Total catalog search queries executed",
        labelnames=["service", "has_results"],
        registry=metrics.registry,
    )
    logger = configure_service_logging(SERVICE_NAME, fault_state)

    query_counts: PyCounter[str] = PyCounter(
        {
            "earbuds": 142,
            "keyboard": 118,
            "coffee": 96,
            "merino": 84,
            "charger": 73,
            "yoga": 61,
            "serum": 58,
            "sre": 49,
        }
    )
    product_views: PyCounter[str] = PyCounter(
        {p["sku"]: 120 + ((idx * 41) % 390) for idx, p in enumerate(CATALOG_PRODUCTS)}
    )
    analytics = {
        "total_queries": sum(query_counts.values()),
        "zero_result_queries": 9,
        "cache_hits": 492,
    }

    app = FastAPI(title="catalog-search-service (simulated)")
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

    @app.get("/search")
    async def search_catalog(
        q: str = Query(default=""),
        category: str = Query(default=""),
        sort: str = Query(default="relevance"),
        in_stock_only: bool = Query(default=False),
        limit: int = Query(default=24, ge=1, le=100),
    ) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(
            fault_state,
            metrics,
            logger,
            route="/search",
            start=start,
            db_span_name="search.query_catalog",
        )

        q_clean = q.strip().lower()
        cat_clean = category.strip().lower()
        scored: list[tuple[int, dict[str, Any]]] = []
        facets: PyCounter[str] = PyCounter()

        for prod in CATALOG_PRODUCTS:
            total_stock = sum(int(v) for v in prod.get("warehouses", {}).values())
            if in_stock_only and total_stock <= 0:
                continue
            relevance = _score_product(prod, q_clean)
            if q_clean and relevance == 0:
                continue
            facets[prod["category"]] += 1
            if cat_clean and prod["category"].lower() != cat_clean:
                continue
            scored.append(
                (
                    relevance,
                    {
                        **prod,
                        "total_available": total_stock,
                        "views": product_views[prod["sku"]],
                        "relevance_score": relevance,
                    },
                )
            )

        if sort == "price_asc":
            scored.sort(key=lambda x: x[1]["price_cents"])
        elif sort == "price_desc":
            scored.sort(key=lambda x: x[1]["price_cents"], reverse=True)
        elif sort == "rating":
            scored.sort(key=lambda x: (x[1]["rating"], x[1]["review_count"]), reverse=True)
        else:
            scored.sort(key=lambda x: (x[0], x[1]["rating"], x[1]["views"]), reverse=True)

        items = [x[1] for x in scored[:limit]]
        analytics["total_queries"] += 1
        if q_clean:
            query_counts[q_clean] += 1
        if not items:
            analytics["zero_result_queries"] += 1
        else:
            analytics["cache_hits"] += 1

        search_queries_counter.labels(
            service=SERVICE_NAME, has_results="true" if items else "false"
        ).inc()

        return {
            "query": q,
            "category": category,
            "sort": sort,
            "total": len(scored),
            "items": items,
            "facets": dict(facets.most_common()),
            "version": fault_state.version,
        }

    @app.get("/autocomplete")
    async def autocomplete(q: str = Query(default="", min_length=1)) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(
            fault_state,
            metrics,
            logger,
            route="/autocomplete",
            start=start,
            db_span_name="search.autocomplete",
        )
        ql = q.strip().lower()
        suggestions: list[dict[str, str]] = []
        seen: set[str] = set()
        for prod in CATALOG_PRODUCTS:
            if (
                ql in prod["name"].lower()
                or ql in prod["brand"].lower()
                or ql in prod["sku"].lower()
            ):
                label = prod["name"]
                if label not in seen:
                    seen.add(label)
                    suggestions.append(
                        {"sku": prod["sku"], "label": label, "category": prod["category"]}
                    )
            if len(suggestions) >= 8:
                break
        return {"query": q, "suggestions": suggestions, "version": fault_state.version}

    @app.get("/recommendations/{sku}")
    async def recommendations(
        sku: str,
        limit: int = Query(default=4, ge=1, le=12),
    ) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(
            fault_state,
            metrics,
            logger,
            route="/recommendations",
            start=start,
            db_span_name="search.recommendations",
        )
        anchor = CATALOG_BY_SKU.get(sku)
        if anchor is None:
            raise HTTPException(status_code=404, detail=f"Unknown SKU {sku}")

        product_views[sku] += 1
        candidates = [
            p
            for p in CATALOG_PRODUCTS
            if p["sku"] != sku
            and (p["category"] == anchor["category"] or p["brand"] == anchor["brand"])
        ]
        candidates.sort(key=lambda p: (p["rating"], p["review_count"]), reverse=True)
        return {
            "anchor_sku": sku,
            "category": anchor["category"],
            "recommendations": candidates[:limit],
            "version": fault_state.version,
        }

    @app.get("/trending")
    async def trending(limit: int = Query(default=8, ge=1, le=20)) -> dict[str, Any]:
        start = time.perf_counter()
        await _apply_faults(
            fault_state,
            metrics,
            logger,
            route="/trending",
            start=start,
            db_span_name="search.trending",
        )
        ranked = sorted(
            CATALOG_PRODUCTS,
            key=lambda p: (product_views[p["sku"]], p["rating"]),
            reverse=True,
        )[:limit]
        return {
            "items": [
                {
                    **p,
                    "views": product_views[p["sku"]],
                    "total_available": sum(int(v) for v in p.get("warehouses", {}).values()),
                }
                for p in ranked
            ],
            "version": fault_state.version,
        }

    @app.get("/stats")
    async def search_stats() -> dict[str, Any]:
        tot = analytics["total_queries"]
        zero_pct = round((analytics["zero_result_queries"] / tot) * 100.0, 2) if tot else 0.0
        cache_hit_pct = round(min(99.5, (analytics["cache_hits"] / max(1, tot)) * 100.0), 1)
        return {
            "indexed_products": len(CATALOG_PRODUCTS),
            "categories": sorted({p["category"] for p in CATALOG_PRODUCTS}),
            "total_queries": tot,
            "zero_result_queries": analytics["zero_result_queries"],
            "zero_result_rate_pct": zero_pct,
            "cache_hit_rate_pct": cache_hit_pct,
            "top_queries": [
                {"term": term, "count": cnt} for term, cnt in query_counts.most_common(6)
            ],
            "version": fault_state.version,
        }

    app.state.fault_state = fault_state
    app.state.metrics = metrics
    return app


app = create_catalog_search_app()
