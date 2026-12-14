"""In-process fault injection and simulated remediation state with hard auto-expiry."""

from __future__ import annotations

import hmac
import math
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

FaultKind = Literal["latency", "error_rate", "db_down", "cpu_burn", "hang"]

MAX_FAULT_DURATION_SECONDS = 300
MAX_CPU_BURN_SECONDS = 120


@dataclass
class ActiveFault:
    kind: FaultKind
    params: dict[str, Any]
    expires_at: float
    scenario_name: str | None = None

    def is_expired(self, now: float | None = None) -> bool:
        return (now if now is not None else time.monotonic()) >= self.expires_at


@dataclass
class FaultState:
    service_name: str
    version: str = "v1.4.0"
    previous_version: str = "v1.3.9"
    replicas: int = 2
    restart_count: int = 0
    cache_clear_count: int = 0
    feature_flags: dict[str, bool] = field(default_factory=dict)
    _faults: dict[FaultKind, ActiveFault] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _cpu_stop_event: threading.Event = field(default_factory=threading.Event)
    _cpu_thread: threading.Thread | None = None

    def set_fault(
        self,
        kind: FaultKind,
        params: dict[str, Any] | None = None,
        duration_seconds: int = 120,
        scenario_name: str | None = None,
    ) -> dict[str, Any]:
        capped = min(
            max(1, duration_seconds),
            MAX_CPU_BURN_SECONDS if kind == "cpu_burn" else MAX_FAULT_DURATION_SECONDS,
        )
        now = time.monotonic()
        fault_params = dict(params or {})
        with self._lock:
            self._faults[kind] = ActiveFault(
                kind=kind,
                params=fault_params,
                expires_at=now + capped,
                scenario_name=scenario_name,
            )
            if kind == "error_rate" and "version" in fault_params:
                self.previous_version = self.version
                self.version = str(fault_params["version"])
            if kind == "cpu_burn":
                self._start_cpu_burn_locked(capped, float(fault_params.get("duty_cycle", 0.9)))
        return self.snapshot()

    def _start_cpu_burn_locked(self, duration_seconds: int, duty_cycle: float) -> None:
        self._stop_cpu_burn_locked()
        stop_event = threading.Event()
        self._cpu_stop_event = stop_event
        clamped_duty = min(max(duty_cycle, 0.1), 0.95)
        deadline = time.monotonic() + min(duration_seconds, MAX_CPU_BURN_SECONDS)

        def _burn() -> None:
            period = 0.05
            busy = period * clamped_duty
            idle = period - busy
            while not stop_event.is_set() and time.monotonic() < deadline:
                end_busy = time.monotonic() + busy
                acc = 0.0
                while time.monotonic() < end_busy and not stop_event.is_set():
                    acc += math.sqrt(12345.6789)
                if idle > 0 and not stop_event.is_set():
                    stop_event.wait(idle)

        thread = threading.Thread(target=_burn, name=f"cpu-burn-{self.service_name}", daemon=True)
        self._cpu_thread = thread
        thread.start()

    def _stop_cpu_burn_locked(self) -> None:
        self._cpu_stop_event.set()
        self._cpu_thread = None

    def get_fault(self, kind: FaultKind) -> ActiveFault | None:
        now = time.monotonic()
        with self._lock:
            fault = self._faults.get(kind)
            if fault is None:
                return None
            if fault.is_expired(now):
                del self._faults[kind]
                if kind == "cpu_burn":
                    self._stop_cpu_burn_locked()
                return None
            return fault

    def clear_fault(self, kind: FaultKind | None = None) -> None:
        with self._lock:
            if kind is None:
                self._faults.clear()
                self._stop_cpu_burn_locked()
            else:
                self._faults.pop(kind, None)
                if kind == "cpu_burn":
                    self._stop_cpu_burn_locked()

    def reset(self, default_version: str = "v1.4.0") -> dict[str, Any]:
        with self._lock:
            self._faults.clear()
            self._stop_cpu_burn_locked()
            self.version = default_version
            self.previous_version = "v1.3.9"
            self.replicas = 2
            self.feature_flags.clear()
        return self.snapshot()

    def apply_restart(self) -> dict[str, Any]:
        """Restart clears transient runtime faults (cpu_burn, hang, db_down).

        Does NOT fix a bad deployment version or slow-query regression unless rolled back.
        """
        with self._lock:
            self.restart_count += 1
            for transient in ("cpu_burn", "hang", "db_down"):
                self._faults.pop(transient, None)
            self._stop_cpu_burn_locked()
        return self.snapshot()

    def apply_rollback(self, target_version: str) -> dict[str, Any]:
        """Rollback reverts version and clears deployment/query regressions."""
        with self._lock:
            self.previous_version = self.version
            self.version = target_version
            for deploy_fault in ("error_rate", "latency"):
                self._faults.pop(deploy_fault, None)
        return self.snapshot()

    def apply_scale(self, replicas: int) -> dict[str, Any]:
        with self._lock:
            self.replicas = replicas
        return self.snapshot()

    def apply_cache_clear(self) -> dict[str, Any]:
        with self._lock:
            self.cache_clear_count += 1
        return self.snapshot()

    def apply_flag(self, flag: str, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.feature_flags[flag] = enabled
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            expired = [k for k, v in self._faults.items() if v.is_expired(now)]
            for k in expired:
                del self._faults[k]
                if k == "cpu_burn":
                    self._stop_cpu_burn_locked()
            active = {
                k: {
                    "kind": v.kind,
                    "params": v.params,
                    "remaining_seconds": round(max(0.0, v.expires_at - now), 2),
                    "expires_at_utc": (
                        datetime.now(UTC) + timedelta(seconds=max(0.0, v.expires_at - now))
                    ).isoformat(),
                }
                for k, v in self._faults.items()
            }
            return {
                "service": self.service_name,
                "version": self.version,
                "previous_version": self.previous_version,
                "replicas": self.replicas,
                "restart_count": self.restart_count,
                "cache_clear_count": self.cache_clear_count,
                "feature_flags": dict(self.feature_flags),
                "active_faults": active,
            }


class FaultCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: FaultKind
    params: dict[str, Any] = Field(default_factory=dict)
    duration_seconds: int = Field(default=120, ge=1, le=MAX_FAULT_DURATION_SECONDS)
    scenario_name: str | None = None


class RemediateCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["restart", "rollback", "scale", "cache_clear", "flag", "reset"]
    target_version: str | None = None
    replicas: int | None = Field(default=None, ge=1, le=5)
    flag: str | None = None
    enabled: bool | None = None


def _verify_bearer(authorization: str | None) -> None:
    expected = os.environ.get("SIM_CONTROLLER_TOKEN", "change-me-locally")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")
    token = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid bearer token")


def create_internal_router(
    fault_state: FaultState,
    *,
    on_cache_clear: Any | None = None,
    on_state_change: Any | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/internal", tags=["internal"])

    @router.post("/fault")
    async def inject_fault(
        cmd: FaultCommand,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_bearer(authorization)
        snap = fault_state.set_fault(
            kind=cmd.kind,
            params=cmd.params,
            duration_seconds=cmd.duration_seconds,
            scenario_name=cmd.scenario_name,
        )
        if on_state_change:
            on_state_change(fault_state)
        return snap

    @router.post("/remediate")
    async def apply_remediation(
        cmd: RemediateCommand,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_bearer(authorization)
        if cmd.action == "restart":
            snap = fault_state.apply_restart()
        elif cmd.action == "rollback":
            snap = fault_state.apply_rollback(cmd.target_version or fault_state.previous_version)
        elif cmd.action == "scale":
            snap = fault_state.apply_scale(cmd.replicas or fault_state.replicas)
        elif cmd.action == "cache_clear":
            snap = fault_state.apply_cache_clear()
            if on_cache_clear:
                on_cache_clear()
        elif cmd.action == "flag":
            if not cmd.flag or cmd.enabled is None:
                raise HTTPException(status_code=400, detail="flag and enabled are required")
            snap = fault_state.apply_flag(cmd.flag, cmd.enabled)
        elif cmd.action == "reset":
            snap = fault_state.reset()
            if on_cache_clear:
                on_cache_clear()
        else:
            raise HTTPException(status_code=400, detail="Unsupported remediation action")

        if on_state_change:
            on_state_change(fault_state)
        return snap

    @router.get("/state")
    async def get_state(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _verify_bearer(authorization)
        return fault_state.snapshot()

    return router
