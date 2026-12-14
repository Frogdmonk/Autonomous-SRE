"""Observable AI decision logging to PostgreSQL/SQLite and Langfuse."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.orm import Session

from apps.api.config import Settings
from apps.api.models import DecisionLogRow

logger = logging.getLogger(__name__)


def build_langfuse_url(settings: Settings, trace_id: str | None) -> str | None:
    if not trace_id:
        return None
    host = (settings.langfuse_host or "https://cloud.langfuse.com").rstrip("/")
    return f"{host}/sessions/{trace_id}"


def build_grafana_url(
    settings: Settings,
    *,
    service: str = "",
    trace_id: str | None = None,
) -> str:
    base = (settings.grafana_url or "http://127.0.0.1:3000/observability").rstrip("/")
    params: list[str] = []
    if service:
        params.append(f"service={service}")
    if trace_id:
        params.append(f"traceId={trace_id}")
    return f"{base}?{'&'.join(params)}" if params else base


def _emit_langfuse_decision(
    settings: Settings,
    *,
    trace_id: str,
    incident_id: str,
    stage: str,
    chosen_action: str,
    rationale: str,
    rejected_options: list[dict[str, Any]],
    confidence: float,
    policy_status: str,
    policy_reasons: list[str],
) -> None:
    if not settings.langfuse_enabled:
        return
    try:
        from langfuse import Langfuse

        lf = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
        )
        trace = lf.trace(
            id=trace_id,
            name="autonomous-sre-decision",
            session_id=trace_id,
            metadata={"incident_id": incident_id},
        )
        trace.event(
            name=f"decision.{stage}",
            input={
                "rejected_options": rejected_options,
                "confidence": confidence,
            },
            output={
                "chosen_action": chosen_action,
                "rationale": rationale,
                "policy_status": policy_status,
                "policy_reasons": policy_reasons,
            },
        )
        lf.flush()
    except Exception as exc:
        logger.debug("Langfuse decision logging skipped: %s", exc)


def record_decision_log(
    db: Session,
    settings: Settings,
    *,
    incident_id: uuid.UUID,
    run_id: uuid.UUID | None,
    proposal_id: uuid.UUID | None = None,
    stage: str,
    chosen_action: str,
    rationale: str,
    rejected_options: list[dict[str, Any]] | None = None,
    confidence: float = 0.0,
    policy_status: str = "n/a",
    policy_reasons: list[str] | None = None,
    grafana_trace_id: str | None = None,
    service: str = "",
) -> DecisionLogRow:
    """Persist an observable AI/policy/operator decision and emit to Langfuse if enabled."""
    lf_trace_id = str(run_id or incident_id)
    lf_url = build_langfuse_url(settings, lf_trace_id)
    gf_url = build_grafana_url(settings, service=service, trace_id=grafana_trace_id)
    rejected = list(rejected_options or [])
    reasons = list(policy_reasons or [])

    row = DecisionLogRow(
        incident_id=incident_id,
        run_id=run_id,
        proposal_id=proposal_id,
        stage=stage,
        chosen_action=chosen_action,
        rationale=rationale,
        rejected_options=rejected,
        confidence=float(confidence),
        policy_status=policy_status,
        policy_reasons=reasons,
        langfuse_trace_id=lf_trace_id,
        langfuse_url=lf_url,
        grafana_trace_id=grafana_trace_id,
        grafana_url=gf_url,
    )
    db.add(row)
    db.flush()

    _emit_langfuse_decision(
        settings,
        trace_id=lf_trace_id,
        incident_id=str(incident_id),
        stage=stage,
        chosen_action=chosen_action,
        rationale=rationale,
        rejected_options=rejected,
        confidence=float(confidence),
        policy_status=policy_status,
        policy_reasons=reasons,
    )
    return row
