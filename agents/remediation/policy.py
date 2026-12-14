"""Deterministic remediation policy engine enforcing allowlist and safety invariants."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from agents.investigator.tools import get_topology_neighbourhood, load_topology
from agents.remediation.registry import RiskLevel, get_action_spec
from agents.remediation.schemas import (
    ALLOWLISTED_ACTION_ADAPTER,
    RemediationProposalDraft,
    compute_params_hash,
)


@dataclass
class PolicyDecision:
    accepted: bool
    reasons: list[str] = field(default_factory=list)
    params_hash: str = ""
    protected: bool = True
    risk_level: RiskLevel = "medium"
    normalized_params: dict[str, Any] = field(default_factory=dict)


def evaluate_proposal(
    proposal: RemediationProposalDraft,
    *,
    incident_primary_service: str,
    validated_hypotheses: list[dict[str, Any]],
    topology: dict[str, Any] | None = None,
    failed_action_keys: set[str] | None = None,
) -> PolicyDecision:
    """Deterministically validate a proposed remediation before any human ever sees it."""
    topo = topology if topology is not None else load_topology()
    reasons: list[str] = []

    spec = get_action_spec(proposal.action_type)
    if spec is None:
        return PolicyDecision(
            accepted=False,
            reasons=[f"Action type {proposal.action_type!r} is not in the fixed allowlist."],
            params_hash=compute_params_hash(
                proposal.action_type, proposal.target_service, proposal.params
            ),
        )

    # 1. Validate hypothesis linkage and category != unknown
    hyp_by_id = {str(h.get("id")): h for h in validated_hypotheses}
    ref_hyp = hyp_by_id.get(proposal.hypothesis_id)
    if ref_hyp is None:
        reasons.append(
            f"Proposal references unknown or unvalidated hypothesis_id {proposal.hypothesis_id!r}."
        )
    elif ref_hyp.get("category") == "unknown":
        reasons.append(
            "Hypothesis category is 'unknown'; policy requires escalation rather than action."
        )

    # 2. Validate discriminated-union action schema (forbids extra fields, bad values, injection)
    action_payload = {
        "action_type": proposal.action_type,
        "service": proposal.target_service,
        **proposal.params,
    }
    try:
        validated_action = ALLOWLISTED_ACTION_ADAPTER.validate_python(action_payload)
    except ValidationError as exc:
        reasons.append(
            f"Action arguments failed strict schema validation: {exc.errors()[0]['msg']}"
        )
        return PolicyDecision(
            accepted=False,
            reasons=reasons,
            params_hash=compute_params_hash(
                proposal.action_type, proposal.target_service, proposal.params
            ),
            protected=spec.protected,
            risk_level=spec.risk_level,
        )

    normalized_full = validated_action.model_dump(mode="json")
    normalized_params = {
        k: v for k, v in normalized_full.items() if k not in ("action_type", "service")
    }

    # 3. Target service must be in the incident's topology neighbourhood
    neighbourhood = set(get_topology_neighbourhood(incident_primary_service, topo))
    # Include indirect downstream dependencies (e.g., checkout-api -> payments-service -> sim-db)
    expanded = set(neighbourhood)
    for svc in list(neighbourhood):
        expanded.update(topo.get(svc, {}).get("dependencies", []))
    if proposal.target_service not in expanded:
        reasons.append(
            f"Target service {proposal.target_service!r} is outside incident topology "
            f"neighbourhood {sorted(expanded)}."
        )

    # 4. Action-specific allowlist checks against topology metadata
    svc_meta = topo.get(proposal.target_service, {})
    if proposal.action_type == "rollback_deployment":
        allowed_versions = set(svc_meta.get("previous_versions", []))
        default_v = svc_meta.get("default_version")
        if default_v:
            allowed_versions.add(default_v)
        target_ver = normalized_params.get("target_version")
        if target_ver not in allowed_versions:
            reasons.append(
                f"target_version {target_ver!r} is not a recorded previous version for "
                f"{proposal.target_service} ({sorted(allowed_versions)})."
            )

    if proposal.action_type == "toggle_feature_flag":
        allowed_flags = set(svc_meta.get("feature_flags", []))
        flag_name = normalized_params.get("flag")
        if flag_name not in allowed_flags:
            reasons.append(
                f"Feature flag {flag_name!r} is not registered for {proposal.target_service} "
                f"({sorted(allowed_flags)})."
            )

    # 5. Require an explicit, actionable rollback plan for every remediation proposal
    rb_clean = (proposal.rollback_plan or "").strip()
    if len(rb_clean) < 10 or rb_clean.lower() in ("none", "n/a", "na", "null"):
        reasons.append(
            "Rollback plan of at least 10 characters is required for every remediation proposal."
        )

    # 6. Exclude previously failed remediation actions during retry loop
    p_hash = compute_params_hash(proposal.action_type, proposal.target_service, normalized_params)
    action_key = f"{proposal.action_type}:{proposal.target_service}:{p_hash[:12]}"
    if failed_action_keys and action_key in failed_action_keys:
        reasons.append("This exact remediation action already failed verification on this run.")

    return PolicyDecision(
        accepted=len(reasons) == 0,
        reasons=reasons,
        params_hash=p_hash,
        protected=spec.protected,
        risk_level=spec.risk_level,
        normalized_params=normalized_params,
    )
