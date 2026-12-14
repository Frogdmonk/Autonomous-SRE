"""Controlled read-only query-template tool registry for the investigation agent.

The LLM selects only from named templates with strict Pydantic-validated arguments.
No caller or model can supply raw PromQL, LogQL, or TraceQL queries.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agents.schemas import EvidenceItem
from integrations.loki.client import LokiClient
from integrations.prometheus.client import PrometheusClient
from integrations.telemetry_types import (
    KnownService,
    TelemetryError,
    TelemetryResult,
    TimeWindow,
)
from integrations.tempo.client import TempoClient

TOPOLOGY_PATH = Path(__file__).resolve().parents[2] / "simulations" / "topology.yml"


class ToolExecutionError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ServiceWindowArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: KnownService
    window: TimeWindow = "5m"


class TopErrorLogsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: KnownService
    window: TimeWindow = "5m"
    limit: int = Field(default=10, ge=1, le=20)


class SlowTracesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: KnownService
    window: TimeWindow = "5m"
    min_ms: int = Field(default=500, ge=50, le=30000)
    limit: int = Field(default=10, ge=1, le=20)


ALLOWED_TOOLS: dict[str, type[BaseModel]] = {
    "get_service_topology": EmptyArgs,
    "get_service_status": ServiceWindowArgs,
    "request_rate": ServiceWindowArgs,
    "error_rate": ServiceWindowArgs,
    "latency_p95": ServiceWindowArgs,
    "cpu_usage": ServiceWindowArgs,
    "db_pool_usage": ServiceWindowArgs,
    "top_error_logs": TopErrorLogsArgs,
    "log_pattern_counts": ServiceWindowArgs,
    "slow_traces": SlowTracesArgs,
}


def load_topology(path: Path | None = None) -> dict[str, Any]:
    target = path or TOPOLOGY_PATH
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    return dict(data.get("services", {}))


def get_topology_neighbourhood(service: str, topology: dict[str, Any] | None = None) -> list[str]:
    """Return the service itself plus direct upstream callers and downstream dependencies."""
    topo = topology if topology is not None else load_topology()
    neighbours: list[str] = []
    if service in topo:
        neighbours.append(service)
        for dep in topo[service].get("dependencies", []):
            if dep not in neighbours:
                neighbours.append(dep)
    for svc_name, meta in topo.items():
        if service in meta.get("dependencies", []) and svc_name not in neighbours:
            neighbours.append(svc_name)
    if not neighbours:
        neighbours.append(service)
    return neighbours


class TelemetryToolRegistry:
    """Executes ONLY allowlisted query templates and converts results into EvidenceItems."""

    def __init__(
        self,
        prometheus: PrometheusClient,
        loki: LokiClient,
        tempo: TempoClient,
        *,
        topology_path: Path | None = None,
        per_tool_timeout_seconds: float = 10.0,
    ) -> None:
        self.prometheus = prometheus
        self.loki = loki
        self.tempo = tempo
        self.topology_path = topology_path
        self.per_tool_timeout_seconds = per_tool_timeout_seconds

    @staticmethod
    def list_tool_specs() -> list[dict[str, Any]]:
        return [
            {"name": name, "args_schema": model.model_json_schema()}
            for name, model in ALLOWED_TOOLS.items()
        ]

    async def execute(
        self,
        tool_name: str,
        raw_params: dict[str, Any],
        *,
        evidence_id: str,
    ) -> EvidenceItem:
        schema = ALLOWED_TOOLS.get(tool_name)
        if schema is None:
            raise ToolExecutionError(
                "UNKNOWN_TOOL",
                f"Tool {tool_name!r} is not in the allowed query template registry",
                {"allowed_tools": sorted(ALLOWED_TOOLS.keys())},
            )

        try:
            args = schema.model_validate(raw_params)
        except ValidationError as exc:
            raise ToolExecutionError(
                "INVALID_TOOL_ARGS",
                f"Invalid arguments for tool {tool_name}",
                {"errors": exc.errors()},
            ) from exc

        if tool_name == "get_service_topology":
            topo = load_topology(self.topology_path)
            edges = [
                f"{svc} -> {', '.join(meta.get('dependencies', [])) or 'none'}"
                for svc, meta in topo.items()
            ]
            return EvidenceItem(
                id=evidence_id,
                source="topology",
                template_id="get_service_topology",
                params={},
                time_range={},
                summary="Service topology: " + "; ".join(edges),
                data_sample=[{"service": k, **v} for k, v in topo.items()],
                numeric_summary={"service_count": len(topo)},
                query="static:simulations/topology.yml",
            )

        try:
            result = await asyncio.wait_for(
                self._dispatch_adapter(tool_name, args),
                timeout=self.per_tool_timeout_seconds,
            )
        except TimeoutError as exc:
            raise ToolExecutionError(
                "TOOL_TIMEOUT",
                f"Tool {tool_name} timed out after {self.per_tool_timeout_seconds}s",
                {"tool": tool_name, "params": raw_params},
            ) from exc
        except TelemetryError as exc:
            raise ToolExecutionError(exc.code, exc.message, exc.details) from exc

        return EvidenceItem(
            id=evidence_id,
            source=result.source,
            template_id=result.template_id,
            params=args.model_dump(mode="json"),
            time_range=result.time_range.model_dump(mode="json"),
            summary=result.summary,
            data_sample=result.sample[:20],
            numeric_summary=result.numeric_summary,
            query=result.query,
            retrieved_at=result.retrieved_at,
        )

    async def _dispatch_adapter(self, tool_name: str, args: BaseModel) -> TelemetryResult:
        if tool_name == "get_service_status":
            assert isinstance(args, ServiceWindowArgs)
            return await self.prometheus.service_status(args.service, args.window)
        if tool_name == "request_rate":
            assert isinstance(args, ServiceWindowArgs)
            return await self.prometheus.request_rate(args.service, args.window)
        if tool_name == "error_rate":
            assert isinstance(args, ServiceWindowArgs)
            return await self.prometheus.error_rate(args.service, args.window)
        if tool_name == "latency_p95":
            assert isinstance(args, ServiceWindowArgs)
            return await self.prometheus.latency_p95(args.service, args.window)
        if tool_name == "cpu_usage":
            assert isinstance(args, ServiceWindowArgs)
            return await self.prometheus.cpu_usage(args.service, args.window)
        if tool_name == "db_pool_usage":
            assert isinstance(args, ServiceWindowArgs)
            return await self.prometheus.db_pool_usage(args.service, args.window)
        if tool_name == "top_error_logs":
            assert isinstance(args, TopErrorLogsArgs)
            return await self.loki.top_error_logs(args.service, args.window, args.limit)
        if tool_name == "log_pattern_counts":
            assert isinstance(args, ServiceWindowArgs)
            return await self.loki.log_pattern_counts(args.service, args.window)
        if tool_name == "slow_traces":
            assert isinstance(args, SlowTracesArgs)
            return await self.tempo.slow_traces(args.service, args.window, args.min_ms, args.limit)
        raise ToolExecutionError("UNKNOWN_TOOL", f"Unhandled tool: {tool_name}")
