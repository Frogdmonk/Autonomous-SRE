"""Unit tests for typed Prometheus, Loki, and Tempo telemetry adapters."""

from __future__ import annotations

import json

import httpx
import pytest

from integrations.loki.client import LokiClient
from integrations.prometheus.client import PrometheusClient
from integrations.telemetry_types import (
    TelemetryQueryRejected,
    TelemetryTimeout,
)
from integrations.tempo.client import TempoClient


@pytest.mark.asyncio
async def test_prometheus_client_queries_and_validation() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        q = request.url.params.get("query", "")
        if "app_info" in q:
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "result": [
                            {
                                "metric": {"service": "payments-service", "version": "v1.4.2"},
                                "value": [1700000000, "1"],
                            }
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {"result": [{"metric": {}, "value": [1700000000, "0.42"]}]},
            },
        )

    client = PrometheusClient("http://prom.test", transport=httpx.MockTransport(handler))
    res = await client.error_rate("payments-service", "5m")
    assert res.source == "metrics"
    assert res.numeric_summary["error_pct"] == 42.0

    status = await client.service_status("payments-service", "5m")
    assert status.numeric_summary["version"] == "v1.4.2"

    with pytest.raises(TelemetryQueryRejected):
        await client.error_rate("unknown-svc", "5m")

    with pytest.raises(TelemetryQueryRejected):
        await client.error_rate("payments-service", "24h")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_loki_client_patterns_and_caps() -> None:
    sample_line = json.dumps(
        {
            "event": "slow_query",
            "msg": "Slow query detected on sim_inventory\x00\x07",
            "version": "v1.4.0",
            "trace_id": "abc123",
        }
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "result": [
                        {
                            "stream": {"service": "inventory-service", "level": "warning"},
                            "values": [["1700000000000000000", sample_line]],
                        }
                    ]
                },
            },
        )

    client = LokiClient("http://loki.test", transport=httpx.MockTransport(handler))
    logs = await client.top_error_logs("inventory-service", "5m", limit=10)
    assert logs.numeric_summary["error_warning_count"] == 1
    assert "\x00" not in logs.sample[0]["msg"]

    patterns = await client.log_pattern_counts("inventory-service", "5m")
    assert patterns.numeric_summary["slow_query"] == 1

    with pytest.raises(TelemetryQueryRejected):
        await client.top_error_logs("inventory-service", "5m", limit=500)


@pytest.mark.asyncio
async def test_tempo_client_slow_traces_and_timeout() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "traces": [
                    {
                        "traceID": "deadbeef01",
                        "rootServiceName": "inventory-service",
                        "rootTraceName": "POST /reserve",
                        "durationMs": 1620,
                    }
                ]
            },
        )

    client = TempoClient("http://tempo.test", transport=httpx.MockTransport(handler))
    res = await client.slow_traces("inventory-service", "5m", min_ms=500)
    assert res.numeric_summary["slow_trace_count"] == 1
    assert res.numeric_summary["max_duration_ms"] == 1620

    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    tclient = TempoClient(
        "http://tempo.test", max_retries=0, transport=httpx.MockTransport(timeout_handler)
    )
    with pytest.raises(TelemetryTimeout):
        await tclient.slow_traces("inventory-service", "5m")
