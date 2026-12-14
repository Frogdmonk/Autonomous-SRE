"""sim-controller: token-protected fault trigger and simulated remediation control plane.

Strictly isolated from ground truth. Never mounts docker.sock or executes shell commands.
"""

from __future__ import annotations

import hmac
import os
from typing import Any, Literal

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from simulations.scenarios.loader import load_public_scenarios

KnownService = Literal[
    "checkout-api",
    "payments-service",
    "inventory-service",
    "catalog-search-service",
    "cart-service",
    "shipping-service",
    "notifications-service",
    "sim-db",
]

APP_SERVICES: tuple[str, ...] = (
    "checkout-api",
    "payments-service",
    "inventory-service",
    "catalog-search-service",
    "cart-service",
    "shipping-service",
    "notifications-service",
)

DB_DEPENDENT_SERVICES: tuple[str, ...] = (
    "payments-service",
    "inventory-service",
    "catalog-search-service",
    "cart-service",
    "shipping-service",
    "notifications-service",
)

DEFAULT_SERVICE_URLS: dict[str, str] = {
    "checkout-api": os.environ.get("CHECKOUT_API_URL", "http://checkout-api:8101"),
    "payments-service": os.environ.get("PAYMENTS_SERVICE_URL", "http://payments-service:8102"),
    "inventory-service": os.environ.get("INVENTORY_SERVICE_URL", "http://inventory-service:8103"),
    "catalog-search-service": os.environ.get(
        "CATALOG_SEARCH_URL", "http://catalog-search-service:8104"
    ),
    "cart-service": os.environ.get("CART_SERVICE_URL", "http://cart-service:8105"),
    "shipping-service": os.environ.get("SHIPPING_SERVICE_URL", "http://shipping-service:8106"),
    "notifications-service": os.environ.get(
        "NOTIFICATIONS_SERVICE_URL", "http://notifications-service:8107"
    ),
}


class TriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variant: str | None = None


class RollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_version: str


class ScaleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replicas: int = Field(ge=1, le=5)


class FlagRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    flag: str
    enabled: bool


class CustomFaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: KnownService
    kind: Literal["latency", "error_rate", "db_down", "cpu_burn", "hang"]
    params: dict[str, Any] = Field(default_factory=dict)
    duration_seconds: int = Field(default=240, ge=10, le=300)


def _verify_token(authorization: str | None) -> None:
    expected = os.environ.get("SIM_CONTROLLER_TOKEN", "change-me-locally")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid bearer token")


def create_controller_app(
    *,
    service_urls: dict[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    app = FastAPI(title="sim-controller (simulated infrastructure control plane)")
    urls = dict(service_urls or DEFAULT_SERVICE_URLS)
    scenarios = load_public_scenarios()

    def _default_app_mirror() -> dict[str, Any]:
        return {
            "version": "v1.4.0",
            "previous_version": "v1.3.9",
            "replicas": 2,
            "restart_count": 0,
            "cache_clear_count": 0,
            "feature_flags": {},
            "active_faults": {},
        }

    # Track in-memory service state mirror (including sim-db which is not an HTTP service)
    state_mirror: dict[str, dict[str, Any]] = {
        **{svc: _default_app_mirror() for svc in APP_SERVICES},
        "sim-db": {
            "version": "pg16",
            "previous_version": "pg16",
            "replicas": 1,
            "restart_count": 0,
            "cache_clear_count": 0,
            "feature_flags": {},
            "active_faults": {},
        },
    }

    def _headers() -> dict[str, str]:
        tok = os.environ.get("SIM_CONTROLLER_TOKEN", "change-me-locally")
        return {"Authorization": f"Bearer {tok}"}

    async def _post_service(service: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if service not in urls:
            return state_mirror[service]
        try:
            async with httpx.AsyncClient(
                timeout=5.0, transport=transport, trust_env=False
            ) as client:
                resp = await client.post(
                    f"{urls[service]}{path}",
                    json=payload,
                    headers=_headers(),
                )
                resp.raise_for_status()
                data: dict[str, Any] = resp.json()
                state_mirror[service] = data
                return data
        except Exception as exc:
            return {"service": service, "mirror": state_mirror[service], "warning": str(exc)}

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "scenarios": sorted(scenarios.keys())}

    @app.get("/state")
    async def get_state(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _verify_token(authorization)
        # Refresh live snapshots from running microservices for current faults/versions
        for svc in APP_SERVICES:
            if svc in urls:
                try:
                    async with httpx.AsyncClient(
                        timeout=2.0, transport=transport, trust_env=False
                    ) as client:
                        resp = await client.get(f"{urls[svc]}/internal/state", headers=_headers())
                        if resp.status_code == 200:
                            state_mirror[svc] = resp.json()
                except Exception:
                    pass
        return {"services": state_mirror}

    @app.post("/faults/inject")
    async def inject_custom_fault(
        req: CustomFaultRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_token(authorization)
        applied: list[dict[str, Any]] = []
        if req.service == "sim-db" or req.kind == "db_down":
            state_mirror["sim-db"]["active_faults"]["db_down"] = {"kind": "db_down"}
            targets: tuple[str, ...] = (
                DB_DEPENDENT_SERVICES if req.service == "sim-db" else (req.service,)
            )
            for tgt in targets:
                res = await _post_service(
                    tgt,
                    "/internal/fault",
                    {
                        "kind": "db_down",
                        "params": req.params,
                        "duration_seconds": req.duration_seconds,
                        "scenario_name": "custom_fault",
                    },
                )
                state_mirror[tgt].setdefault("active_faults", {})["db_down"] = {
                    "kind": "db_down",
                    "params": req.params,
                    "duration_seconds": req.duration_seconds,
                }
                applied.append({"service": tgt, "kind": "db_down", "result": res})
        else:
            params = dict(req.params)
            if req.kind == "latency" and "delay_seconds" not in params:
                params["delay_seconds"] = 1.6
            elif req.kind == "error_rate":
                params.setdefault("rate", 0.65)
                params.setdefault("version", "v1.4.2")
            elif req.kind == "cpu_burn":
                params.setdefault("duty_cycle", 0.9)
            elif req.kind == "hang":
                params.setdefault("delay_seconds", 6.0)
            res = await _post_service(
                req.service,
                "/internal/fault",
                {
                    "kind": req.kind,
                    "params": params,
                    "duration_seconds": req.duration_seconds,
                    "scenario_name": "custom_fault",
                },
            )
            state_mirror[req.service].setdefault("active_faults", {})[req.kind] = {
                "kind": req.kind,
                "params": params,
                "duration_seconds": req.duration_seconds,
            }
            applied.append({"service": req.service, "kind": req.kind, "result": res})

        return {
            "service": req.service,
            "kind": req.kind,
            "duration_seconds": req.duration_seconds,
            "applied": applied,
        }

    @app.get("/scenarios")
    async def list_scenarios(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _verify_token(authorization)
        return {
            "scenarios": [
                {
                    "name": s.name,
                    "description": s.description,
                    "expected_alerts": s.expected_alerts,
                    "variants": sorted(s.variants.keys()),
                }
                for s in scenarios.values()
            ]
        }

    @app.post("/scenarios/{name}/trigger")
    async def trigger_scenario(
        name: str,
        body: TriggerRequest | None = None,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_token(authorization)
        spec = scenarios.get(name)
        if spec is None:
            raise HTTPException(status_code=404, detail=f"Unknown scenario: {name}")

        steps = spec.fault_steps
        variant_name = "base"
        if body and body.variant:
            if body.variant not in spec.variants:
                raise HTTPException(status_code=404, detail=f"Unknown variant: {body.variant}")
            steps = spec.variants[body.variant]
            variant_name = body.variant

        applied: list[dict[str, Any]] = []
        for step in steps:
            if step.kind == "db_down":
                state_mirror["sim-db"]["active_faults"]["db_down"] = {"kind": "db_down"}
            res = await _post_service(
                step.service,
                "/internal/fault",
                {
                    "kind": step.kind,
                    "params": step.params,
                    "duration_seconds": step.duration_seconds,
                    "scenario_name": name,
                },
            )
            state_mirror[step.service].setdefault("active_faults", {})[step.kind] = {
                "kind": step.kind,
                "params": step.params,
                "duration_seconds": step.duration_seconds,
            }
            applied.append({"service": step.service, "kind": step.kind, "result": res})

        return {
            "scenario": name,
            "variant": variant_name,
            "description": spec.description,
            "applied": applied,
        }

    @app.post("/reset")
    async def reset_all(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _verify_token(authorization)
        results: dict[str, Any] = {}
        for svc in APP_SERVICES:
            results[svc] = await _post_service(svc, "/internal/remediate", {"action": "reset"})
            state_mirror[svc]["active_faults"] = {}
            state_mirror[svc]["version"] = "v1.4.0"
            state_mirror[svc]["replicas"] = 2
            state_mirror[svc]["feature_flags"] = {}
        state_mirror["sim-db"]["active_faults"] = {}
        results["sim-db"] = state_mirror["sim-db"]
        return {"status": "reset", "services": results}

    @app.post("/services/{name}/restart")
    async def restart_service(
        name: KnownService,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_token(authorization)
        previous = dict(state_mirror[name])
        if name == "sim-db":
            state_mirror["sim-db"]["restart_count"] += 1
            state_mirror["sim-db"]["active_faults"].pop("db_down", None)
            # Restarting sim-db clears db_down faults on dependent services
            for dep in DB_DEPENDENT_SERVICES:
                await _post_service(dep, "/internal/remediate", {"action": "restart"})
                state_mirror[dep]["active_faults"].pop("db_down", None)
            return {
                "action": "restart_service",
                "service": name,
                "previous_state": previous,
                "current_state": state_mirror[name],
            }

        res = await _post_service(name, "/internal/remediate", {"action": "restart"})
        state_mirror[name]["restart_count"] = state_mirror[name].get("restart_count", 0) + 1
        for transient in ("cpu_burn", "hang", "db_down"):
            state_mirror[name]["active_faults"].pop(transient, None)
        return {
            "action": "restart_service",
            "service": name,
            "previous_state": previous,
            "current_state": res,
        }

    @app.post("/services/{name}/rollback")
    async def rollback_service(
        name: KnownService,
        req: RollbackRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_token(authorization)
        previous = dict(state_mirror[name])
        if name == "sim-db":
            raise HTTPException(status_code=400, detail="sim-db does not support rollback")
        res = await _post_service(
            name,
            "/internal/remediate",
            {"action": "rollback", "target_version": req.target_version},
        )
        state_mirror[name]["previous_version"] = state_mirror[name]["version"]
        state_mirror[name]["version"] = req.target_version
        for deploy_fault in ("error_rate", "latency"):
            state_mirror[name]["active_faults"].pop(deploy_fault, None)
        return {
            "action": "rollback_deployment",
            "service": name,
            "target_version": req.target_version,
            "previous_state": previous,
            "current_state": res,
        }

    @app.post("/services/{name}/scale")
    async def scale_service(
        name: KnownService,
        req: ScaleRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_token(authorization)
        previous = dict(state_mirror[name])
        res = await _post_service(
            name,
            "/internal/remediate",
            {"action": "scale", "replicas": req.replicas},
        )
        state_mirror[name]["replicas"] = req.replicas
        return {
            "action": "scale_service",
            "service": name,
            "replicas": req.replicas,
            "previous_state": previous,
            "current_state": res,
        }

    @app.post("/services/{name}/cache/clear")
    async def clear_cache(
        name: KnownService,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_token(authorization)
        previous = dict(state_mirror[name])
        res = await _post_service(name, "/internal/remediate", {"action": "cache_clear"})
        state_mirror[name]["cache_clear_count"] = state_mirror[name].get("cache_clear_count", 0) + 1
        return {
            "action": "clear_cache",
            "service": name,
            "previous_state": previous,
            "current_state": res,
        }

    @app.post("/services/{name}/flags")
    async def toggle_flag(
        name: KnownService,
        req: FlagRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_token(authorization)
        previous = dict(state_mirror[name])
        res = await _post_service(
            name,
            "/internal/remediate",
            {"action": "flag", "flag": req.flag, "enabled": req.enabled},
        )
        state_mirror[name].setdefault("feature_flags", {})[req.flag] = req.enabled
        return {
            "action": "toggle_feature_flag",
            "service": name,
            "flag": req.flag,
            "enabled": req.enabled,
            "previous_state": previous,
            "current_state": res,
        }

    return app


app = create_controller_app()
