"""Typed async Loki client exposing ONLY named, parameterised log templates.

No method accepts a raw LogQL string from callers.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from integrations.telemetry_types import (
    WINDOW_SECONDS,
    KnownService,
    TelemetryResult,
    TelemetryTimeout,
    TelemetryUnavailable,
    TimeRange,
    TimeWindow,
    validate_limit,
    validate_service,
    validate_window,
)

FIXED_LOG_PATTERNS: dict[str, str] = {
    "slow_query": r"slow_query|slow query|full table scan",
    "db_connection_error": r"db_connection_error|connection refused|sim-db",
    "dependency_timeout": r"dependency_timeout|timed out|timeout|504",
    "charge_exception": r"charge_exception|RuntimeError|unhandled|traceback",
    "handler_hang": r"handler_hang|stalled|lock",
}

_CTRL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitize_log_text(text: str, max_len: int = 240) -> str:
    cleaned = _CTRL_CHARS.sub(" ", text).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3] + "..."
    return cleaned


class LokiClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 5.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._transport = transport

    async def _query_range(
        self, logql: str, start: datetime, end: datetime, limit: int
    ) -> list[dict[str, Any]]:
        params = {
            "query": logql,
            "start": str(int(start.timestamp() * 1_000_000_000)),
            "end": str(int(end.timestamp() * 1_000_000_000)),
            "limit": str(limit),
            "direction": "backward",
        }
        last_exc: Exception | None = None
        for _ in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds, transport=self._transport, trust_env=False
                ) as client:
                    resp = await client.get(
                        f"{self.base_url}/loki/api/v1/query_range", params=params
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    streams = payload.get("data", {}).get("result", [])
                    entries: list[dict[str, Any]] = []
                    for stream in streams:
                        labels = stream.get("stream", {})
                        for ts_ns, raw_line in stream.get("values", []):
                            parsed: dict[str, Any] = {}
                            try:
                                parsed = json.loads(raw_line)
                            except Exception:
                                parsed = {"msg": raw_line}
                            entries.append(
                                {
                                    "ts_ns": ts_ns,
                                    "level": labels.get("level", parsed.get("level", "")),
                                    "event": sanitize_log_text(str(parsed.get("event", "")), 64),
                                    "version": sanitize_log_text(
                                        str(parsed.get("version", "")), 32
                                    ),
                                    "error_type": sanitize_log_text(
                                        str(parsed.get("error_type", "")), 64
                                    ),
                                    "trace_id": sanitize_log_text(
                                        str(parsed.get("trace_id", "")), 64
                                    ),
                                    "msg": sanitize_log_text(str(parsed.get("msg", raw_line))),
                                }
                            )
                            if len(entries) >= limit:
                                return entries
                    return entries
            except httpx.TimeoutException as exc:
                last_exc = TelemetryTimeout(f"Loki query timed out: {exc}")
            except Exception as exc:
                last_exc = TelemetryUnavailable(f"Loki unreachable: {exc}")
        assert last_exc is not None
        raise last_exc

    async def top_error_logs(
        self,
        service: str | KnownService,
        window: TimeWindow = "5m",
        limit: int = 10,
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        lim = validate_limit(limit)
        end = datetime.now(UTC)
        start = end - timedelta(seconds=WINDOW_SECONDS[win])
        logql = f'{{service="{svc.value}", level=~"error|warning"}}'
        entries = await self._query_range(logql, start, end, lim)
        events = sorted({e["event"] for e in entries if e.get("event")})
        return TelemetryResult(
            source="logs",
            template_id="top_error_logs",
            service=svc,
            query=logql,
            time_range=TimeRange(start=start, end=end, window=win),
            numeric_summary={"error_warning_count": len(entries)},
            summary=(
                f"{svc.value} returned {len(entries)} error/warning log lines ({win}); "
                f"events={events[:5]}"
            ),
            sample=entries[:lim],
        )

    async def log_pattern_counts(
        self,
        service: str | KnownService,
        window: TimeWindow = "5m",
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        end = datetime.now(UTC)
        start = end - timedelta(seconds=WINDOW_SECONDS[win])
        logql = f'{{service="{svc.value}"}}'
        entries = await self._query_range(logql, start, end, limit=20)
        counts: dict[str, int] = dict.fromkeys(FIXED_LOG_PATTERNS, 0)
        for entry in entries:
            haystack = (
                f"{entry.get('event', '')} {entry.get('msg', '')} {entry.get('error_type', '')}"
            )
            for pname, regex in FIXED_LOG_PATTERNS.items():
                if re.search(regex, haystack, flags=re.IGNORECASE):
                    counts[pname] += 1
        nonzero = {k: v for k, v in counts.items() if v > 0}
        return TelemetryResult(
            source="logs",
            template_id="log_pattern_counts",
            service=svc,
            query=logql,
            time_range=TimeRange(start=start, end=end, window=win),
            numeric_summary=counts,
            summary=(
                f"{svc.value} log pattern counts ({win}): {nonzero}"
                if nonzero
                else f"{svc.value} log pattern counts ({win}): no anomalous patterns matched"
            ),
            sample=[{"pattern": k, "count": v} for k, v in counts.items()],
        )
