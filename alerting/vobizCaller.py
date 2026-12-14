"""Vobiz Voice Call Alerter for CRITICAL application logs.

Follows https://www.vobiz.ai/docs/call/make-call:
- Endpoint: POST https://api.vobiz.ai/api/v1/Account/{auth_id}/Call/
- Headers: X-Auth-ID, X-Auth-Token, Content-Type: application/json
- Body: from, to (E.164 or '<'-separated up to 1000), answer_url, answer_method='POST'
"""

from __future__ import annotations

import contextvars
import hashlib
import logging
import os
import random
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import httpx

logger = logging.getLogger("alerting.vobizCaller")

_in_vobiz_call: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "_in_vobiz_call", default=False
)

_LOCK = threading.Lock()
_FINGERPRINT_LAST_CALL: dict[str, float] = {}
_HOURLY_CALL_TIMESTAMPS: deque[float] = deque()
_ALERT_SUMMARIES: dict[str, tuple[float, str]] = {}
_ALERT_ESCALATION: dict[str, dict[str, Any]] = {}
_RECENT_CALL_EVENTS: deque[dict[str, Any]] = deque(maxlen=25)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WHITESPACE_RE = re.compile(r"\s+")
_ALERT_SUMMARY_TTL_SECONDS = 3600.0
_VOBIZ_BASE_URL = "https://api.vobiz.ai/api/v1"


@dataclass(frozen=True)
class VobizConfig:
    auth_id: str
    auth_token: str
    from_number: str
    oncall_numbers: list[str]
    public_base_url: str
    cooldown_seconds: int = 600
    max_calls_per_hour: int = 5
    dry_run: bool = False
    app_name: str = "Autonomous SRE"

    @classmethod
    def from_env(cls) -> VobizConfig:
        # Prefer explicit process env vars; fall back to Settings (.env) when unset
        def _get(name: str, attr: str, default: str = "") -> str:
            val = os.environ.get(name)
            if val is not None and val.strip():
                return val.strip()
            try:
                from apps.api.config import get_settings

                s_val = getattr(get_settings(), attr, default)
                return str(s_val).strip() if s_val is not None else default
            except Exception:
                return default

        raw_numbers = _get("ONCALL_NUMBERS", "oncall_numbers", "")
        numbers = [n.strip() for n in raw_numbers.split(",") if n.strip()][:1000]
        try:
            cooldown = int(_get("ALERT_COOLDOWN_SECONDS", "alert_cooldown_seconds", "600"))
        except ValueError:
            cooldown = 600
        try:
            max_per_hour = int(_get("VOBIZ_MAX_CALLS_PER_HOUR", "vobiz_max_calls_per_hour", "5"))
        except ValueError:
            max_per_hour = 5
        dry_run = _get("DRY_RUN", "dry_run", "false").lower() in ("1", "true", "yes", "on")
        return cls(
            auth_id=_get("VOBIZ_AUTH_ID", "vobiz_auth_id", ""),
            auth_token=_get("VOBIZ_AUTH_TOKEN", "vobiz_auth_token", ""),
            from_number=_get("VOBIZ_FROM_NUMBER", "vobiz_from_number", ""),
            oncall_numbers=numbers,
            public_base_url=_get("PUBLIC_BASE_URL", "public_base_url", "").rstrip("/"),
            cooldown_seconds=max(0, cooldown),
            max_calls_per_hour=max(1, max_per_hour),
            dry_run=dry_run,
            app_name=os.environ.get("APP_NAME", "Autonomous SRE").strip() or "Autonomous SRE",
        )


@dataclass
class VobizCallResult:
    status: str  # "initiated" | "dry_run" | "skipped_cooldown" | "skipped_rate_limit" | "skipped_unconfigured" | "failed"
    alert_id: str
    fingerprint: str
    call_uuid: str | None = None
    http_status: int | None = None
    attempts: int = 0
    error: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def reset_rate_limiter_state() -> None:
    """Reset in-memory dedup, rate-limit, and summary stores (used in unit tests)."""
    with _LOCK:
        _FINGERPRINT_LAST_CALL.clear()
        _HOURLY_CALL_TIMESTAMPS.clear()
        _ALERT_SUMMARIES.clear()
        _ALERT_ESCALATION.clear()
        _RECENT_CALL_EVENTS.clear()


def sanitize_alert_summary(raw: str, max_len: int = 160) -> str:
    """Strip control characters, newlines, and XML-unsafe chars for TTS speech."""
    cleaned = _CONTROL_CHARS_RE.sub(" ", str(raw or ""))
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned or "Unexpected critical error"


def compute_error_fingerprint(
    message: str,
    service: str = "api",
    stack_top_frame: str = "",
) -> str:
    canonical = f"{message.strip()}|{service.strip()}|{stack_top_frame.strip()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _store_alert_summary(alert_id: str, summary: str) -> None:
    now = time.time()
    with _LOCK:
        expired = [k for k, (ts, _) in _ALERT_SUMMARIES.items() if now - ts > _ALERT_SUMMARY_TTL_SECONDS]
        for k in expired:
            _ALERT_SUMMARIES.pop(k, None)
        _ALERT_SUMMARIES[alert_id] = (now, summary)


def get_alert_summary(alert_id: str) -> str | None:
    now = time.time()
    with _LOCK:
        entry = _ALERT_SUMMARIES.get(alert_id)
        if entry is None:
            return None
        ts, summary = entry
        if now - ts > _ALERT_SUMMARY_TTL_SECONDS:
            _ALERT_SUMMARIES.pop(alert_id, None)
            return None
        return summary


def _record_call_event(
    *,
    alert_id: str,
    summary: str,
    to_number: str,
    attempt_index: int,
    status: str,
    call_uuid: str | None = None,
    error: str | None = None,
) -> None:
    with _LOCK:
        _RECENT_CALL_EVENTS.appendleft(
            {
                "alert_id": alert_id,
                "summary": summary,
                "to_number": to_number,
                "attempt_index": attempt_index,
                "is_backup": attempt_index > 0,
                "status": status,
                "call_uuid": call_uuid,
                "hangup_status": None,
                "hangup_cause": None,
                "escalated_to_backup": False,
                "error": error,
                "ts": time.time(),
            }
        )


def record_hangup_outcome(
    alert_id: str,
    *,
    call_status: str,
    hangup_cause: str,
    escalated: bool,
) -> None:
    if not alert_id:
        return
    with _LOCK:
        for ev in _RECENT_CALL_EVENTS:
            if ev.get("alert_id") == alert_id:
                ev["hangup_status"] = call_status
                ev["hangup_cause"] = hangup_cause
                ev["escalated_to_backup"] = escalated
                break
        state = _ALERT_ESCALATION.get(alert_id)
        if state is not None:
            state["hangup_received"] = True


def get_vobiz_live_status() -> dict[str, Any]:
    cfg = VobizConfig.from_env()
    now = time.time()
    one_hour_ago = now - 3600.0
    with _LOCK:
        while _HOURLY_CALL_TIMESTAMPS and _HOURLY_CALL_TIMESTAMPS[0] < one_hour_ago:
            _HOURLY_CALL_TIMESTAMPS.popleft()
        calls_last_hour = len(_HOURLY_CALL_TIMESTAMPS)
        recent = [dict(ev) for ev in _RECENT_CALL_EVENTS]

    return {
        "enabled": bool(
            cfg.auth_id
            and cfg.auth_token
            and cfg.from_number
            and cfg.oncall_numbers
            and cfg.public_base_url
        ),
        "dry_run": cfg.dry_run,
        "from_number": cfg.from_number,
        "oncall_numbers": list(cfg.oncall_numbers),
        "calls_last_hour": calls_last_hour,
        "max_calls_per_hour": cfg.max_calls_per_hour,
        "recent_calls": recent,
    }


def _store_escalation_state(
    alert_id: str,
    *,
    summary: str,
    numbers: list[str],
    index: int,
    fingerprint: str,
    config: VobizConfig,
) -> None:
    with _LOCK:
        _ALERT_ESCALATION[alert_id] = {
            "ts": time.time(),
            "summary": summary,
            "numbers": list(numbers),
            "index": index,
            "fingerprint": fingerprint,
            "config": config,
            "escalated": False,
            "hangup_received": False,
        }


def _schedule_hangup_watchdog(alert_id: str, wait_seconds: float = 31.0) -> None:
    """Fallback timer: if /vobiz/hangup never arrives (e.g. tunnel drop), escalate anyway."""
    def _watchdog() -> None:
        with _LOCK:
            state = _ALERT_ESCALATION.get(alert_id)
            if state is None or state.get("hangup_received") or state.get("escalated"):
                return
            next_idx = int(state["index"]) + 1
            if next_idx >= len(state["numbers"]):
                return
        logger.warning(
            "No hangup webhook received within %.0fs for alert_id=%s; escalating to backup",
            wait_seconds,
            alert_id,
            extra={"extra_fields": {"skip_vobiz": True}},
        )
        escalateNextOnCall(alert_id)

    t = threading.Timer(wait_seconds, _watchdog)
    t.daemon = True
    t.name = f"vobiz-watchdog-{alert_id}"
    t.start()


def is_unanswered_hangup(
    *,
    call_status: str,
    hangup_cause: str,
    duration: str,
) -> bool:
    """Return True when Vobiz hangup indicates the callee did not answer."""
    status_l = call_status.strip().lower()
    cause_l = hangup_cause.strip().lower()
    if status_l in ("no-answer", "busy", "failed", "canceled", "cancelled", "timeout"):
        return True
    if cause_l in (
        "no_answer",
        "no_user_response",
        "user_busy",
        "call_rejected",
        "originator_cancel",
        "recovery_on_timer_expire",
        "allotted_timeout",
        "cancel",
    ):
        return True
    try:
        if duration.strip() != "" and int(float(duration)) == 0 and cause_l != "normal_clearing":
            return True
    except ValueError:
        pass
    return False


def escalateNextOnCall(
    alert_id: str,
    *,
    http_client: httpx.Client | None = None,
    sleep_fn: Any = time.sleep,
) -> VobizCallResult | None:
    """Place a sequential failover call to the next on-call number if the previous one missed."""
    with _LOCK:
        state = _ALERT_ESCALATION.get(alert_id)
        if state is None or state.get("escalated"):
            return None
        next_idx = int(state["index"]) + 1
        numbers: list[str] = state["numbers"]
        if next_idx >= len(numbers):
            return None
        state["escalated"] = True
        summary = str(state["summary"])
        cfg: VobizConfig = state["config"]
        fp = str(state["fingerprint"])

    return triggerCriticalCall(
        summary,
        config=cfg,
        http_client=http_client,
        sleep_fn=sleep_fn,
        _recipient_index=next_idx,
        _bypass_cooldown=True,
        _fingerprint_override=fp,
    )


def build_vobiz_speak_xml(
    *,
    summary: str,
    app_name: str = "Autonomous SRE",
) -> str:
    """Return valid VobizXML using the <Speak> element."""
    safe_app = xml_escape(sanitize_alert_summary(app_name, max_len=60))
    safe_summary = xml_escape(sanitize_alert_summary(summary, max_len=160))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        '  <Speak voice="WOMAN" language="en-US" loop="1">'
        f"Incident reported in {safe_app}: {safe_summary}. Check the logs and dashboard now."
        "</Speak>\n"
        "</Response>"
    )


def _check_and_reserve_quota(
    fingerprint: str,
    *,
    cooldown_seconds: int,
    max_calls_per_hour: int,
    now: float | None = None,
) -> str | None:
    """Return skip reason ('skipped_cooldown' | 'skipped_rate_limit') or None if allowed."""
    ts = now if now is not None else time.time()
    with _LOCK:
        last = _FINGERPRINT_LAST_CALL.get(fingerprint)
        if cooldown_seconds > 0 and last is not None and (ts - last) < cooldown_seconds:
            return "skipped_cooldown"

        one_hour_ago = ts - 3600.0
        while _HOURLY_CALL_TIMESTAMPS and _HOURLY_CALL_TIMESTAMPS[0] < one_hour_ago:
            _HOURLY_CALL_TIMESTAMPS.popleft()
        if len(_HOURLY_CALL_TIMESTAMPS) >= max_calls_per_hour:
            return "skipped_rate_limit"

        _FINGERPRINT_LAST_CALL[fingerprint] = ts
        _HOURLY_CALL_TIMESTAMPS.append(ts)
        return None


def triggerCriticalCall(
    errorSummary: str,
    *,
    service: str = "api",
    stackTopFrame: str = "",
    config: VobizConfig | None = None,
    http_client: httpx.Client | None = None,
    sleep_fn: Any = time.sleep,
    _recipient_index: int = 0,
    _bypass_cooldown: bool = False,
    _fingerprint_override: str | None = None,
) -> VobizCallResult:
    """Place a Vobiz outbound alert call for a CRITICAL error.

    Calls the primary on-call number first; if unanswered, /vobiz/hangup escalates
    sequentially to subsequent numbers in ONCALL_NUMBERS.
    """
    token = _in_vobiz_call.set(True)
    try:
        cfg = config or VobizConfig.from_env()
        clean_summary = sanitize_alert_summary(errorSummary)
        fp = _fingerprint_override or compute_error_fingerprint(
            clean_summary, service=service, stack_top_frame=stackTopFrame
        )
        alert_id = uuid.uuid4().hex[:12]
        _store_alert_summary(alert_id, clean_summary)

        skip_reason = _check_and_reserve_quota(
            fp,
            cooldown_seconds=0 if _bypass_cooldown else cfg.cooldown_seconds,
            max_calls_per_hour=cfg.max_calls_per_hour,
        )
        if skip_reason is not None:
            logger.info(
                "Vobiz alert suppressed (%s) for fingerprint=%s",
                skip_reason,
                fp,
                extra={"extra_fields": {"skip_vobiz": True, "fingerprint": fp}},
            )
            _record_call_event(
                alert_id=alert_id,
                summary=clean_summary,
                to_number=cfg.oncall_numbers[0] if cfg.oncall_numbers else "",
                attempt_index=_recipient_index,
                status=skip_reason,
            )
            return VobizCallResult(status=skip_reason, alert_id=alert_id, fingerprint=fp)

        if not cfg.dry_run and (
            not cfg.auth_id
            or not cfg.auth_token
            or not cfg.from_number
            or not cfg.oncall_numbers
            or not cfg.public_base_url
        ):
            logger.warning(
                "Vobiz alert skipped: missing required VOBIZ_* / ONCALL_NUMBERS / PUBLIC_BASE_URL env vars",
                extra={"extra_fields": {"skip_vobiz": True, "fingerprint": fp}},
            )
            return VobizCallResult(
                status="skipped_unconfigured",
                alert_id=alert_id,
                fingerprint=fp,
            )

        idx = max(0, min(_recipient_index, max(0, len(cfg.oncall_numbers) - 1)))
        to_field = cfg.oncall_numbers[idx] if cfg.oncall_numbers else ""
        _store_escalation_state(
            alert_id,
            summary=clean_summary,
            numbers=cfg.oncall_numbers,
            index=idx,
            fingerprint=fp,
            config=cfg,
        )
        endpoint = f"{_VOBIZ_BASE_URL}/Account/{cfg.auth_id}/Call/"
        payload: dict[str, Any] = {
            "from": cfg.from_number,
            "to": to_field,
            "answer_url": f"{cfg.public_base_url}/vobiz/answer?alert_id={alert_id}",
            "answer_method": "POST",
            "hangup_url": f"{cfg.public_base_url}/vobiz/hangup?alert_id={alert_id}",
            "hangup_method": "POST",
            "ring_timeout": 25,
            "time_limit": 120,
        }

        if cfg.dry_run:
            logger.info(
                "DRY_RUN Vobiz call: endpoint=%s to=%s alert_id=%s summary=%s",
                f"{_VOBIZ_BASE_URL}/Account/[REDACTED]/Call/",
                to_field,
                alert_id,
                clean_summary,
                extra={"extra_fields": {"skip_vobiz": True, "dry_run": True, "payload_to": to_field}},
            )
            _record_call_event(
                alert_id=alert_id,
                summary=clean_summary,
                to_number=to_field,
                attempt_index=idx,
                status="dry_run",
            )
            return VobizCallResult(
                status="dry_run",
                alert_id=alert_id,
                fingerprint=fp,
                details={"payload": payload},
            )

        headers = {
            "X-Auth-ID": cfg.auth_id,
            "X-Auth-Token": cfg.auth_token,
            "Content-Type": "application/json",
        }

        owns_client = http_client is None
        client = http_client or httpx.Client(timeout=10.0, trust_env=False)
        max_attempts = 3  # 1 initial + 2 retries on 429 / 5xx / transport errors
        last_error = ""
        last_status: int | None = None

        try:
            for attempt in range(1, max_attempts + 1):
                try:
                    resp = client.post(endpoint, headers=headers, json=payload)
                    last_status = resp.status_code

                    if 200 <= resp.status_code < 300:
                        data = resp.json() if resp.content else {}
                        call_uuid = str(
                            data.get("request_uuid")
                            or data.get("call_uuid")
                            or data.get("message_uuid")
                            or ""
                        ) or None
                        logger.info(
                            "Vobiz critical alert call initiated (alert_id=%s, status=%s)",
                            alert_id,
                            resp.status_code,
                            extra={"extra_fields": {"skip_vobiz": True, "call_uuid": call_uuid}},
                        )
                        _record_call_event(
                            alert_id=alert_id,
                            summary=clean_summary,
                            to_number=to_field,
                            attempt_index=idx,
                            status="initiated",
                            call_uuid=call_uuid,
                        )
                        if idx + 1 < len(cfg.oncall_numbers):
                            _schedule_hangup_watchdog(alert_id, wait_seconds=31.0)
                        return VobizCallResult(
                            status="initiated",
                            alert_id=alert_id,
                            fingerprint=fp,
                            call_uuid=call_uuid,
                            http_status=resp.status_code,
                            attempts=attempt,
                            details=data if isinstance(data, dict) else {},
                        )

                    body_snippet = resp.text[:300]
                    last_error = f"HTTP {resp.status_code}: {body_snippet}"

                    # Non-retryable client errors (401 bad auth/path, 402 low balance, 400 validation)
                    if resp.status_code in (400, 401, 402, 403, 404):
                        logger.error(
                            "Vobiz call failed (non-retryable %s): %s",
                            resp.status_code,
                            body_snippet,
                            extra={"extra_fields": {"skip_vobiz": True, "alert_id": alert_id}},
                        )
                        _record_call_event(
                            alert_id=alert_id,
                            summary=clean_summary,
                            to_number=to_field,
                            attempt_index=idx,
                            status="failed",
                            error=last_error,
                        )
                        return VobizCallResult(
                            status="failed",
                            alert_id=alert_id,
                            fingerprint=fp,
                            http_status=resp.status_code,
                            attempts=attempt,
                            error=last_error,
                        )

                    # Retryable: 429 rate limit or 5xx server error
                    if attempt < max_attempts and (resp.status_code == 429 or resp.status_code >= 500):
                        delay = (0.5 * (2 ** (attempt - 1))) + random.uniform(0.05, 0.25)
                        sleep_fn(delay)
                        continue

                except httpx.HTTPError as exc:
                    last_error = str(exc)
                    if attempt < max_attempts:
                        delay = (0.5 * (2 ** (attempt - 1))) + random.uniform(0.05, 0.25)
                        sleep_fn(delay)
                        continue

            logger.error(
                "Vobiz call failed after %d attempts: %s",
                max_attempts,
                last_error,
                extra={"extra_fields": {"skip_vobiz": True, "alert_id": alert_id}},
            )
            return VobizCallResult(
                status="failed",
                alert_id=alert_id,
                fingerprint=fp,
                http_status=last_status,
                attempts=max_attempts,
                error=last_error,
            )
        finally:
            if owns_client:
                client.close()
    except Exception as exc:
        # Absolute safety net: never propagate into the app or log CRITICAL
        try:
            logger.error(
                "Unexpected error in triggerCriticalCall: %s",
                exc,
                extra={"extra_fields": {"skip_vobiz": True}},
            )
        except Exception:
            pass
        return VobizCallResult(
            status="failed",
            alert_id="",
            fingerprint="",
            error=str(exc),
        )
    finally:
        _in_vobiz_call.reset(token)
