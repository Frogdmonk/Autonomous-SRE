"""Live stack integration tests for Prometheus, Loki, and Tempo adapters."""

from __future__ import annotations

import os

import pytest

from integrations.loki.client import LokiClient
from integrations.prometheus.client import PrometheusClient
from integrations.tempo.client import TempoClient


@pytest.mark.requires_stack
@pytest.mark.asyncio
async def test_live_telemetry_adapters_return_valid_models() -> None:
    prom = PrometheusClient(os.environ.get("PROMETHEUS_URL", "http://127.0.0.1:9090"))
    loki = LokiClient(os.environ.get("LOKI_URL", "http://127.0.0.1:3100"))
    tempo = TempoClient(os.environ.get("TEMPO_URL", "http://127.0.0.1:3200"))

    p_res = await prom.request_rate("checkout-api", "5m")
    assert p_res.source == "metrics"

    l_res = await loki.log_pattern_counts("checkout-api", "5m")
    assert l_res.source == "logs"

    t_res = await tempo.slow_traces("checkout-api", "5m", min_ms=50)
    assert t_res.source == "traces"
