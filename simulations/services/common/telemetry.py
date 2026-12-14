"""Shared JSON logging, Prometheus metrics, and OpenTelemetry tracing for simulated services."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request, Response
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    ProcessCollector,
    generate_latest,
)
from prometheus_client.core import CounterMetricFamily

from simulations.services.common.fault_state import FaultState
from simulations.services.common.loki_handler import LokiPushHandler


class _WindowsProcessCpuCollector:
    """Expose process_cpu_seconds_total on Windows where /proc is unavailable."""

    def collect(self):
        c = CounterMetricFamily(
            "process_cpu_seconds_total",
            "Total user and system CPU time spent in seconds.",
            value=time.process_time(),
        )
        yield c


class ServiceMetrics:
    """Isolated Prometheus metric registry per simulated service instance."""

    def __init__(self, service_name: str, version: str = "v1.4.0") -> None:
        self.service_name = service_name
        self.registry = CollectorRegistry()
        if os.name == "nt":
            self.registry.register(_WindowsProcessCpuCollector())
        else:
            ProcessCollector(registry=self.registry)

        self.http_requests_total = Counter(
            "http_requests_total",
            "Total HTTP requests processed",
            labelnames=["service", "route", "method", "status"],
            registry=self.registry,
        )
        self.http_request_duration_seconds = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency in seconds",
            labelnames=["service", "route", "method"],
            buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0),
            registry=self.registry,
        )
        self.db_pool_in_use = Gauge(
            "db_pool_in_use",
            "Active DB connections in use",
            labelnames=["service"],
            registry=self.registry,
        )
        self.db_pool_size = Gauge(
            "db_pool_size",
            "Configured DB connection pool size",
            labelnames=["service"],
            registry=self.registry,
        )
        self.db_errors_total = Counter(
            "db_errors_total",
            "Total database errors",
            labelnames=["service", "type"],
            registry=self.registry,
        )
        self.dependency_requests_total = Counter(
            "dependency_requests_total",
            "Outbound dependency requests by outcome",
            labelnames=["service", "target", "outcome"],
            registry=self.registry,
        )
        self.app_info = Gauge(
            "app_info",
            "Application service and version metadata",
            labelnames=["service", "version"],
            registry=self.registry,
        )
        self.service_replicas = Gauge(
            "service_replicas",
            "Simulated replica count",
            labelnames=["service"],
            registry=self.registry,
        )
        self.service_restarts_total = Counter(
            "service_restarts_total",
            "Simulated service restart count",
            labelnames=["service"],
            registry=self.registry,
        )

        self._active_version = version
        self.app_info.labels(service=service_name, version=version).set(1)
        self.db_pool_size.labels(service=service_name).set(10)
        self.db_pool_in_use.labels(service=service_name).set(1)
        self.service_replicas.labels(service=service_name).set(2)

    def sync_fault_state(self, state: FaultState) -> None:
        if state.version != self._active_version:
            self.app_info.labels(service=self.service_name, version=self._active_version).set(0)
            self._active_version = state.version
        self.app_info.labels(service=self.service_name, version=state.version).set(1)
        self.service_replicas.labels(service=self.service_name).set(state.replicas)


class StructuredServiceFormatter(logging.Formatter):
    """Emits one JSON line per event with all Day 2 required telemetry fields."""

    def __init__(self, service_name: str, fault_state: FaultState) -> None:
        super().__init__()
        self.service_name = service_name
        self.fault_state = fault_state

    def format(self, record: logging.LogRecord) -> str:
        span = trace.get_current_span()
        ctx = span.get_span_context() if span else None
        trace_id = f"{ctx.trace_id:032x}" if ctx and ctx.trace_id else ""
        span_id = f"{ctx.span_id:016x}" if ctx and ctx.span_id else ""

        extra: dict[str, Any] = getattr(record, "telemetry", {}) or {}
        payload = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "version": self.fault_state.version,
            "event": extra.get("event", "app_log"),
            "msg": record.getMessage(),
            "trace_id": trace_id,
            "span_id": span_id,
            "route": extra.get("route", ""),
            "status": extra.get("status", 0),
            "duration_ms": extra.get("duration_ms", 0.0),
            "error_type": extra.get("error_type", ""),
        }
        if record.exc_info:
            payload["traceback"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_service_logging(service_name: str, fault_state: FaultState) -> logging.Logger:
    logger = logging.getLogger(f"sim.{service_name}")
    logger.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    logger.propagate = False

    formatter = StructuredServiceFormatter(service_name, fault_state)
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setFormatter(formatter)
    handlers: list[logging.Handler] = [stdout_handler]

    loki_push_url = os.environ.get("LOKI_PUSH_URL", "").strip()
    if loki_push_url:
        loki_handler = LokiPushHandler(push_url=loki_push_url, service_name=service_name)
        loki_handler.setFormatter(formatter)
        handlers.append(loki_handler)

    logger.handlers = handlers
    return logger


def configure_tracing(app: FastAPI, service_name: str, version: str = "v1.4.0") -> None:
    otlp_endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    resource = Resource.create({"service.name": service_name, "service.version": version})
    provider = TracerProvider(resource=resource)
    if otlp_endpoint:
        exporter = OTLPSpanExporter(endpoint=otlp_endpoint, insecure=True)
        provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
    try:
        HTTPXClientInstrumentor().instrument()
    except Exception:
        pass


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return str(path) if path else request.url.path


def attach_telemetry(
    app: FastAPI,
    *,
    service_name: str,
    fault_state: FaultState,
    metrics: ServiceMetrics,
    logger: logging.Logger,
) -> None:
    @app.middleware("http")
    async def telemetry_middleware(request: Request, call_next) -> Response:
        start = time.perf_counter()
        status_code = 500
        error_type = ""
        try:
            response: Response = await call_next(request)
            status_code = response.status_code
            return response
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            duration_s = time.perf_counter() - start
            route_tpl = _route_template(request)
            if route_tpl not in ("/metrics", "/health"):
                metrics.http_requests_total.labels(
                    service=service_name,
                    route=route_tpl,
                    method=request.method,
                    status=str(status_code),
                ).inc()
                metrics.http_request_duration_seconds.labels(
                    service=service_name,
                    route=route_tpl,
                    method=request.method,
                ).observe(duration_s)
                level = logging.ERROR if status_code >= 500 else logging.INFO
                logger.log(
                    level,
                    "%s %s -> %s (%.1fms)",
                    request.method,
                    route_tpl,
                    status_code,
                    duration_s * 1000.0,
                    extra={
                        "telemetry": {
                            "event": "http_request",
                            "route": route_tpl,
                            "status": status_code,
                            "duration_ms": round(duration_s * 1000.0, 2),
                            "error_type": error_type,
                        }
                    },
                )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": service_name, "version": fault_state.version}

    @app.get("/metrics")
    async def prometheus_metrics() -> Response:
        metrics.sync_fault_state(fault_state)
        return Response(content=generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)
