"""Unit tests for simulated services, FaultState expiry/auth, scenarios, and sim-controller."""

from __future__ import annotations

import json
import logging
import time

import httpx
from fastapi.testclient import TestClient

from simulations.controller.app import create_controller_app
from simulations.scenarios.loader import load_eval_scenarios, load_public_scenarios
from simulations.services.common.fault_state import FaultState
from simulations.services.common.telemetry import StructuredServiceFormatter
from simulations.services.inventory_service.app import create_inventory_app
from simulations.services.payments_service.app import create_payments_app


def test_fault_state_auto_expires() -> None:
    fs = FaultState("inventory-service")
    fs.set_fault("latency", {"delay_seconds": 1.0}, duration_seconds=1)
    assert fs.get_fault("latency") is not None
    # Force expiry timestamp into the past
    fs._faults["latency"].expires_at = time.monotonic() - 0.1
    assert fs.get_fault("latency") is None


def test_internal_fault_endpoint_requires_bearer_token() -> None:
    app = create_inventory_app()
    client = TestClient(app)

    unauth = client.post("/internal/fault", json={"kind": "latency", "duration_seconds": 10})
    assert unauth.status_code == 401

    bad = client.post(
        "/internal/fault",
        json={"kind": "latency", "duration_seconds": 10},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert bad.status_code == 401

    ok = client.post(
        "/internal/fault",
        json={"kind": "latency", "params": {"delay_seconds": 0.5}, "duration_seconds": 10},
        headers={"Authorization": "Bearer change-me-locally"},
    )
    assert ok.status_code == 200
    assert "latency" in ok.json()["active_faults"]


def test_metrics_and_structured_json_logs() -> None:
    app = create_payments_app()
    client = TestClient(app)

    resp = client.post("/charge", json={"sku": "SKU-100", "amount_cents": 1000})
    assert resp.status_code == 200

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    text = metrics.text
    for expected in (
        "http_requests_total",
        "http_request_duration_seconds",
        "db_pool_in_use",
        "db_pool_size",
        "db_errors_total",
        "dependency_requests_total",
        "app_info",
    ):
        assert expected in text

    fmt = StructuredServiceFormatter("payments-service", app.state.fault_state)
    record = logging.LogRecord(
        name="sim.payments-service",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="test message",
        args=(),
        exc_info=None,
    )
    record.telemetry = {
        "event": "http_request",
        "route": "/charge",
        "status": 200,
        "duration_ms": 12.3,
        "error_type": "",
    }
    parsed = json.loads(fmt.format(record))
    for field in (
        "ts",
        "level",
        "service",
        "version",
        "event",
        "msg",
        "trace_id",
        "span_id",
        "route",
        "status",
        "duration_ms",
        "error_type",
    ):
        assert field in parsed


def test_scenarios_and_ground_truth_isolation() -> None:
    public = load_public_scenarios()
    for core in (
        "high_latency",
        "http_5xx_spike",
        "db_connection_failure",
        "cpu_pressure",
        "dependency_failure",
    ):
        assert core in public
        assert "ground_truth" not in public[core].model_dump()

    eval_cases = load_eval_scenarios()
    assert len(eval_cases) == 25


def test_sim_controller_auth_and_no_ground_truth_in_responses() -> None:
    def _mock_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"service": "ok", "active_faults": {}, "version": "v1.4.0"})

    app = create_controller_app(transport=httpx.MockTransport(_mock_handler))
    client = TestClient(app)

    assert client.post("/scenarios/high_latency/trigger").status_code == 401
    assert client.post("/reset").status_code == 401

    headers = {"Authorization": "Bearer change-me-locally"}
    listed = client.get("/scenarios", headers=headers)
    assert listed.status_code == 200
    assert "ground_truth" not in listed.text
    assert "effective_fixes" not in listed.text

    trig = client.post("/scenarios/high_latency/trigger", headers=headers)
    assert trig.status_code == 200
    assert "ground_truth" not in trig.text

    reset = client.post("/reset", headers=headers)
    assert reset.status_code == 200
    assert reset.json()["status"] == "reset"
