"""Deterministic validator for root-cause hypotheses and evidence citations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agents.schemas import Hypothesis, HypothesisCategory, confidence_level_from_score

LIVE_EVIDENCE_SOURCES = frozenset({"metrics", "logs", "traces", "status"})
SINGLE_SOURCE_MAX_CONFIDENCE = 0.65
WEAK_LIVE_EVIDENCE_MAX_CONFIDENCE = 0.40


@dataclass
class ValidationOutcome:
    valid: bool
    hypotheses: list[Hypothesis] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    needs_regeneration: bool = False


def validate_hypotheses(
    raw_hypotheses: list[Hypothesis],
    evidence: dict[str, dict[str, Any]],
    historical_matches: list[dict[str, Any]] | None = None,
) -> ValidationOutcome:
    """Enforce hard grounding rules on LLM-produced hypotheses.

    Rules:
    1. If there is no live evidence at all, produce a low-confidence `unknown` hypothesis.
    2. Every hypothesis must cite at least one existing live evidence ID in
       `supporting_evidence_ids`.
    3. A hypothesis citing ONLY historical incidents (no live evidence IDs) is rejected.
    4. Any invented/non-existent evidence ID or historical ID triggers validation failure
       (eligible for one regeneration).
    5. Confidence is capped at medium (<= 0.65) when all supporting evidence comes from a
       single signal type (e.g., metrics only).
    6. Confidence is capped at low (<= 0.40) if live evidence consists only of status/topology
       with no anomalous signal corroboration.
    """
    valid_ev_ids = set(evidence.keys())
    live_ev_ids = {
        ev_id for ev_id, item in evidence.items() if item.get("source") in LIVE_EVIDENCE_SOURCES
    }
    valid_hist_ids = {
        str(m.get("historical_incident_id"))
        for m in (historical_matches or [])
        if m.get("historical_incident_id")
    } | {str(m.get("slug")) for m in (historical_matches or []) if m.get("slug")}

    if not live_ev_ids:
        fallback = Hypothesis(
            id="HYP-01",
            category=HypothesisCategory.UNKNOWN,
            culprit_service="unknown",
            statement="Insufficient live telemetry evidence to determine root cause.",
            confidence_score=0.2,
            supporting_evidence_ids=[],
            missing_evidence=["No live metrics, logs, or traces were successfully retrieved."],
        )
        return ValidationOutcome(valid=True, hypotheses=[fallback], errors=[])

    if not raw_hypotheses:
        return ValidationOutcome(
            valid=False,
            errors=["No hypotheses were produced despite available live evidence."],
            needs_regeneration=True,
        )

    errors: list[str] = []
    validated: list[Hypothesis] = []

    for hyp in raw_hypotheses:
        # Check for invented supporting / contradicting IDs
        bad_sup = [eid for eid in hyp.supporting_evidence_ids if eid not in valid_ev_ids]
        bad_con = [eid for eid in hyp.contradicting_evidence_ids if eid not in valid_ev_ids]
        if bad_sup or bad_con:
            errors.append(
                f"Hypothesis {hyp.id} cited non-existent evidence IDs: {bad_sup + bad_con}"
            )
            continue

        # Check live evidence requirement (history-only hypotheses MUST be rejected)
        live_sup = [eid for eid in hyp.supporting_evidence_ids if eid in live_ev_ids]
        if not live_sup:
            if hyp.historical_support_ids:
                errors.append(
                    f"Hypothesis {hyp.id} is supported only by historical matches "
                    "and lacks live telemetry evidence IDs."
                )
            else:
                errors.append(f"Hypothesis {hyp.id} has no supporting live evidence IDs.")
            continue

        # Filter historical IDs to those actually retrieved (flag invented ones)
        bad_hist = [
            hid
            for hid in hyp.historical_support_ids
            if valid_hist_ids and hid not in valid_hist_ids
        ]
        if bad_hist:
            errors.append(f"Hypothesis {hyp.id} cited non-existent historical IDs: {bad_hist}")
            continue

        # Inspect signal diversity
        sources = {str(evidence[eid].get("source")) for eid in live_sup}
        score = hyp.confidence_score
        if len(sources) == 1:
            if sources == {"status"}:
                score = min(score, WEAK_LIVE_EVIDENCE_MAX_CONFIDENCE)
            else:
                score = min(score, SINGLE_SOURCE_MAX_CONFIDENCE)

        updated = hyp.model_copy(
            update={
                "confidence_score": round(score, 3),
                "confidence_level": confidence_level_from_score(score),
            }
        )
        validated.append(updated)

    if errors and not validated:
        return ValidationOutcome(
            valid=False,
            hypotheses=[],
            errors=errors,
            needs_regeneration=True,
        )

    if errors:
        # Some citations were invalid — request regeneration once
        return ValidationOutcome(
            valid=False,
            hypotheses=sorted(validated, key=lambda h: h.confidence_score, reverse=True),
            errors=errors,
            needs_regeneration=True,
        )

    ranked = sorted(validated, key=lambda h: h.confidence_score, reverse=True)
    return ValidationOutcome(valid=True, hypotheses=ranked, errors=[], needs_regeneration=False)
