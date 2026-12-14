"""Fixed allowlist action registry: the ONLY vocabulary of actions the agent may propose."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

RiskLevel = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class ActionSpec:
    action_type: str
    protected: bool
    risk_level: RiskLevel
    timeout_seconds: int
    idempotent: bool
    verification_spec: str
    rollback_spec: str


ACTION_REGISTRY: dict[str, ActionSpec] = {
    "restart_service": ActionSpec(
        action_type="restart_service",
        protected=True,
        risk_level="medium",
        timeout_seconds=10,
        idempotent=True,
        verification_spec=(
            "Verify originating alert clears and error/latency metrics return "
            "within 1.5x baseline for 3 checks."
        ),
        rollback_spec="Stateless simulated restart; previous counters and faults recorded.",
    ),
    "rollback_deployment": ActionSpec(
        action_type="rollback_deployment",
        protected=True,
        risk_level="high",
        timeout_seconds=10,
        idempotent=True,
        verification_spec=(
            "Verify app_info reports target_version and error/latency recover for 3 checks."
        ),
        rollback_spec="Roll forward to the recorded previous_version via a new approved proposal.",
    ),
    "scale_service": ActionSpec(
        action_type="scale_service",
        protected=True,
        risk_level="medium",
        timeout_seconds=10,
        idempotent=True,
        verification_spec=(
            "Verify service_replicas matches target and latency/CPU recover for 3 checks."
        ),
        rollback_spec="Restore previous replica count recorded in execution.previous_state.",
    ),
    "clear_cache": ActionSpec(
        action_type="clear_cache",
        protected=True,
        risk_level="low",
        timeout_seconds=10,
        idempotent=True,
        verification_spec="Verify cache clear counter increments and downstream metrics normalize.",
        rollback_spec="Cache repopulates lazily; no rollback needed.",
    ),
    "toggle_feature_flag": ActionSpec(
        action_type="toggle_feature_flag",
        protected=True,
        risk_level="medium",
        timeout_seconds=10,
        idempotent=True,
        verification_spec=(
            "Verify feature flag state updates and originating alert clears for 3 checks."
        ),
        rollback_spec="Restore previous boolean flag value recorded in execution.previous_state.",
    ),
    "get_service_status": ActionSpec(
        action_type="get_service_status",
        protected=False,
        risk_level="low",
        timeout_seconds=5,
        idempotent=True,
        verification_spec="Read-only inspection.",
        rollback_spec="Not applicable (read-only).",
    ),
    "run_health_check": ActionSpec(
        action_type="run_health_check",
        protected=False,
        risk_level="low",
        timeout_seconds=5,
        idempotent=True,
        verification_spec="Read-only health check.",
        rollback_spec="Not applicable (read-only).",
    ),
}


def get_action_spec(action_type: str) -> ActionSpec | None:
    return ACTION_REGISTRY.get(action_type)
