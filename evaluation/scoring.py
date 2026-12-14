"""Deterministic scoring functions for the 25-scenario end-to-end evaluation harness."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from simulations.scenarios.loader import EvalScenarioCase


@dataclass
class ScenarioScore:
    scenario_name: str
    variant_name: str
    correct_category: bool
    correct_culprit: bool
    top1_exact_match: bool
    citation_valid: bool
    key_signal_recall: float
    tool_success_rate: float
    recovery_correct: bool | None
    completed: bool
    investigation_latency_s: float | None
    e2e_latency_s: float | None
    failure_reason: str | None = None


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    rank = (p / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(ordered[low], 3)
    weight = rank - low
    return round(ordered[low] * (1.0 - weight) + ordered[high] * weight, 3)


def check_citation_validity(
    hypotheses: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> bool:
    """100% gate: every cited supporting/contradicting ID must exist in collected evidence."""
    valid_ids = {str(e.get("id")) for e in evidence}
    if not hypotheses:
        return False
    for hyp in hypotheses:
        category = hyp.get("category")
        sup = list(hyp.get("supporting_evidence_ids") or [])
        con = list(hyp.get("contradicting_evidence_ids") or [])
        if category != "unknown" and not sup:
            return False
        for eid in sup + con:
            if eid not in valid_ids:
                return False
    return True


def compute_key_signal_recall(
    key_signals: list[str],
    top_hypothesis: dict[str, Any] | None,
    evidence: list[dict[str, Any]],
) -> float:
    if not key_signals:
        return 1.0
    if top_hypothesis is None:
        return 0.0
    cited = set(top_hypothesis.get("supporting_evidence_ids") or [])
    cited_text = " ".join(
        f"{e.get('template_id', '')} {e.get('query', '')} {e.get('summary', '')}"
        for e in evidence
        if str(e.get("id")) in cited
    ).lower()
    hits = sum(1 for sig in key_signals if sig.lower() in cited_text)
    return round(hits / len(key_signals), 4)


def compute_tool_success_rate(steps: list[dict[str, Any]]) -> float:
    tool_steps = [
        s
        for s in steps
        if s.get("node") in ("collect_evidence", "retrieve_history", "execute_action")
    ]
    if not tool_steps:
        return 0.0
    ok = sum(1 for s in tool_steps if s.get("status") == "succeeded")
    return round(ok / len(tool_steps), 4)


def score_scenario_run(
    case: EvalScenarioCase,
    *,
    hypotheses: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    executed_action: dict[str, Any] | None,
    verification: dict[str, Any] | None,
    run_status: str,
    investigation_latency_s: float | None,
    e2e_latency_s: float | None,
) -> ScenarioScore:
    gt = case.ground_truth
    top = hypotheses[0] if hypotheses else None

    if gt.root_cause_category == "unknown":
        # Benign anomaly: correct behaviour is unknown OR low confidence
        correct_cat = top is not None and (
            top.get("category") == "unknown" or top.get("confidence_level") == "low"
        )
        correct_culprit = correct_cat
    else:
        correct_cat = top is not None and top.get("category") == gt.root_cause_category
        correct_culprit = top is not None and top.get("culprit_service") == gt.culprit_service

    citation_valid = check_citation_validity(hypotheses, evidence)
    signal_recall = compute_key_signal_recall(gt.key_signals, top, evidence)
    tool_rate = compute_tool_success_rate(steps)

    recovery_correct: bool | None = None
    if executed_action is not None and verification is not None:
        act_type = executed_action.get("action_type")
        act_svc = executed_action.get("target_service")
        is_effective = any(
            f.action_type == act_type and f.target_service == act_svc for f in case.effective_fixes
        )
        is_ineffective = any(
            f.action_type == act_type and f.target_service == act_svc
            for f in case.ineffective_fixes
        )
        recovered = bool(verification.get("recovered"))
        if is_effective:
            recovery_correct = recovered is True
        elif is_ineffective:
            recovery_correct = recovered is False

    completed = run_status in ("completed", "escalated", "rejected")
    failure_reason: str | None = None
    if not completed:
        failure_reason = f"run_status={run_status}"
    elif not (correct_cat and correct_culprit):
        got_cat = top.get("category") if top else "none"
        got_svc = top.get("culprit_service") if top else "none"
        failure_reason = (
            f"expected ({gt.root_cause_category}, {gt.culprit_service}), got ({got_cat}, {got_svc})"
        )

    return ScenarioScore(
        scenario_name=case.scenario_name,
        variant_name=case.variant_name,
        correct_category=correct_cat,
        correct_culprit=correct_culprit,
        top1_exact_match=correct_cat and correct_culprit,
        citation_valid=citation_valid,
        key_signal_recall=signal_recall,
        tool_success_rate=tool_rate,
        recovery_correct=recovery_correct,
        completed=completed,
        investigation_latency_s=investigation_latency_s,
        e2e_latency_s=e2e_latency_s,
        failure_reason=failure_reason,
    )


def aggregate_scores(scores: list[ScenarioScore]) -> dict[str, Any]:
    n = len(scores)
    if n == 0:
        return {"n": 0}
    rec_scores = [s.recovery_correct for s in scores if s.recovery_correct is not None]
    inv_lat = [s.investigation_latency_s for s in scores if s.investigation_latency_s is not None]
    e2e_lat = [s.e2e_latency_s for s in scores if s.e2e_latency_s is not None]
    return {
        "n": n,
        "root_cause_top1_exact": sum(1 for s in scores if s.top1_exact_match),
        "root_cause_top1_accuracy": round(sum(1 for s in scores if s.top1_exact_match) / n, 4),
        "category_accuracy": round(sum(1 for s in scores if s.correct_category) / n, 4),
        "culprit_accuracy": round(sum(1 for s in scores if s.correct_culprit) / n, 4),
        "citation_validity_rate": round(sum(1 for s in scores if s.citation_valid) / n, 4),
        "mean_key_signal_recall": round(sum(s.key_signal_recall for s in scores) / n, 4),
        "mean_tool_success_rate": round(sum(s.tool_success_rate for s in scores) / n, 4),
        "recovery_verified_correct": sum(1 for r in rec_scores if r),
        "recovery_verified_n": len(rec_scores),
        "completion_rate": round(sum(1 for s in scores if s.completed) / n, 4),
        "investigation_latency_median_s": percentile(inv_lat, 50),
        "investigation_latency_p95_s": percentile(inv_lat, 95),
        "e2e_latency_median_s": percentile(e2e_lat, 50),
        "e2e_latency_p95_s": percentile(e2e_lat, 95),
    }
