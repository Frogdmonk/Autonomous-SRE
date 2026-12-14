"""Scenario YAML loaders with strict ground-truth isolation.

`load_public_scenarios()` strips `ground_truth`, `effective_fixes`, and `ineffective_fixes`
so neither sim-controller nor the investigation agent can ever see scenario labels.
Only the evaluation harness should import `load_eval_scenarios()`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

SCENARIOS_DIR = Path(__file__).resolve().parent
CHAOS_SCENARIOS_DIR = SCENARIOS_DIR / "chaos"

FaultKind = Literal["latency", "error_rate", "db_down", "cpu_burn", "hang"]
RootCauseCategory = Literal[
    "slow_query",
    "bad_deployment",
    "database_unavailable",
    "resource_exhaustion",
    "dependency_failure",
    "unknown",
]


class FaultStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: Literal[
        "checkout-api",
        "payments-service",
        "inventory-service",
        "catalog-search-service",
        "cart-service",
        "shipping-service",
        "notifications-service",
        "sim-db",
    ]
    kind: FaultKind
    params: dict[str, Any] = Field(default_factory=dict)
    duration_seconds: int = Field(default=180, ge=1, le=300)


class PublicScenarioSpec(BaseModel):
    """Public view safe to expose to sim-controller (contains ZERO ground truth)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    fault_steps: list[FaultStep]
    expected_alerts: list[str] = Field(default_factory=list)
    variants: dict[str, list[FaultStep]] = Field(default_factory=dict)


class FixSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: str
    target_service: str


class GroundTruthSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root_cause_category: RootCauseCategory
    culprit_service: str
    key_signals: list[str] = Field(default_factory=list)


class EvalScenarioCase(BaseModel):
    """Evaluation-only scenario case including hidden ground truth."""

    model_config = ConfigDict(extra="forbid")

    scenario_name: str
    variant_name: str
    description: str
    fault_steps: list[FaultStep]
    expected_alerts: list[str]
    ground_truth: GroundTruthSpec
    effective_fixes: list[FixSpec]
    ineffective_fixes: list[FixSpec]


def load_public_scenarios(directory: Path | None = None) -> dict[str, PublicScenarioSpec]:
    base = directory or SCENARIOS_DIR
    result: dict[str, PublicScenarioSpec] = {}
    for path in sorted(base.glob("*.yml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        variants: dict[str, list[FaultStep]] = {}
        for var in raw.get("variants", []):
            variants[var["variant_name"]] = [FaultStep(**step) for step in var["fault_steps"]]
        spec = PublicScenarioSpec(
            name=raw["name"],
            description=raw["description"],
            fault_steps=[FaultStep(**step) for step in raw["fault_steps"]],
            expected_alerts=raw.get("expected_alerts", []),
            variants=variants,
        )
        result[spec.name] = spec
    return result


def load_eval_scenarios(directory: Path | None = None) -> list[EvalScenarioCase]:
    """HARNESS-ONLY loader returning all 25 scenario cases with hidden ground truth."""
    base = directory or SCENARIOS_DIR
    cases: list[EvalScenarioCase] = []
    for path in sorted(base.glob("*.yml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        base_gt = dict(raw["ground_truth"])
        effective = [FixSpec(**f) for f in raw.get("effective_fixes", [])]
        ineffective = [FixSpec(**f) for f in raw.get("ineffective_fixes", [])]
        variants = raw.get("variants", [])
        if not variants:
            cases.append(
                EvalScenarioCase(
                    scenario_name=raw["name"],
                    variant_name="base",
                    description=raw["description"],
                    fault_steps=[FaultStep(**s) for s in raw["fault_steps"]],
                    expected_alerts=raw.get("expected_alerts", []),
                    ground_truth=GroundTruthSpec(**base_gt),
                    effective_fixes=effective,
                    ineffective_fixes=ineffective,
                )
            )
            continue
        for var in variants:
            merged_gt = dict(base_gt)
            merged_gt.update(var.get("ground_truth_override", {}))
            cases.append(
                EvalScenarioCase(
                    scenario_name=raw["name"],
                    variant_name=var["variant_name"],
                    description=raw["description"],
                    fault_steps=[FaultStep(**s) for s in var["fault_steps"]],
                    expected_alerts=raw.get("expected_alerts", []),
                    ground_truth=GroundTruthSpec(**merged_gt),
                    effective_fixes=effective,
                    ineffective_fixes=ineffective,
                )
            )
    return cases


def load_chaos_scenarios(directory: Path | None = None) -> dict[str, PublicScenarioSpec]:
    """Load multi-fault cascading chaos scenarios from simulations/scenarios/chaos."""
    base = directory or CHAOS_SCENARIOS_DIR
    if not base.exists():
        return {}
    return load_public_scenarios(base)
