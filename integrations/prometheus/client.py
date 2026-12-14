"""Typed async Prometheus client exposing ONLY named, parameterised metric templates.

No method accepts a raw PromQL query string from callers.
"""

from __future__ import annotations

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
    validate_service,
    validate_window,
)


class PrometheusClient:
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

    async def _instant_query(self, expr: str) -> list[dict[str, Any]]:
        last_exc: Exception | None = None
        for _ in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds, transport=self._transport, trust_env=False
                ) as client:
                    resp = await client.get(
                        f"{self.base_url}/api/v1/query",
                        params={"query": expr},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    if payload.get("status") != "success":
                        raise TelemetryUnavailable(
                            "Prometheus returned non-success status", {"payload": payload}
                        )
                    return list(payload.get("data", {}).get("result", []))[:20]
            except httpx.TimeoutException as exc:
                last_exc = TelemetryTimeout(f"Prometheus query timed out: {exc}")
            except TelemetryUnavailable:
                raise
            except Exception as exc:
                last_exc = TelemetryUnavailable(f"Prometheus unreachable: {exc}")
        assert last_exc is not None
        raise last_exc

    @staticmethod
    def _extract_scalar(series: list[dict[str, Any]]) -> float | None:
        if not series:
            return None
        val = series[0].get("value")
        if isinstance(val, list) and len(val) >= 2:
            try:
                parsed = float(val[1])
                if parsed != parsed:  # NaN check
                    return None
                return round(parsed, 6)
            except (TypeError, ValueError):
                return None
        return None

    @staticmethod
    def _time_range(window: TimeWindow) -> TimeRange:
        end = datetime.now(UTC)
        start = end - timedelta(seconds=WINDOW_SECONDS[window])
        return TimeRange(start=start, end=end, window=window)

    async def firing_alerts(self) -> list[dict[str, Any]]:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, transport=self._transport, trust_env=False
            ) as client:
                resp = await client.get(f"{self.base_url}/api/v1/alerts")
                resp.raise_for_status()
                payload = resp.json()
                alerts = payload.get("data", {}).get("alerts", [])
                return [a for a in alerts if a.get("state") == "firing"]
        except httpx.TimeoutException as exc:
            raise TelemetryTimeout(f"Prometheus alerts poll timed out: {exc}") from exc
        except Exception as exc:
            raise TelemetryUnavailable(f"Prometheus alerts unreachable: {exc}") from exc

    async def service_status(
        self, service: str | KnownService, window: TimeWindow = "5m"
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        expr_up = f'up{{service="{svc.value}"}}'
        expr_info = f'app_info{{service="{svc.value}"}} == 1'
        up_rows = await self._instant_query(expr_up)
        info_rows = await self._instant_query(expr_info)
        up_val = self._extract_scalar(up_rows)
        version = None
        if info_rows:
            version = info_rows[0].get("metric", {}).get("version")
        return TelemetryResult(
            source="status",
            template_id="get_service_status",
            service=svc,
            query=f"{expr_up}; {expr_info}",
            time_range=self._time_range(win),
            numeric_summary={"up": up_val, "version": version or "unknown"},
            summary=(
                f"{svc.value} up={up_val if up_val is not None else 'no_data'}, "
                f"active_version={version or 'unknown'}"
            ),
            sample=(up_rows + info_rows)[:10],
        )

    async def request_rate(
        self, service: str | KnownService, window: TimeWindow = "5m"
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        expr = f'sum(rate(http_requests_total{{service="{svc.value}"}}[{win}]))'
        rows = await self._instant_query(expr)
        rps = self._extract_scalar(rows)
        return TelemetryResult(
            source="metrics",
            template_id="request_rate",
            service=svc,
            query=expr,
            time_range=self._time_range(win),
            numeric_summary={"rps": rps},
            summary=(
                f"{svc.value} request rate ({win}): {rps:.2f} req/s"
                if rps is not None
                else f"{svc.value} request rate ({win}): no data"
            ),
            sample=rows[:10],
        )

    async def error_rate(
        self, service: str | KnownService, window: TimeWindow = "5m"
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        expr = (
            f'sum(rate(http_requests_total{{service="{svc.value}",status=~"5.."}}[{win}])) '
            f'/ clamp_min(sum(rate(http_requests_total{{service="{svc.value}"}}[{win}])), 0.001)'
        )
        rows = await self._instant_query(expr)
        ratio = self._extract_scalar(rows)
        baseline_expr = (
            f'sum(rate(http_requests_total{{service="{svc.value}",status=~"5.."}}[30m])) '
            f'/ clamp_min(sum(rate(http_requests_total{{service="{svc.value}"}}[30m])), 0.001)'
        )
        baseline_rows = await self._instant_query(baseline_expr)
        baseline = self._extract_scalar(baseline_rows)
        pct = round(ratio * 100.0, 2) if ratio is not None else None
        base_pct = round(baseline * 100.0, 2) if baseline is not None else None
        return TelemetryResult(
            source="metrics",
            template_id="error_rate",
            service=svc,
            query=expr,
            time_range=self._time_range(win),
            numeric_summary={
                "error_ratio": ratio,
                "error_pct": pct,
                "baseline_30m_ratio": baseline,
            },
            summary=(
                f"{svc.value} 5xx error rate ({win}): {pct}% (30m baseline: {base_pct}%)"
                if pct is not None
                else f"{svc.value} 5xx error rate ({win}): no data"
            ),
            sample=rows[:10],
        )

    async def latency_p95(
        self, service: str | KnownService, window: TimeWindow = "5m"
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        expr = (
            "histogram_quantile(0.95, sum by (le) "
            f'(rate(http_request_duration_seconds_bucket{{service="{svc.value}"}}[{win}])))'
        )
        base_expr = (
            "histogram_quantile(0.95, sum by (le) "
            f'(rate(http_request_duration_seconds_bucket{{service="{svc.value}"}}[30m])))'
        )
        rows = await self._instant_query(expr)
        base_rows = await self._instant_query(base_expr)
        p95 = self._extract_scalar(rows)
        baseline = self._extract_scalar(base_rows)
        ratio = (
            round(p95 / baseline, 2) if (p95 is not None and baseline and baseline > 0) else None
        )
        return TelemetryResult(
            source="metrics",
            template_id="latency_p95",
            service=svc,
            query=expr,
            time_range=self._time_range(win),
            numeric_summary={
                "p95_seconds": p95,
                "baseline_30m_seconds": baseline,
                "ratio_vs_baseline": ratio,
            },
            summary=(
                f"{svc.value} latency p95 ({win}): {p95:.3f}s "
                f"(30m baseline: {baseline:.3f}s, ratio: {ratio}x)"
                if p95 is not None and baseline is not None
                else (
                    f"{svc.value} latency p95 ({win}): {p95:.3f}s"
                    if p95 is not None
                    else f"{svc.value} latency p95 ({win}): no data"
                )
            ),
            sample=rows[:10],
        )

    async def cpu_usage(
        self, service: str | KnownService, window: TimeWindow = "5m"
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        expr = f'rate(process_cpu_seconds_total{{service="{svc.value}"}}[{win}])'
        rows = await self._instant_query(expr)
        cpu = self._extract_scalar(rows)
        return TelemetryResult(
            source="metrics",
            template_id="cpu_usage",
            service=svc,
            query=expr,
            time_range=self._time_range(win),
            numeric_summary={"cpu_cores": cpu},
            summary=(
                f"{svc.value} process CPU ({win}): {cpu:.3f} cores"
                if cpu is not None
                else f"{svc.value} process CPU ({win}): no data"
            ),
            sample=rows[:10],
        )

    async def db_pool_usage(
        self, service: str | KnownService, window: TimeWindow = "5m"
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        expr_used = f'db_pool_in_use{{service="{svc.value}"}}'
        expr_size = f'db_pool_size{{service="{svc.value}"}}'
        expr_err = f'sum(increase(db_errors_total{{service="{svc.value}"}}[{win}]))'
        used_rows = await self._instant_query(expr_used)
        size_rows = await self._instant_query(expr_size)
        err_rows = await self._instant_query(expr_err)
        used = self._extract_scalar(used_rows)
        size = self._extract_scalar(size_rows)
        db_errs = self._extract_scalar(err_rows) or 0.0
        util = round(used / size, 3) if (used is not None and size and size > 0) else None
        return TelemetryResult(
            source="metrics",
            template_id="db_pool_usage",
            service=svc,
            query=f"{expr_used}; {expr_size}; {expr_err}",
            time_range=self._time_range(win),
            numeric_summary={
                "pool_in_use": used,
                "pool_size": size,
                "pool_utilization": util,
                "db_errors_window": round(db_errs, 2),
            },
            summary=(
                f"{svc.value} DB pool: in_use={used}/{size} (util={util}), "
                f"db_errors({win})={db_errs:.1f}"
            ),
            sample=(used_rows + err_rows)[:10],
        )

    async def service_version(
        self, service: str | KnownService, window: TimeWindow = "5m"
    ) -> TelemetryResult:
        svc = validate_service(service)
        win = validate_window(window)
        expr = f'app_info{{service="{svc.value}"}} == 1'
        rows = await self._instant_query(expr)
        version = rows[0].get("metric", {}).get("version") if rows else "unknown"
        return TelemetryResult(
            source="metrics",
            template_id="service_version",
            service=svc,
            query=expr,
            time_range=self._time_range(win),
            numeric_summary={"version": version},
            summary=f"{svc.value} active version: {version}",
            sample=rows[:5],
        )
