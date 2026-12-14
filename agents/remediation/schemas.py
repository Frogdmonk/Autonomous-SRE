"""Strict Pydantic discriminated-union schemas for allowlisted remediation actions."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from integrations.telemetry_types import KnownService

AppService = Literal[
    "checkout-api",
    "payments-service",
    "inventory-service",
    "catalog-search-service",
    "cart-service",
    "shipping-service",
    "notifications-service",
]


class RestartServiceAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: Literal["restart_service"] = "restart_service"
    service: KnownService


class RollbackDeploymentAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: Literal["rollback_deployment"] = "rollback_deployment"
    service: AppService
    target_version: str = Field(pattern=r"^v\d+\.\d+\.\d+$")


class ScaleServiceAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: Literal["scale_service"] = "scale_service"
    service: AppService
    replicas: int = Field(ge=1, le=5)


class ClearCacheAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: Literal["clear_cache"] = "clear_cache"
    service: AppService


class ToggleFeatureFlagAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: Literal["toggle_feature_flag"] = "toggle_feature_flag"
    service: AppService
    flag: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    enabled: bool


class GetServiceStatusAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: Literal["get_service_status"] = "get_service_status"
    service: KnownService


class RunHealthCheckAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: Literal["run_health_check"] = "run_health_check"
    service: AppService


AllowlistedAction = Annotated[
    RestartServiceAction
    | RollbackDeploymentAction
    | ScaleServiceAction
    | ClearCacheAction
    | ToggleFeatureFlagAction
    | GetServiceStatusAction
    | RunHealthCheckAction,
    Field(discriminator="action_type"),
]

ALLOWLISTED_ACTION_ADAPTER: TypeAdapter[AllowlistedAction] = TypeAdapter(AllowlistedAction)


class RemediationProposalDraft(BaseModel):
    """Typed LLM output for a single proposed remediation (data only, never a tool call)."""

    model_config = ConfigDict(extra="forbid")

    hypothesis_id: str
    action_type: str
    target_service: str
    params: dict[str, Any] = Field(default_factory=dict)
    rationale: str = Field(min_length=5)
    expected_outcome: str = Field(min_length=5)
    rollback_plan: str = Field(min_length=3)


class RemediationProposalBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposals: list[RemediationProposalDraft] = Field(default_factory=list, max_length=3)
    escalate: bool = False
    escalation_reason: str = ""


def compute_params_hash(action_type: str, target_service: str, params: dict[str, Any]) -> str:
    canonical = json.dumps(
        {
            "action_type": action_type,
            "target_service": target_service,
            "params": params,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def compute_idempotency_key(
    incident_id: str,
    proposal_id: str,
    action_type: str,
    params_hash: str,
) -> str:
    raw = f"{incident_id}|{proposal_id}|{action_type}|{params_hash}".encode()
    return hashlib.sha256(raw).hexdigest()
