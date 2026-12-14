"""Unit tests for deterministic evaluation scoring functions."""

from __future__ import annotations

import pytest

from evaluation.scoring import (
    aggregate_scores,
    check_citation_validity,
    compute_key_signal_recall,
    percentile,
    score_scenario_run,
)
from simulations.scenarios.loader import load_eval_scenarios


def test_percentile_hand_computed() -> None:
    assert percentile([1.0, 2.0, 3.0, 4.0, 5.0], 50) == 3.0
    assert percentile([10.0, 20.0, 30.0, 40.0], 95) == pytest.approx(38.5)
    assert percentile([], 50) is None


def test_citation_validity_and_key_signal_recall() -> None:
    evidence = [
        {"id": "EV-0001", "template_id": "latency_p95", "query": "p95", "summary": "p95 1.8s"},
        {
            "id": "EV-0002",
            "template_id": "top_error_logs",
            "query": "loki",
            "summary": "slow_query",
        },
    ]
    good_hyp = [
        {
            "category": "slow_query",
            "supporting_evidence_ids": ["EV-0001", "EV-0002"],
            "contradicting_evidence_ids": [],
        }
    ]
    assert check_citation_validity(good_hyp, evidence) is True
    assert compute_key_signal_recall(
        ["latency_p95", "slow_query", "slow_traces"], good_hyp[0], evidence
    ) == pytest.approx(2 / 3, rel=1e-3)

    bad_hyp = [{"category": "slow_query", "supporting_evidence_ids": ["EV-9999"]}]
    assert check_citation_validity(bad_hyp, evidence) is False


def test_score_scenario_effective_and_ineffective_fixes() -> None:
    cases = {f"{c.scenario_name}:{c.variant_name}": c for c in load_eval_scenarios()}
    case = cases["high_latency:base"]

    evidence = [
        {"id": "EV-0001", "template_id": "latency_p95", "query": "", "summary": "p95 1.8s"},
        {"id": "EV-0002", "template_id": "top_error_logs", "query": "", "summary": "slow_query"},
    ]
    hyps = [
        {
            "category": "slow_query",
            "culprit_service": "inventory-service",
            "confidence_level": "high",
            "supporting_evidence_ids": ["EV-0001", "EV-0002"],
        }
    ]
    steps = [{"node": "collect_evidence", "status": "succeeded"}]

    # Effective fix verified recovered -> recovery_correct=True
    s_eff = score_scenario_run(
        case,
        hypotheses=hyps,
        evidence=evidence,
        steps=steps,
        executed_action={
            "action_type": "rollback_deployment",
            "target_service": "inventory-service",
        },
        verification={"recovered": True},
        run_status="completed",
        investigation_latency_s=4.5,
        e2e_latency_s=12.0,
    )
    assert s_eff.top1_exact_match is True
    assert s_eff.citation_valid is True
    assert s_eff.recovery_correct is True

    # Ineffective fix verified NOT recovered -> recovery_correct=True (honestly detected!)
    s_ineff = score_scenario_run(
        case,
        hypotheses=hyps,
        evidence=evidence,
        steps=steps,
        executed_action={"action_type": "scale_service", "target_service": "inventory-service"},
        verification={"recovered": False},
        run_status="escalated",
        investigation_latency_s=5.5,
        e2e_latency_s=20.0,
    )
    assert s_ineff.recovery_correct is True

    agg = aggregate_scores([s_eff, s_ineff])
    assert agg["n"] == 2
    assert agg["root_cause_top1_accuracy"] == 1.0
    assert agg["citation_validity_rate"] == 1.0
    assert agg["investigation_latency_median_s"] == 5.0
