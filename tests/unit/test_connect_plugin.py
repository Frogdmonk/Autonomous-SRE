"""Unit tests for the plug-and-play live website/webapp connector & browser SDK."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from apps.api.config import Settings
from apps.api.main import create_app
from apps.api.models import Base, MonitoredTargetRow
from apps.api.monitor import build_browser_sdk_js, validate_target_url


def test_validate_target_url_normalizes_and_blocks_metadata() -> None:
    assert validate_target_url("example.com") == "https://example.com"
    assert validate_target_url("localhost:3001/health") == "http://localhost:3001/health"

    with pytest.raises(ValueError, match="http"):
        validate_target_url("file:///etc/passwd")
    with pytest.raises(ValueError, match="blocked"):
        validate_target_url("http://169.254.169.254/latest/meta-data")
    with pytest.raises(ValueError, match="Blocked"):
        validate_target_url("http://metadata.google.internal")


def test_connect_sdk_js_and_event_ingest() -> None:
    cfg = Settings(
        database_url="sqlite:///:memory:",
        groq_api_key="test-key",
        groq_model="llama-3.3-70b-versatile",
        detector_enabled=False,
    )
    app = create_app(cfg)
    Base.metadata.create_all(app.state.engine)
    client = TestClient(app)

    # Seed a monitored target directly (avoids external network inside unit test)
    with app.state.engine.connect():
        from apps.api.db import get_session_factory

        with get_session_factory()() as db:
            tgt = MonitoredTargetRow(
                name="my-live-webapp",
                url="https://example.com",
                kind="webapp",
                ingest_key="sre_live_testkey12345678",
                last_status="healthy",
                last_http_status=200,
                last_latency_ms=85.0,
            )
            db.add(tgt)
            db.commit()
            target_id = str(tgt.id)

    # 1. Serve drop-in SDK JS with CORS header
    sdk = client.get("/connect/sdk.js?key=sre_live_testkey12345678")
    assert sdk.status_code == 200
    assert sdk.headers.get("access-control-allow-origin") == "*"
    assert "__AUTONOMOUS_SRE_INSTALLED__" in sdk.text
    assert "/connect/ingest/sre_live_testkey12345678" in sdk.text
    assert "unhandledrejection" in build_browser_sdk_js("http://127.0.0.1:8000/connect/ingest/abc")

    # 2. Ingest a browser error with invalid key -> 404, valid key -> 202
    bad = client.post(
        "/connect/ingest/wrong_key_000",
        json={"event_type": "js_error", "message": "boom"},
    )
    assert bad.status_code == 404

    ok = client.post(
        "/connect/ingest/sre_live_testkey12345678",
        json={
            "source": "browser_sdk",
            "level": "error",
            "event_type": "fetch_error",
            "message": "500 Internal Server Error on /api/pay",
            "url": "https://example.com/checkout",
        },
    )
    assert ok.status_code == 202
    assert ok.headers.get("access-control-allow-origin") == "*"

    # 3. Events appear on target listing and events endpoint
    targets = client.get("/connect/targets").json()["targets"]
    assert len(targets) == 1
    assert targets[0]["event_count"] == 1
    assert "<script src=" in targets[0]["script_snippet"]

    events = client.get(f"/connect/targets/{target_id}/events").json()["events"]
    assert len(events) == 1
    assert events[0]["event_type"] == "fetch_error"
