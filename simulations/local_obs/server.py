"""Lightweight local Prometheus + Loki + Tempo compatible server for running without Docker.

Scrapes real /metrics from checkout-api, payments-service, and inventory-service every 2s,
stores real JSON logs pushed via LokiPushHandler, derives slow traces from live request logs,
and evaluates the 5 Prometheus alert rules. Used ONLY in no-Docker local dev mode.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Query, Request

SERVICE_TARGETS: dict[str, str] = {
    "checkout-api": os.environ.get("CHECKOUT_API_URL", "http://127.0.0.1:8101"),
    "payments-service": os.environ.get("PAYMENTS_SERVICE_URL", "http://127.0.0.1:8102"),
    "inventory-service": os.environ.get("INVENTORY_SERVICE_URL", "http://127.0.0.1:8103"),
}

_METRIC_LINE_RE = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^}]*)\})?\s+([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|NaN|\+Inf|-Inf)$"
)
_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="([^"]*)"')
_SVC_EXTRACT_RE = re.compile(r'service="([^"]+)"')


def _parse_prometheus_text(raw: str) -> list[tuple[str, dict[str, str], float]]:
    samples: list[tuple[str, dict[str, str], float]] = []
    for line in raw.splitlines():
        if not line or line.startswith("#"):
            continue
        m = _METRIC_LINE_RE.match(line.strip())
        if not m:
            continue
        name, label_str, val_str = m.group(1), m.group(2) or "", m.group(3)
        try:
            val = float(val_str)
            if val != val:
                continue
        except ValueError:
            continue
        labels = dict(_LABEL_RE.findall(label_str))
        samples.append((name, labels, val))
    return samples


class LocalTelemetryStore:
    def __init__(self) -> None:
        # Per service rolling metric snapshots: list[(ts, parsed_samples)]
        self.history: dict[str, deque[tuple[float, list[tuple[str, dict[str, str], float]]]]] = {
            svc: deque(maxlen=180) for svc in SERVICE_TARGETS
        }
        self.up: dict[str, int] = dict.fromkeys(SERVICE_TARGETS, 0)
        # Logs per service: deque[(ts_ns_str, level, raw_json_line, parsed_dict)]
        self.logs: dict[str, deque[tuple[str, str, str, dict[str, Any]]]] = {
            svc: deque(maxlen=500) for svc in SERVICE_TARGETS
        }
        # Slow traces captured from live requests (Tempo /api/search compatible)
        self.traces: dict[str, deque[dict[str, Any]]] = {
            svc: deque(maxlen=200) for svc in SERVICE_TARGETS
        }
        # Rolling 2s time-series for live Grafana-style dashboard charts (last 2 min)
        self.series: dict[str, deque[dict[str, Any]]] = {
            svc: deque(maxlen=60) for svc in SERVICE_TARGETS
        }
        # Grouped multi-service traces by trace_id for Tempo waterfall view
        self.trace_groups: OrderedDict[str, dict[str, Any]] = OrderedDict()
        # Unified recent structured logs across all services for Loki live stream
        self.recent_logs: deque[dict[str, Any]] = deque(maxlen=120)

    def reset(self) -> None:
        for svc in SERVICE_TARGETS:
            self.history[svc].clear()
            self.logs[svc].clear()
            self.traces[svc].clear()
            self.series[svc].clear()
        self.trace_groups.clear()
        self.recent_logs.clear()

    async def scrape_once(self) -> None:
        now = time.time()
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            for svc, base_url in SERVICE_TARGETS.items():
                try:
                    resp = await client.get(f"{base_url}/metrics")
                    if resp.status_code == 200:
                        self.up[svc] = 1
                        self.history[svc].append((now, _parse_prometheus_text(resp.text)))
                    else:
                        self.up[svc] = 0
                except Exception:
                    self.up[svc] = 0
                used, size = self.get_db_pool(svc)
                self.series[svc].append(
                    {
                        "ts": round(now, 1),
                        "up": self.up.get(svc, 0),
                        "version": self.get_active_version(svc),
                        "rps": round(self.get_request_rate(svc, 10.0), 2),
                        "p95_ms": round(self.get_p95_latency(svc, 10.0) * 1000.0, 1),
                        "error_rate_pct": round(self.get_error_ratio(svc, 10.0) * 100.0, 1),
                        "cpu_pct": round(min(100.0, self.get_cpu_rate(svc, 10.0) * 100.0), 1),
                        "db_errors": round(self.get_db_errors_increase(svc, 10.0), 1),
                        "db_pool_used": round(used, 1),
                        "db_pool_size": round(size, 1),
                    }
                )

    def record_log_and_trace(
        self, svc: str, lvl: str, ts_ns: str, parsed: dict[str, Any]
    ) -> None:
        try:
            ts_ms = int(ts_ns) / 1_000_000.0
        except ValueError:
            ts_ms = time.time() * 1000.0
        dur = float(parsed.get("duration_ms") or 0.0)
        status = parsed.get("status")
        trace_id = str(parsed.get("trace_id") or "")
        span_id = str(parsed.get("span_id") or "")
        event = str(parsed.get("event") or "log")
        route = str(parsed.get("route") or "")
        error_type = str(parsed.get("error_type") or "")
        msg = str(parsed.get("msg") or "")
        level = str(parsed.get("level") or lvl).upper()

        self.recent_logs.append(
            {
                "ts_ms": round(ts_ms, 1),
                "ts": parsed.get("ts") or "",
                "level": level,
                "service": svc,
                "version": str(parsed.get("version") or self.get_active_version(svc)),
                "event": event,
                "route": route,
                "status": status,
                "duration_ms": round(dur, 2) if dur else None,
                "trace_id": trace_id,
                "span_id": span_id,
                "error_type": error_type,
                "msg": msg,
            }
        )

        if not trace_id:
            return

        group = self.trace_groups.get(trace_id)
        if group is None:
            group = {
                "trace_id": trace_id,
                "started_at_ms": ts_ms,
                "root_service": svc,
                "root_route": route or event,
                "status": int(status) if isinstance(status, int) else 200,
                "has_error": False,
                "total_ms": round(dur, 2),
                "spans": [],
            }
            self.trace_groups[trace_id] = group
            while len(self.trace_groups) > 50:
                self.trace_groups.popitem(last=False)
        else:
            self.trace_groups.move_to_end(trace_id)

        is_err = (
            level in ("ERROR", "CRITICAL")
            or (isinstance(status, int) and status >= 500)
            or bool(error_type)
        )
        if is_err:
            group["has_error"] = True
        if svc == "checkout-api" and event == "http_request":
            group["root_service"] = svc
            group["root_route"] = route or "/checkout"
            if isinstance(status, int):
                group["status"] = status
            if dur > 0:
                group["total_ms"] = round(max(group["total_ms"], dur), 2)
        elif isinstance(status, int) and status >= 500 and group["status"] < 500:
            group["status"] = status

        span_start_ms = max(0.0, ts_ms - dur)
        if span_start_ms < group["started_at_ms"]:
            group["started_at_ms"] = span_start_ms

        if len(group["spans"]) < 16:
            group["spans"].append(
                {
                    "span_id": span_id or f"sp-{len(group['spans'])}",
                    "service": svc,
                    "route": route or event,
                    "event": event,
                    "level": level,
                    "status": int(status) if isinstance(status, int) else None,
                    "duration_ms": round(dur, 2),
                    "start_ms": round(span_start_ms, 2),
                    "error_type": error_type,
                    "msg": msg,
                }
            )

    def build_live_snapshot(self) -> dict[str, Any]:
        services: dict[str, Any] = {}
        series: dict[str, list[dict[str, Any]]] = {}
        for svc in SERVICE_TARGETS:
            pts = list(self.series.get(svc, []))
            series[svc] = pts
            latest = pts[-1] if pts else {
                "ts": round(time.time(), 1),
                "up": self.up.get(svc, 0),
                "version": self.get_active_version(svc),
                "rps": 0.0,
                "p95_ms": 0.0,
                "error_rate_pct": 0.0,
                "cpu_pct": 0.0,
                "db_errors": 0.0,
                "db_pool_used": 0.0,
                "db_pool_size": 10.0,
            }
            services[svc] = latest

        dep_timeouts = self.get_dep_timeout_rate("checkout-api", 12.0)
        topology_edges = [
            {
                "from": "loadgen",
                "to": "checkout-api",
                "rps": services["checkout-api"]["rps"],
                "p95_ms": services["checkout-api"]["p95_ms"],
                "error_rate_pct": services["checkout-api"]["error_rate_pct"],
                "timeout_rate": 0.0,
            },
            {
                "from": "checkout-api",
                "to": "payments-service",
                "rps": services["payments-service"]["rps"],
                "p95_ms": services["payments-service"]["p95_ms"],
                "error_rate_pct": services["payments-service"]["error_rate_pct"],
                "timeout_rate": round(dep_timeouts.get("payments-service", 0.0), 2),
            },
            {
                "from": "checkout-api",
                "to": "inventory-service",
                "rps": services["inventory-service"]["rps"],
                "p95_ms": services["inventory-service"]["p95_ms"],
                "error_rate_pct": services["inventory-service"]["error_rate_pct"],
                "timeout_rate": round(dep_timeouts.get("inventory-service", 0.0), 2),
            },
            {
                "from": "payments-service",
                "to": "sim-db",
                "rps": services["payments-service"]["rps"],
                "p95_ms": services["payments-service"]["p95_ms"],
                "error_rate_pct": min(100.0, services["payments-service"]["db_errors"] * 10.0),
                "timeout_rate": 0.0,
            },
            {
                "from": "inventory-service",
                "to": "sim-db",
                "rps": services["inventory-service"]["rps"],
                "p95_ms": services["inventory-service"]["p95_ms"],
                "error_rate_pct": min(100.0, services["inventory-service"]["db_errors"] * 10.0),
                "timeout_rate": 0.0,
            },
        ]

        traces_out: list[dict[str, Any]] = []
        for g in reversed(list(self.trace_groups.values())):
            spans = sorted(
                g["spans"],
                key=lambda s: (0 if s["service"] == "checkout-api" else 1, s["start_ms"]),
            )
            min_start = min((s["start_ms"] for s in spans), default=g["started_at_ms"])
            total_ms = max(
                float(g["total_ms"]),
                max(
                    (
                        (s["start_ms"] - min_start) + max(s["duration_ms"], 0.5)
                        for s in spans
                    ),
                    default=1.0,
                ),
                1.0,
            )
            norm_spans = [
                {
                    **s,
                    "offset_ms": round(max(0.0, s["start_ms"] - min_start), 2),
                }
                for s in spans
            ]
            traces_out.append(
                {
                    "trace_id": g["trace_id"],
                    "started_at_ms": round(g["started_at_ms"], 1),
                    "root_service": g["root_service"],
                    "root_route": g["root_route"],
                    "status": g["status"],
                    "has_error": g["has_error"],
                    "total_ms": round(total_ms, 2),
                    "span_count": len(norm_spans),
                    "spans": norm_spans,
                }
            )

        return {
            "generated_at": round(time.time(), 1),
            "services": services,
            "series": series,
            "alerts": self.evaluate_alerts(),
            "topology_edges": topology_edges,
            "traces": traces_out[:35],
            "logs": list(reversed(list(self.recent_logs)))[:80],
        }

    def _window_snapshots(
        self, svc: str, window_s: float
    ) -> tuple[
        tuple[float, list[tuple[str, dict[str, str], float]]] | None,
        tuple[float, list[tuple[str, dict[str, str], float]]] | None,
    ]:
        hist = self.history.get(svc)
        if not hist:
            return None, None
        latest = hist[-1]
        cutoff = latest[0] - window_s
        oldest = hist[0]
        for snap in hist:
            if snap[0] >= cutoff:
                oldest = snap
                break
        return oldest, latest

    @staticmethod
    def _sum_metric(
        samples: list[tuple[str, dict[str, str], float]],
        name: str,
        label_filter: dict[str, str] | None = None,
        status_5xx_only: bool = False,
    ) -> float:
        total = 0.0
        for s_name, labels, val in samples:
            if s_name != name:
                continue
            if label_filter and any(labels.get(k) != v for k, v in label_filter.items()):
                continue
            if status_5xx_only and not str(labels.get("status", "")).startswith("5"):
                continue
            total += val
        return total

    def get_active_version(self, svc: str) -> str:
        hist = self.history.get(svc)
        if not hist:
            return "unknown"
        for name, labels, val in hist[-1][1]:
            if name == "app_info" and val == 1.0:
                return labels.get("version", "unknown")
        return "unknown"

    def get_request_rate(self, svc: str, window_s: float = 60.0) -> float:
        old, new = self._window_snapshots(svc, window_s)
        if not old or not new or new[0] <= old[0]:
            return 0.0
        delta = self._sum_metric(new[1], "http_requests_total") - self._sum_metric(
            old[1], "http_requests_total"
        )
        return max(0.0, delta / max(1.0, new[0] - old[0]))

    def get_error_ratio(self, svc: str, window_s: float = 60.0) -> float:
        old, new = self._window_snapshots(svc, window_s)
        if not old or not new or new[0] <= old[0]:
            return 0.0
        tot = max(
            0.0,
            self._sum_metric(new[1], "http_requests_total")
            - self._sum_metric(old[1], "http_requests_total"),
        )
        err = max(
            0.0,
            self._sum_metric(new[1], "http_requests_total", status_5xx_only=True)
            - self._sum_metric(old[1], "http_requests_total", status_5xx_only=True),
        )
        return err / tot if tot > 0 else 0.0

    def get_p95_latency(self, svc: str, window_s: float = 60.0) -> float:
        old, new = self._window_snapshots(svc, window_s)
        if not old or not new:
            return 0.0

        def _buckets(samples: list[tuple[str, dict[str, str], float]]) -> dict[float, float]:
            b: dict[float, float] = {}
            for s_name, labels, val in samples:
                if s_name != "http_request_duration_seconds_bucket":
                    continue
                le_raw = labels.get("le", "+Inf")
                le = float("inf") if le_raw == "+Inf" else float(le_raw)
                b[le] = b.get(le, 0.0) + val
            return b

        b_new = _buckets(new[1])
        b_old = _buckets(old[1]) if new[0] > old[0] else {}
        deltas = sorted((le, max(0.0, cnt - b_old.get(le, 0.0))) for le, cnt in b_new.items())
        total = deltas[-1][1] if deltas else 0.0
        if total <= 0:
            return 0.0
        target = 0.95 * total
        prev_le = 0.0
        prev_cnt = 0.0
        for le, cnt in deltas:
            if cnt >= target:
                if le == float("inf"):
                    return prev_le or 2.0
                span = cnt - prev_cnt
                frac = (target - prev_cnt) / span if span > 0 else 1.0
                return prev_le + frac * (le - prev_le)
            prev_le = le
            prev_cnt = cnt
        return prev_le

    def get_cpu_rate(self, svc: str, window_s: float = 60.0) -> float:
        old, new = self._window_snapshots(svc, window_s)
        if not old or not new or new[0] <= old[0]:
            return 0.0
        delta = self._sum_metric(new[1], "process_cpu_seconds_total") - self._sum_metric(
            old[1], "process_cpu_seconds_total"
        )
        return max(0.0, delta / max(1.0, new[0] - old[0]))

    def get_db_errors_increase(self, svc: str, window_s: float = 60.0) -> float:
        old, new = self._window_snapshots(svc, window_s)
        if not old or not new:
            return 0.0
        cur = self._sum_metric(new[1], "db_errors_total", {"type": "connection"})
        prev = (
            self._sum_metric(old[1], "db_errors_total", {"type": "connection"})
            if new[0] > old[0]
            else 0.0
        )
        return max(0.0, cur - prev)

    def get_db_pool(self, svc: str) -> tuple[float, float]:
        hist = self.history.get(svc)
        if not hist:
            return 0.0, 10.0
        used = self._sum_metric(hist[-1][1], "db_pool_in_use")
        size = self._sum_metric(hist[-1][1], "db_pool_size") or 10.0
        return used, size

    def get_dep_timeout_rate(self, svc: str, window_s: float = 60.0) -> dict[str, float]:
        old, new = self._window_snapshots(svc, window_s)
        if not old or not new or new[0] <= old[0]:
            return {}
        dt = max(1.0, new[0] - old[0])
        new_by_t: dict[str, float] = {}
        old_by_t: dict[str, float] = {}
        for name, labels, val in new[1]:
            if name == "dependency_requests_total" and labels.get("outcome") == "timeout":
                t = labels.get("target", "unknown")
                new_by_t[t] = new_by_t.get(t, 0.0) + val
        for name, labels, val in old[1]:
            if name == "dependency_requests_total" and labels.get("outcome") == "timeout":
                t = labels.get("target", "unknown")
                old_by_t[t] = old_by_t.get(t, 0.0) + val
        return {t: max(0.0, (v - old_by_t.get(t, 0.0)) / dt) for t, v in new_by_t.items()}

    def evaluate_alerts(self) -> list[dict[str, Any]]:
        alerts: list[dict[str, Any]] = []
        for svc in SERVICE_TARGETS:
            p95 = self.get_p95_latency(svc, 12.0)
            if p95 > 1.0:
                alerts.append(
                    {
                        "state": "firing",
                        "labels": {
                            "alertname": "HighLatencyP95",
                            "service": svc,
                            "severity": "warning",
                        },
                        "annotations": {
                            "summary": f"High p95 latency ({p95:.2f}s) on {svc}",
                        },
                    }
                )
            err = self.get_error_ratio(svc, 12.0)
            if err > 0.05:
                alerts.append(
                    {
                        "state": "firing",
                        "labels": {
                            "alertname": "HighErrorRate",
                            "service": svc,
                            "severity": "critical",
                        },
                        "annotations": {
                            "summary": f"High HTTP 5xx error rate ({err * 100:.1f}%) on {svc}",
                        },
                    }
                )
            db_err = self.get_db_errors_increase(svc, 12.0)
            if db_err > 5:
                alerts.append(
                    {
                        "state": "firing",
                        "labels": {
                            "alertname": "DatabaseConnectionErrors",
                            "service": svc,
                            "severity": "critical",
                        },
                        "annotations": {
                            "summary": f"Database connection errors ({db_err:.0f}) on {svc}",
                        },
                    }
                )
            cpu = self.get_cpu_rate(svc, 12.0)
            if cpu > 0.7:
                alerts.append(
                    {
                        "state": "firing",
                        "labels": {
                            "alertname": "HighCPU",
                            "service": svc,
                            "severity": "warning",
                        },
                        "annotations": {
                            "summary": f"High process CPU usage ({cpu:.2f} cores) on {svc}",
                        },
                    }
                )
            for target, rate in self.get_dep_timeout_rate(svc, 12.0).items():
                if rate > 0.3:
                    alerts.append(
                        {
                            "state": "firing",
                            "labels": {
                                "alertname": "DependencyTimeouts",
                                "service": svc,
                                "target": target,
                                "severity": "critical",
                            },
                            "annotations": {
                                "summary": (
                                    f"Dependency timeouts {svc} -> {target} ({rate:.2f}/s)"
                                ),
                            },
                        }
                    )
        return alerts


store = LocalTelemetryStore()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    async def _loop() -> None:
        while True:
            await store.scrape_once()
            await asyncio.sleep(2.0)

    task = asyncio.create_task(_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(
    title="local-obs (Prometheus + Loki + Tempo compatible dev collector)", lifespan=lifespan
)


@app.get("/-/healthy")
async def healthy() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/alerts")
async def prom_alerts() -> dict[str, Any]:
    return {"status": "success", "data": {"alerts": store.evaluate_alerts()}}


@app.get("/api/v1/query")
async def prom_query(query: str = Query(...)) -> dict[str, Any]:
    now = int(time.time())
    m = _SVC_EXTRACT_RE.search(query)
    svc = m.group(1) if m else "checkout-api"
    win_s = 1800.0 if "[30m]" in query else (900.0 if "[15m]" in query else 12.0)

    if query.startswith("up{"):
        return {
            "status": "success",
            "data": {
                "result": [{"metric": {"service": svc}, "value": [now, str(store.up.get(svc, 0))]}]
            },
        }
    if "app_info" in query:
        ver = store.get_active_version(svc)
        return {
            "status": "success",
            "data": {"result": [{"metric": {"service": svc, "version": ver}, "value": [now, "1"]}]},
        }
    if "histogram_quantile" in query:
        val = store.get_p95_latency(svc, win_s)
        return {
            "status": "success",
            "data": {"result": [{"metric": {"service": svc}, "value": [now, f"{val:.4f}"]}]},
        }
    if 'status=~"5.."' in query:
        val = store.get_error_ratio(svc, win_s)
        return {
            "status": "success",
            "data": {"result": [{"metric": {"service": svc}, "value": [now, f"{val:.4f}"]}]},
        }
    if "http_requests_total" in query:
        val = store.get_request_rate(svc, win_s)
        return {
            "status": "success",
            "data": {"result": [{"metric": {"service": svc}, "value": [now, f"{val:.4f}"]}]},
        }
    if "process_cpu_seconds_total" in query:
        val = store.get_cpu_rate(svc, win_s)
        return {
            "status": "success",
            "data": {"result": [{"metric": {"service": svc}, "value": [now, f"{val:.4f}"]}]},
        }
    if "db_pool_in_use" in query:
        used, _ = store.get_db_pool(svc)
        return {
            "status": "success",
            "data": {"result": [{"metric": {"service": svc}, "value": [now, f"{used:.1f}"]}]},
        }
    if "db_pool_size" in query:
        _, size = store.get_db_pool(svc)
        return {
            "status": "success",
            "data": {"result": [{"metric": {"service": svc}, "value": [now, f"{size:.1f}"]}]},
        }
    if "db_errors_total" in query:
        val = store.get_db_errors_increase(svc, win_s)
        return {
            "status": "success",
            "data": {"result": [{"metric": {"service": svc}, "value": [now, f"{val:.1f}"]}]},
        }
    return {"status": "success", "data": {"result": []}}


@app.post("/loki/api/v1/push")
async def loki_push(request: Request) -> dict[str, str]:
    payload = await request.json()
    for stream in payload.get("streams", []):
        labels = stream.get("stream", {})
        svc = labels.get("service", "checkout-api")
        lvl = labels.get("level", "info")
        if svc not in store.logs:
            store.logs[svc] = deque(maxlen=500)
            store.traces[svc] = deque(maxlen=200)
        for ts_ns, raw_line in stream.get("values", []):
            parsed: dict[str, Any] = {}
            try:
                parsed = json.loads(raw_line)
            except Exception:
                parsed = {"msg": raw_line}
            store.logs[svc].append((str(ts_ns), lvl, raw_line, parsed))
            store.record_log_and_trace(svc, lvl, str(ts_ns), parsed)
            dur = float(parsed.get("duration_ms") or 0.0)
            if dur >= 200.0:
                trace_name = f"{parsed.get('event', 'http')} {parsed.get('route', '')}".strip()
                store.traces[svc].append(
                    {
                        "traceID": parsed.get("trace_id") or f"local-{int(time.time() * 1000)}",
                        "rootServiceName": svc,
                        "rootTraceName": trace_name,
                        "durationMs": int(dur),
                        "startTimeUnixNano": str(ts_ns),
                    }
                )
    return {"status": "ok"}


@app.get("/loki/api/v1/query_range")
async def loki_query_range(
    query: str = Query(...),
    limit: int = Query(default=20),
) -> dict[str, Any]:
    m = _SVC_EXTRACT_RE.search(query)
    svc = m.group(1) if m else "checkout-api"
    err_only = "error|warning" in query
    entries = list(reversed(store.logs.get(svc, [])))
    if err_only:
        entries = [e for e in entries if e[1].lower() in ("error", "warning")]
    selected = entries[:limit]
    streams: dict[str, list[list[str]]] = {}
    for ts_ns, lvl, raw_line, _ in selected:
        streams.setdefault(lvl, []).append([ts_ns, raw_line])
    result = [
        {"stream": {"service": svc, "level": lvl}, "values": vals} for lvl, vals in streams.items()
    ]
    return {"status": "success", "data": {"result": result}}


@app.get("/api/search")
async def tempo_search(
    tags: str = Query(default=""),
    minDuration: str = Query(default="500ms"),
    limit: int = Query(default=10),
) -> dict[str, Any]:
    svc = tags.split("service.name=")[-1].strip() if "service.name=" in tags else "checkout-api"
    min_ms = int(re.sub(r"[^0-9]", "", minDuration) or "500")
    traces = [
        t for t in reversed(store.traces.get(svc, [])) if int(t.get("durationMs", 0)) >= min_ms
    ]
    return {"traces": traces[:limit]}


@app.get("/api/observability/live")
async def live_observability() -> dict[str, Any]:
    return store.build_live_snapshot()


@app.post("/api/observability/reset")
async def reset_observability() -> dict[str, str]:
    store.reset()
    return {"status": "reset"}
