"""Unit tests for query-template tool validation and Prometheus alert detector."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from agents.investigator.tools import TelemetryToolRegistry, ToolExecutionError
from apps.api.detector import IncidentDetector
from apps.api.models import AuditLogRow, Base, Incident
from integrations.loki.client import LokiClient
from integrations.prometheus.client import PrometheusClient
from integrations.tempo.client import TempoClient


def _make_registry() -> TelemetryToolRegistry:
    def prom_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": "success", "data": {"result": [{"metric": {}, "value": [1, "0.25"]}]}},
        )

    def loki_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "success", "data": {"result": []}})

    def tempo_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"traces": []})

    return TelemetryToolRegistry(
        prometheus=PrometheusClient(
            "http://prom.test", transport=httpx.MockTransport(prom_handler)
        ),
        loki=LokiClient("http://loki.test", transport=httpx.MockTransport(loki_handler)),
        tempo=TempoClient("http://tempo.test", transport=httpx.MockTransport(tempo_handler)),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "params", "expected_code"),
    [
        ("run_raw_promql", {"query": "up"}, "UNKNOWN_TOOL"),
        ("error_rate", {"service": "not-a-service", "window": "5m"}, "INVALID_TOOL_ARGS"),
        ("error_rate", {"service": "checkout-api", "window": "2h"}, "INVALID_TOOL_ARGS"),
        (
            "top_error_logs",
            {"service": "checkout-api", "window": "5m", "limit": 500},
            "INVALID_TOOL_ARGS",
        ),
        (
            "error_rate",
            {"service": "checkout-api", "window": "5m", "extra_field": 1},
            "INVALID_TOOL_ARGS",
        ),
    ],
)
async def test_tool_registry_rejects_invalid_calls(
    tool_name: str, params: dict[str, object], expected_code: str
) -> None:
    registry = _make_registry()
    with pytest.raises(ToolExecutionError) as exc_info:
        await registry.execute(tool_name, params, evidence_id="EV-0001")
    assert exc_info.value.code == expected_code


@pytest.mark.asyncio
async def test_detector_deduplicates_and_resolves_after_two_clear_polls() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)

    alert_state = {"firing": True}

    def prom_handler(_req: httpx.Request) -> httpx.Response:
        alerts = (
            [
                {
                    "state": "firing",
                    "labels": {
                        "alertname": "HighLatencyP95",
                        "service": "inventory-service",
                        "severity": "warning",
                    },
                    "annotations": {"summary": "High p95 latency on inventory-service"},
                }
            ]
            if alert_state["firing"]
            else []
        )
        return httpx.Response(200, json={"status": "success", "data": {"alerts": alerts}})

    prom = PrometheusClient("http://prom.test", transport=httpx.MockTransport(prom_handler))
    detector = IncidentDetector(prom, clear_threshold=2)

    with SessionLocal() as db:
        s1 = await detector.poll_once(db)
        s2 = await detector.poll_once(db)
        assert s1["opened"] == 1
        assert s2["opened"] == 0
        incidents = list(db.execute(select(Incident)).scalars())
        assert len(incidents) == 1
        assert incidents[0].status == "open"

        # 1st clear poll: still open
        alert_state["firing"] = False
        s3 = await detector.poll_once(db)
        assert s3["resolved"] == 0
        db.refresh(incidents[0])
        assert incidents[0].status == "open"

        # 2nd clear poll: resolved + audit entry written
        s4 = await detector.poll_once(db)
        assert s4["resolved"] == 1
        db.refresh(incidents[0])
        assert incidents[0].status == "resolved"
        events = [r.event for r in db.execute(select(AuditLogRow)).scalars()]
        assert "incident.opened" in events
        assert "incident.resolved" in events
