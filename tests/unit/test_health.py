"""Unit tests for API health, readiness, and unified error responses."""

from __future__ import annotations

from fastapi.testclient import TestClient

from apps.api.config import Settings
from apps.api.errors import ApiError
from apps.api.main import create_app


def test_health_returns_ok() -> None:
    app = create_app(Settings(database_url="sqlite:///:memory:", detector_enabled=False))
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert "X-Request-ID" in resp.headers


def test_ready_returns_200_with_reachable_db() -> None:
    app = create_app(Settings(database_url="sqlite:///:memory:", detector_enabled=False))
    client = TestClient(app)
    resp = client.get("/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready", "database": "ok"}


def test_ready_returns_503_when_db_unreachable() -> None:
    app = create_app(
        Settings(
            database_url="postgresql+psycopg://invalid:invalid@127.0.0.1:1/nonexistent",
            detector_enabled=False,
        )
    )
    client = TestClient(app)
    resp = client.get("/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert "message" in body["error"]
    assert "details" in body["error"]


def test_unified_error_shape_for_api_error() -> None:
    app = create_app(Settings(database_url="sqlite:///:memory:", detector_enabled=False))

    @app.get("/_test-error")
    async def trigger_error() -> None:
        raise ApiError("TEST_CODE", "Something went wrong", status_code=418, details={"x": 1})

    client = TestClient(app)
    resp = client.get("/_test-error")
    assert resp.status_code == 418
    assert resp.json() == {
        "error": {
            "code": "TEST_CODE",
            "message": "Something went wrong",
            "details": {"x": 1},
        }
    }
