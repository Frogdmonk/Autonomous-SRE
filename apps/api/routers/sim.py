"""Controlled simulation proxy endpoints (state, fault injection, and 1-click agent test)."""

from __future__ import annotations

import asyncio
import logging
import random
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from apps.api.audit import write_audit
from apps.api.db import get_db, get_session_factory
from apps.api.errors import ApiError
from apps.api.job_queue import enqueue_job
from apps.api.models import AgentRun, Incident
from apps.api.workflow_runner import WorkflowService
from integrations.sim_controller.client import SimControllerClient, SimControllerError
from simulations.scenarios.loader import load_public_scenarios

router = APIRouter(prefix="/sim", tags=["simulation"])

KnownSimService = Literal[
    "checkout-api",
    "payments-service",
    "inventory-service",
    "catalog-search-service",
    "cart-service",
    "shipping-service",
    "notifications-service",
    "sim-db",
]
SimFaultKind = Literal["latency", "error_rate", "db_down", "cpu_burn", "hang"]

CORE_SCENARIOS = (
    "high_latency",
    "http_5xx_spike",
    "db_connection_failure",
    "cpu_pressure",
    "dependency_failure",
)

FAULT_META: dict[SimFaultKind, tuple[str, str]] = {
    "latency": ("HighLatencyP95", "warning"),
    "error_rate": ("HighErrorRate", "critical"),
    "db_down": ("DatabaseConnectionErrors", "critical"),
    "cpu_burn": ("HighCPU", "warning"),
    "hang": ("DependencyTimeouts", "critical"),
}


class ScenarioTriggerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variant: str | None = None


class LaunchFaultBody(BaseModel):
    """Inject a preset, random, or custom fault and immediately launch the agent."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["random", "scenario", "custom"] = "random"
    scenario: str | None = None
    service: KnownSimService | None = None
    kind: SimFaultKind | None = None
    duration_seconds: int = Field(default=240, ge=30, le=300)
    auto_investigate: bool = True


def _sim_client(request: Request) -> SimControllerClient:
    cfg = request.app.state.settings
    return SimControllerClient(cfg.sim_controller_url, cfg.sim_controller_token)


def _get_workflow_service(request: Request) -> WorkflowService:
    svc = getattr(request.app.state, "workflow_service", None)
    if svc is None:
        svc = WorkflowService(
            settings=request.app.state.settings,
            session_factory=get_session_factory(),
        )
        request.app.state.workflow_service = svc
    return svc


@router.get("/state")
async def get_sim_state(request: Request) -> dict[str, Any]:
    try:
        return await _sim_client(request).get_state()
    except SimControllerError as exc:
        raise ApiError(
            "SIM_CONTROLLER_ERROR",
            str(exc),
            status_code=exc.status_code or 502,
        ) from exc


@router.get("/scenarios")
async def list_sim_scenarios() -> dict[str, Any]:
    public = load_public_scenarios()
    return {
        "scenarios": [
            {
                "name": s.name,
                "description": s.description,
                "expected_alerts": s.expected_alerts,
                "variants": sorted(s.variants.keys()),
            }
            for s in public.values()
        ]
    }


@router.post("/scenarios/{name}/trigger")
async def trigger_sim_scenario(
    name: str,
    request: Request,
    body: ScenarioTriggerBody | None = None,
) -> dict[str, Any]:
    public = load_public_scenarios()
    if name not in public:
        raise ApiError("UNKNOWN_SCENARIO", f"Unknown scenario {name!r}", status_code=404)
    try:
        return await _sim_client(request).trigger_scenario(
            name, variant=body.variant if body else None
        )
    except SimControllerError as exc:
        raise ApiError(
            "SIM_CONTROLLER_ERROR",
            str(exc),
            status_code=exc.status_code or 502,
        ) from exc


@router.post("/launch")
async def launch_fault_and_investigate(
    body: LaunchFaultBody,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Inject a live fault into a microservice, wait briefly for telemetry, and launch the agent."""
    sim = _sim_client(request)
    public = load_public_scenarios()

    primary_service = "inventory-service"
    severity = "warning"
    title = ""
    fault_label = ""

    try:
        if body.mode == "custom":
            if not body.service or not body.kind:
                raise ApiError(
                    "INVALID_CUSTOM_FAULT",
                    "Custom fault requires both 'service' and 'kind'",
                    status_code=400,
                )
            await sim.inject_fault(
                body.service,
                body.kind,
                duration_seconds=body.duration_seconds,
            )
            primary_service = "payments-service" if body.service == "sim-db" else body.service
            alert_name, severity = FAULT_META[body.kind]
            title = f"{alert_name} on {body.service} (injected {body.kind})"
            fault_label = f"{body.kind} on {body.service}"
        else:
            chosen = (
                body.scenario
                if (body.mode == "scenario" and body.scenario)
                else random.choice(CORE_SCENARIOS)
            )
            if chosen not in public:
                raise ApiError("UNKNOWN_SCENARIO", f"Unknown scenario {chosen!r}", status_code=404)
            spec = public[chosen]
            await sim.trigger_scenario(chosen)
            primary_service = spec.fault_steps[0].service if spec.fault_steps else "checkout-api"
            alert_name = spec.expected_alerts[0] if spec.expected_alerts else chosen
            severity = (
                "critical"
                if alert_name in ("HighErrorRate", "DatabaseConnectionErrors", "DependencyTimeouts")
                else "warning"
            )
            title = f"{alert_name} on {primary_service} ({chosen})"
            fault_label = chosen
    except SimControllerError as exc:
        raise ApiError(
            "SIM_CONTROLLER_ERROR",
            str(exc),
            status_code=exc.status_code or 502,
        ) from exc

    # Wait briefly so live loadgen traffic emits real metrics, logs, and slow traces
    await asyncio.sleep(4.5)

    inc = Incident(
        title=title,
        primary_service=primary_service,
        severity=severity,
        status="open",
    )
    db.add(inc)
    db.flush()
    write_audit(
        db,
        event="incident.opened",
        actor="fault-simulator",
        actor_type="system",
        incident_id=inc.id,
        payload={"fault": fault_label, "primary_service": primary_service},
    )

    run_id: str | None = None
    use_durable_queue = bool(getattr(request.app.state, "job_worker_active", False))
    if body.auto_investigate:
        run = AgentRun(incident_id=inc.id, status="queued")
        db.add(run)
        db.flush()
        run_id = str(run.id)
        if use_durable_queue:
            enqueue_job(
                db,
                job_type="investigate",
                incident_id=inc.id,
                run_id=run.id,
                payload={"primary_service": primary_service, "fault": fault_label},
            )

    db.commit()
    db.refresh(inc)

    if severity == "critical":
        logging.getLogger("apps.api.sim").critical(
            "Incident reported on %s: %s", inc.primary_service, inc.title
        )
        from integrations.twilio_voice import place_oncall_alert_call

        await place_oncall_alert_call(
            db,
            request.app.state.settings,
            incident_id=inc.id,
            trigger_reason="critical_incident",
            incident_title=inc.title,
            service=inc.primary_service,
            message=f"Critical fault injected on {inc.primary_service}: {inc.title}",
        )

    if run_id is not None and not use_durable_queue:
        svc = _get_workflow_service(request)
        r_uuid = uuid.UUID(run_id)
        i_uuid = inc.id

        async def _run_bg() -> None:
            try:
                await svc.start_run(i_uuid, r_uuid)
            except Exception as exc:
                with get_session_factory()() as err_db:
                    r_row = err_db.get(AgentRun, r_uuid)
                    if r_row is not None:
                        r_row.status = "failed"
                        r_row.error_message = str(exc)
                        r_row.finished_at = datetime.now(UTC)
                    err_db.commit()

        asyncio.create_task(_run_bg())

    return {
        "incident_id": str(inc.id),
        "run_id": run_id,
        "title": inc.title,
        "primary_service": primary_service,
        "fault": fault_label,
    }


@router.post("/reset")
async def reset_sim(request: Request) -> dict[str, Any]:
    try:
        res = await _sim_client(request).reset()
    except SimControllerError as exc:
        raise ApiError(
            "SIM_CONTROLLER_ERROR",
            str(exc),
            status_code=exc.status_code or 502,
        ) from exc

    # Best-effort reset of local_obs rolling buffers so sequential evals stay isolated
    prom_url = request.app.state.settings.prometheus_url.rstrip("/")
    try:
        import httpx

        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            await client.post(f"{prom_url}/api/observability/reset")
    except Exception:
        pass
    return res
