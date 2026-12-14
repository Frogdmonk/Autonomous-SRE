"""Typed async Tempo client exposing ONLY named, parameterised trace templates.

No method accepts a raw TraceQL query string from callers.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from integrations.telemetry_types import (
    WINDOW_SECONDS,
    KnownService,
    TelemetryQueryRejected,
    TelemetryResult,
    TelemetryTimeout,
    TelemetryUnavailable,
    TimeRange,
    TimeWindow,
    validate_limit,
    validate_service,
    validate_window,
)


class TempoClient:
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

    async def slow_traces(
        self,
        service: str | KnownService,
        window: TimeWindow = "5m",
        min_ms: int = 500,
        limit: int = 10,
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        lim = validate_limit(limit)
        if min_ms < 50 or min_ms > 30000:
            raise TelemetryQueryRejected(
                f"min_ms {min_ms} outside allowed range 50..30000",
                {"min_ms": min_ms},
            )

        end = datetime.now(UTC)
        start = end - timedelta(seconds=WINDOW_SECONDS[win])
        params = {
            "tags": f"service.name={svc.value}",
            "minDuration": f"{min_ms}ms",
            "start": str(int(start.timestamp())),
            "end": str(int(end.timestamp())),
            "limit": str(lim),
        }
        query_desc = f"tempo.search(service.name={svc.value}, minDuration={min_ms}ms, window={win})"

        last_exc: Exception | None = None
        for _ in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds, transport=self._transport, trust_env=False
                ) as client:
                    resp = await client.get(f"{self.base_url}/api/search", params=params)
                    resp.raise_for_status()
                    payload = resp.json()
                    raw_traces = list(payload.get("traces", []))[:lim]
                    traces: list[dict[str, Any]] = [
                        {
                            "trace_id": t.get("traceID", ""),
                            "root_service": t.get("rootServiceName", svc.value),
                            "root_trace_name": t.get("rootTraceName", ""),
                            "duration_ms": t.get("durationMs", 0),
                            "start_time_unix_nano": t.get("startTimeUnixNano", ""),
                        }
                        for t in raw_traces
                    ]
                    max_dur = max((int(t.get("duration_ms", 0)) for t in traces), default=0)
                    return TelemetryResult(
                        source="traces",
                        template_id="slow_traces",
                        service=svc,
                        query=query_desc,
                        time_range=TimeRange(start=start, end=end, window=win),
                        numeric_summary={
                            "slow_trace_count": len(traces),
                            "max_duration_ms": max_dur,
                            "min_ms_threshold": min_ms,
                        },
                        summary=(
                            f"{svc.value} found {len(traces)} slow traces >= {min_ms}ms ({win}); "
                            f"max_duration_ms={max_dur}"
                        ),
                        sample=traces,
                    )
            except httpx.TimeoutException as exc:
                last_exc = TelemetryTimeout(f"Tempo search timed out: {exc}")
            except Exception as exc:
                last_exc = TelemetryUnavailable(f"Tempo unreachable: {exc}")

        assert last_exc is not None
        raise last_exc
