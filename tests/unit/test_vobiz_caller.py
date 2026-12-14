"""Unit tests for Vobiz Voice Call Alerter, webhooks, and CRITICAL log hook."""

from __future__ import annotations

import logging
import time
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
from fastapi.testclient import TestClient

from alerting.vobizCaller import (
    VobizConfig,
    reset_rate_limiter_state,
    triggerCriticalCall,
)
from apps.api.config import Settings
from apps.api.logging_config import VobizCriticalLogHandler
from apps.api.main import create_app


def _test_config(**overrides: Any) -> VobizConfig:
    defaults = dict(
        auth_id="AUTH_TEST_123",
        auth_token="SECRET_TOKEN_ABC",
        from_number="+14155551234",
        oncall_numbers=["+919876543210", "+919876543211"],
        public_base_url="https://example.ngrok-free.app",
        cooldown_seconds=600,
        max_calls_per_hour=5,
        dry_run=False,
        app_name="Autonomous SRE",
    )
    defaults.update(overrides)
    return VobizConfig(**defaults)


def test_vobiz_call_success_and_multiple_recipients() -> None:
    reset_rate_limiter_state()
    mock_client = MagicMock(spec=httpx.Client)
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 201
    mock_resp.content = b'{"request_uuid": "req-uuid-001"}'
    mock_resp.json.return_value = {"request_uuid": "req-uuid-001"}
    mock_client.post.return_value = mock_resp

    res = triggerCriticalCall(
        "Database connection pool exhausted",
        service="checkout-api",
        stackTopFrame="db.py:42:connect",
        config=_test_config(),
        http_client=mock_client,
    )

    assert res.status == "initiated"
    assert res.call_uuid == "req-uuid-001"
    assert res.attempts == 1
    mock_client.post.assert_called_once()
    call_args = mock_client.post.call_args
    assert call_args.args[0] == "https://api.vobiz.ai/api/v1/Account/AUTH_TEST_123/Call/"
    assert call_args.kwargs["headers"] == {
        "X-Auth-ID": "AUTH_TEST_123",
        "X-Auth-Token": "SECRET_TOKEN_ABC",
        "Content-Type": "application/json",
    }
    body = call_args.kwargs["json"]
    assert body["from"] == "+14155551234"
    assert body["to"] == "+919876543210"
    assert body["answer_method"] == "POST"
    assert body["answer_url"].startswith("https://example.ngrok-free.app/vobiz/answer?alert_id=")
    assert body["hangup_method"] == "POST"


def test_vobiz_402_low_balance_no_retry_and_fallback_log(caplog) -> None:
    reset_rate_limiter_state()
    mock_client = MagicMock(spec=httpx.Client)
    mock_resp = MagicMock(spec=httpx.Response)
    mock_resp.status_code = 402
    mock_resp.text = '{"error": "Insufficient balance"}'
    mock_client.post.return_value = mock_resp

    with caplog.at_level(logging.ERROR, logger="alerting.vobizCaller"):
        res = triggerCriticalCall(
            "Payment gateway unreachable",
            service="payments-service",
            config=_test_config(),
            http_client=mock_client,
        )

    assert res.status == "failed"
    assert res.http_status == 402
    assert res.attempts == 1
    assert mock_client.post.call_count == 1
    assert any("non-retryable 402" in rec.message for rec in caplog.records)


def test_vobiz_429_retries_with_backoff_then_succeeds() -> None:
    reset_rate_limiter_state()
    mock_client = MagicMock(spec=httpx.Client)

    r429 = MagicMock(spec=httpx.Response)
    r429.status_code = 429
    r429.text = "Rate limit exceeded"

    r200 = MagicMock(spec=httpx.Response)
    r200.status_code = 200
    r200.content = b'{"call_uuid": "call-retry-ok"}'
    r200.json.return_value = {"call_uuid": "call-retry-ok"}

    mock_client.post.side_effect = [r429, r429, r200]
    sleeps: list[float] = []

    res = triggerCriticalCall(
        "Redis cluster failover",
        service="cart-service",
        config=_test_config(),
        http_client=mock_client,
        sleep_fn=sleeps.append,
    )

    assert res.status == "initiated"
    assert res.call_uuid == "call-retry-ok"
    assert res.attempts == 3
    assert len(sleeps) == 2
    assert mock_client.post.call_count == 3


def test_vobiz_dedupe_cooldown_and_hourly_rate_cap() -> None:
    reset_rate_limiter_state()
    mock_client = MagicMock(spec=httpx.Client)
    r200 = MagicMock(spec=httpx.Response)
    r200.status_code = 200
    r200.content = b'{"call_uuid": "ok"}'
    r200.json.return_value = {"call_uuid": "ok"}
    mock_client.post.return_value = r200

    cfg = _test_config(cooldown_seconds=600, max_calls_per_hour=5)

    first = triggerCriticalCall(
        "Same DB error",
        service="inventory-service",
        stackTopFrame="repo.py:10:query",
        config=cfg,
        http_client=mock_client,
    )
    dup = triggerCriticalCall(
        "Same DB error",
        service="inventory-service",
        stackTopFrame="repo.py:10:query",
        config=cfg,
        http_client=mock_client,
    )
    assert first.status == "initiated"
    assert dup.status == "skipped_cooldown"
    assert mock_client.post.call_count == 1

    # 4 more distinct fingerprints reach the 5 calls/hour cap
    for i in range(4):
        r = triggerCriticalCall(
            f"Distinct critical error #{i}",
            service="checkout-api",
            config=cfg,
            http_client=mock_client,
        )
        assert r.status == "initiated"

    capped = triggerCriticalCall(
        "Sixth error in same hour",
        service="checkout-api",
        config=cfg,
        http_client=mock_client,
    )
    assert capped.status == "skipped_rate_limit"
    assert mock_client.post.call_count == 5


def test_vobiz_dry_run_skips_http_call() -> None:
    reset_rate_limiter_state()
    mock_client = MagicMock(spec=httpx.Client)

    res = triggerCriticalCall(
        "Dry run critical alert",
        config=_test_config(dry_run=True),
        http_client=mock_client,
    )

    assert res.status == "dry_run"
    mock_client.post.assert_not_called()


def test_vobiz_answer_xml_and_hangup_webhooks(tmp_path) -> None:
    reset_rate_limiter_state()
    res = triggerCriticalCall(
        "DB <pool> exhausted\nTraceback line",
        config=_test_config(dry_run=True),
    )
    assert res.alert_id

    db_file = tmp_path / "vobiz_test.db"
    cfg = Settings(
        database_url=f"sqlite:///{db_file}",
        detector_enabled=False,
        job_worker_enabled=False,
        vobiz_auth_id="AUTH_TEST_123",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        r_ans = client.post(f"/vobiz/answer?alert_id={res.alert_id}")
        assert r_ans.status_code == 200
        assert "application/xml" in r_ans.headers["content-type"]
        assert '<Speak voice="WOMAN" language="en-US" loop="1">' in r_ans.text
        assert "Incident reported in Autonomous SRE:" in r_ans.text
        assert "DB &lt;pool&gt; exhausted Traceback line" in r_ans.text
        assert "Check the logs and dashboard now." in r_ans.text

        r_hang = client.post(
            f"/vobiz/hangup?alert_id={res.alert_id}",
            data={"CallUUID": "cu-123", "CallStatus": "completed", "HangupCause": "NORMAL_CLEARING"},
        )
        assert r_hang.status_code == 200
        assert r_hang.json()["ok"] is True
        assert r_hang.json()["call_uuid"] == "cu-123"


def test_critical_logger_hook_and_no_recursion_on_failure() -> None:
    reset_rate_limiter_state()
    test_logger = logging.getLogger("test.vobiz.hook")
    test_logger.handlers = [VobizCriticalLogHandler(service_name="checkout-api")]
    test_logger.propagate = False
    test_logger.setLevel(logging.INFO)

    calls: list[str] = []

    def _fake_failing_call(summary: str, **kwargs: Any) -> Any:
        calls.append(summary)
        # Even if a CRITICAL log happens inside or after failure, it must NOT recurse
        test_logger.critical("Nested critical log during failure handling", extra={"extra_fields": {"skip_vobiz": True}})
        raise RuntimeError("Simulated transport failure")

    with patch("alerting.vobizCaller.triggerCriticalCall", side_effect=_fake_failing_call):
        # INFO must NOT trigger
        test_logger.info("Normal info message")
        time.sleep(0.05)
        assert len(calls) == 0

        # CRITICAL must trigger asynchronously without raising into the app
        test_logger.critical("Unhandled panic in checkout-api")
        deadline = time.time() + 2.0
        while not calls and time.time() < deadline:
            time.sleep(0.02)

    assert len(calls) == 1
    assert "Unhandled panic in checkout-api" in calls[0]


def test_vobiz_hangup_no_answer_escalates_to_backup_number(tmp_path) -> None:
    reset_rate_limiter_state()
    mock_client = MagicMock(spec=httpx.Client)
    r201 = MagicMock(spec=httpx.Response)
    r201.status_code = 201
    r201.content = b'{"call_uuid": "call-1"}'
    r201.json.return_value = {"call_uuid": "call-1"}
    mock_client.post.return_value = r201

    cfg_vobiz = _test_config(oncall_numbers=["+919384406839", "+919380306354"])
    first = triggerCriticalCall(
        "Primary on-call missed alert",
        config=cfg_vobiz,
        http_client=mock_client,
    )
    assert first.status == "initiated"
    assert mock_client.post.call_args.kwargs["json"]["to"] == "+919384406839"

    db_file = tmp_path / "vobiz_esc.db"
    app = create_app(
        Settings(
            database_url=f"sqlite:///{db_file}",
            detector_enabled=False,
            job_worker_enabled=False,
        )
    )
    escalated_calls: list[str] = []

    def _fake_esc(alert_id: str) -> None:
        escalated_calls.append(alert_id)

    with TestClient(app) as client:
        with patch("apps.api.routers.vobiz_webhooks.escalateNextOnCall", side_effect=_fake_esc):
            r_ans = client.post(
                f"/vobiz/hangup?alert_id={first.alert_id}",
                data={"CallUUID": "call-1", "CallStatus": "completed", "HangupCause": "NORMAL_CLEARING", "Duration": "12"},
            )
            assert r_ans.status_code == 200
            assert r_ans.json()["escalated_to_backup"] is False
            time.sleep(0.05)
            assert escalated_calls == []

            r_miss = client.post(
                f"/vobiz/hangup?alert_id={first.alert_id}",
                data={"CallUUID": "call-1", "CallStatus": "no-answer", "HangupCause": "NO_ANSWER", "Duration": "0"},
            )
            assert r_miss.status_code == 200
            assert r_miss.json()["escalated_to_backup"] is True
            deadline = time.time() + 2.0
            while not escalated_calls and time.time() < deadline:
                time.sleep(0.02)
            assert escalated_calls == [first.alert_id]

