"""Independent recovery verifier polling live Prometheus alerts and metrics."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from integrations.prometheus.client import PrometheusClient


@dataclass
class VerificationOutcome:
    recovered: bool
    consecutive_healthy: int
    checks: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""


async def verify_service_recovery(
    prometheus: PrometheusClient,
    *,
    service: str,
    originating_alert: str | None = None,
    settle_seconds: float = 30.0,
    poll_seconds: float = 15.0,
    timeout_seconds: float = 240.0,
    required_consecutive: int = 3,
    baseline_p95_seconds: float = 0.25,
    baseline_error_ratio: float = 0.01,
) -> VerificationOutcome:
    """Poll live metrics after settling and require 3 consecutive healthy checks.

    A wrong/ineffective fix leaves metrics degraded or alerts firing and is reported
    honestly as `recovered=False`.
    """
    if settle_seconds > 0:
        await asyncio.sleep(settle_seconds)

    start = time.monotonic()
    deadline = start + max(poll_seconds, timeout_seconds)
    checks: list[dict[str, Any]] = []
    consecutive = 0
    prev_db_errs: float | None = None
    probe_service = "payments-service" if service == "sim-db" else service

    while True:
        ts = datetime.now(UTC).isoformat()
        try:
            alerts = await prometheus.firing_alerts()
            alert_firing = any(
                (not originating_alert or a.get("labels", {}).get("alertname") == originating_alert)
                and (
                    service == "sim-db"
                    or a.get("labels", {}).get("service") in (service, probe_service)
                )
                for a in alerts
            )
            err_res = await prometheus.error_rate(probe_service, "5m")
            lat_res = await prometheus.latency_p95(probe_service, "5m")
            db_res = await prometheus.db_pool_usage(probe_service, "5m")

            err_ratio = float(err_res.numeric_summary.get("error_ratio") or 0.0)
            p95 = float(lat_res.numeric_summary.get("p95_seconds") or 0.0)
            db_errs = float(db_res.numeric_summary.get("db_errors_window") or 0.0)

            err_limit = max(0.05, baseline_error_ratio * 1.5)
            lat_limit = max(1.0, baseline_p95_seconds * 1.5)
            # In a 5m rolling window, historical db_errors stay > 1.0 for 5m after recovery;
            # check whether db_errors are no longer increasing since the prior poll.
            db_healthy = (
                service != "sim-db"
                or db_errs <= 1.0
                or (prev_db_errs is not None and db_errs <= prev_db_errs + 1.0)
            )
            prev_db_errs = db_errs

            healthy = (
                not alert_firing
                and err_ratio <= err_limit
                and p95 <= lat_limit
                and db_healthy
            )
            if healthy:
                consecutive += 1
            else:
                consecutive = 0

            checks.append(
                {
                    "ts": ts,
                    "alert_firing": alert_firing,
                    "error_ratio": round(err_ratio, 4),
                    "p95_seconds": round(p95, 4),
                    "db_errors_window": round(db_errs, 2),
                    "healthy": healthy,
                    "consecutive_healthy": consecutive,
                }
            )
        except Exception as exc:
            consecutive = 0
            checks.append({"ts": ts, "healthy": False, "error": str(exc)})

        if consecutive >= required_consecutive:
            return VerificationOutcome(
                recovered=True,
                consecutive_healthy=consecutive,
                checks=checks,
                summary=(
                    f"Verified recovery on {service}: {consecutive} consecutive healthy checks "
                    f"across {len(checks)} polls."
                ),
            )

        if time.monotonic() >= deadline or len(checks) >= 20:
            return VerificationOutcome(
                recovered=False,
                consecutive_healthy=consecutive,
                checks=checks,
                summary=(
                    f"Recovery NOT verified on {service} after {len(checks)} checks "
                    f"(max consecutive healthy={consecutive}/{required_consecutive})."
                ),
            )

        await asyncio.sleep(poll_seconds)
