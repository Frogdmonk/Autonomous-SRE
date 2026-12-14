"""Database-grounded postmortem generator (every factual line traces to stored DB rows)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.audit import write_audit
from apps.api.models import (
    AgentRun,
    ApprovalRow,
    AuditLogRow,
    EvidenceItemRow,
    ExecutionRow,
    HistoricalIncidentRow,
    HistoricalMatchRow,
    HypothesisRow,
    Incident,
    PostmortemRow,
    RemediationProposalRow,
    VerificationRow,
)
from integrations.groq.client import GroqClient


def _build_deterministic_summary(
    incident: Incident,
    top_hyp: HypothesisRow | None,
    proposal: RemediationProposalRow | None,
    approval: ApprovalRow | None,
    execution: ExecutionRow | None,
    verification: VerificationRow | None,
) -> str:
    parts = [
        f"Incident '{incident.title}' affected primary service `{incident.primary_service}` "
        f"with severity `{incident.severity}` and current status `{incident.status}`."
    ]
    if top_hyp is not None:
        cites = ", ".join(top_hyp.supporting_evidence_ids or []) or "none"
        parts.append(
            f"The highest-ranked hypothesis identified `{top_hyp.category}` on "
            f"`{top_hyp.culprit_service}` ({top_hyp.confidence_level} confidence, "
            f"score {top_hyp.confidence:.2f}, cited evidence: {cites})."
        )
    else:
        parts.append("No validated root-cause hypothesis was established.")

    if proposal is not None:
        if approval is not None and approval.decision == "rejected":
            parts.append(
                f"Proposed action `{proposal.action_type}` on `{proposal.target_service}` was "
                f"rejected by operator `{approval.operator}` and no remediation was executed."
            )
        elif execution is not None:
            ver_txt = (
                "recovery was verified from live metrics"
                if (verification and verification.recovered)
                else "recovery was not verified"
            )
            parts.append(
                f"Approved action `{proposal.action_type}` on `{proposal.target_service}` "
                f"finished with execution status `{execution.status}`, and {ver_txt}."
            )
        else:
            parts.append(
                f"Proposal `{proposal.action_type}` on `{proposal.target_service}` reached "
                f"status `{proposal.status}`."
            )
    else:
        parts.append("No automated remediation action was executed; the incident was escalated.")
    return " ".join(parts)


async def generate_postmortem_for_incident(
    db: Session,
    *,
    incident_id: uuid.UUID,
    run_id: uuid.UUID | None = None,
    llm: GroqClient | None = None,
) -> PostmortemRow:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise ValueError(f"Incident {incident_id} not found")

    if run_id is None:
        latest_run = (
            db.execute(
                select(AgentRun)
                .where(AgentRun.incident_id == incident_id)
                .order_by(AgentRun.started_at.desc())
            )
            .scalars()
            .first()
        )
        run_id = latest_run.id if latest_run else None

    evidence_rows = (
        list(
            db.execute(
                select(EvidenceItemRow)
                .where(EvidenceItemRow.run_id == run_id)
                .order_by(EvidenceItemRow.evidence_code.asc())
            ).scalars()
        )
        if run_id
        else []
    )

    hyp_rows = (
        list(
            db.execute(
                select(HypothesisRow)
                .where(HypothesisRow.run_id == run_id)
                .order_by(HypothesisRow.rank.asc())
            ).scalars()
        )
        if run_id
        else []
    )
    top_hyp = hyp_rows[0] if hyp_rows else None

    hist_matches = (
        list(
            db.execute(
                select(HistoricalMatchRow, HistoricalIncidentRow)
                .join(
                    HistoricalIncidentRow,
                    HistoricalMatchRow.historical_id == HistoricalIncidentRow.id,
                )
                .where(HistoricalMatchRow.run_id == run_id)
                .order_by(HistoricalMatchRow.score.desc())
            ).all()
        )
        if run_id
        else []
    )

    proposals = list(
        db.execute(
            select(RemediationProposalRow)
            .where(RemediationProposalRow.incident_id == incident_id)
            .order_by(RemediationProposalRow.created_at.desc())
        ).scalars()
    )
    primary_proposal = proposals[0] if proposals else None

    approval = (
        db.execute(
            select(ApprovalRow).where(ApprovalRow.proposal_id == primary_proposal.id)
        ).scalar_one_or_none()
        if primary_proposal
        else None
    )
    execution = (
        db.execute(
            select(ExecutionRow)
            .where(ExecutionRow.proposal_id == primary_proposal.id)
            .order_by(ExecutionRow.started_at.desc())
        )
        .scalars()
        .first()
        if primary_proposal
        else None
    )
    verification = (
        db.execute(
            select(VerificationRow)
            .where(VerificationRow.execution_id == execution.id)
            .order_by(VerificationRow.verified_at.desc())
        )
        .scalars()
        .first()
        if execution
        else None
    )

    audit_rows = list(
        db.execute(
            select(AuditLogRow)
            .where(AuditLogRow.incident_id == incident_id)
            .order_by(AuditLogRow.id.asc())
        ).scalars()
    )

    summary = _build_deterministic_summary(
        incident, top_hyp, primary_proposal, approval, execution, verification
    )
    if llm is not None:
        try:
            narrative, _ = await llm.complete_text(
                "Rewrite the following incident summary in 3 to 4 clear sentences. "
                "CRITICAL: Do NOT add any numbers, timestamps, service names, or metrics that "
                "are not already present in the input text.",
                summary,
            )
            if narrative.strip():
                summary = narrative.strip()
        except Exception:
            pass

    opened_str = incident.opened_at.isoformat() if incident.opened_at else "unknown"
    resolved_str = incident.resolved_at.isoformat() if incident.resolved_at else "unresolved"
    lines: list[str] = [
        f"# Incident Postmortem: {incident.title}",
        "",
        "## Summary",
        summary,
        "",
        "## Impact",
        f"- **Incident ID**: `{incident.id}`",
        f"- **Primary service**: `{incident.primary_service}`",
        f"- **Severity**: `{incident.severity}`",
        f"- **Status**: `{incident.status}`",
        f"- **Opened at (UTC)**: `{opened_str}`",
        f"- **Resolved at (UTC)**: `{resolved_str}`",
    ]
    metric_ev = [e for e in evidence_rows if e.source == "metrics"]
    if metric_ev:
        for ev in metric_ev[:6]:
            lines.append(f"- `{ev.evidence_code}`: {ev.summary}")
    else:
        lines.append("- No metric evidence rows recorded.")

    lines.extend(["", "## Timeline"])
    if audit_rows:
        for row in audit_rows:
            ts = row.ts.isoformat() if row.ts else ""
            lines.append(f"- `{ts}` — **{row.event}** by `{row.actor}` (`{row.actor_type}`)")
    else:
        lines.append("- No audit events recorded.")

    lines.extend(["", "## Root Cause"])
    if top_hyp is not None:
        lines.append(f"- **Category**: `{top_hyp.category}`")
        lines.append(f"- **Culprit service**: `{top_hyp.culprit_service}`")
        lines.append(f"- **Confidence**: `{top_hyp.confidence_level}` (`{top_hyp.confidence:.2f}`)")
        lines.append(f"- **Statement**: {top_hyp.statement}")
        cited_str = ", ".join(f"`{e}`" for e in top_hyp.supporting_evidence_ids) or "none"
        lines.append(f"- **Cited live evidence**: {cited_str}")
        if top_hyp.missing_evidence:
            lines.append(f"- **Missing evidence**: {'; '.join(top_hyp.missing_evidence)}")
    else:
        lines.append("- Root cause was not determined.")

    lines.extend(["", "## Evidence"])
    if evidence_rows:
        for ev in evidence_rows:
            lines.append(
                f"- `{ev.evidence_code}` (`{ev.source}` / `{ev.template_id}`): {ev.summary}"
            )
    else:
        lines.append("- No evidence items stored.")

    lines.extend(["", "## Historical Matches"])
    if hist_matches:
        for match_row, hist_row in hist_matches:
            lines.append(
                f"- `{hist_row.slug}` (score `{match_row.score:.4f}`, mode `{match_row.mode}`): "
                f"{hist_row.title} — *{hist_row.root_cause_category}* (synthetic prior case)"
            )
    else:
        lines.append("- No historical incident matches recorded.")

    lines.extend(["", "## Remediation"])
    if primary_proposal is not None:
        prop_act = primary_proposal.action_type
        prop_svc = primary_proposal.target_service
        lines.append(
            f"- **Proposal**: `{prop_act}` on `{prop_svc}` "
            f"(params=`{primary_proposal.params}`, status=`{primary_proposal.status}`)"
        )
        lines.append(f"- **Rationale**: {primary_proposal.rationale}")
        lines.append(f"- **Rollback plan**: {primary_proposal.rollback_plan}")
        if approval is not None:
            lines.append(
                f"- **Human decision**: `{approval.decision}` by operator `{approval.operator}` "
                f"(reason: {approval.reason or 'none'})"
            )
        else:
            lines.append("- **Human decision**: none recorded")
        if execution is not None:
            idem = execution.idempotency_key[:12]
            lines.append(f"- **Execution**: `{execution.status}` (idempotency_key=`{idem}...`)")
        if verification is not None:
            ver_tag = "recovered" if verification.recovered else "not_recovered"
            lines.append(f"- **Verification**: `{ver_tag}` — {verification.summary}")
    else:
        lines.append("- No remediation proposal executed.")

    lines.extend(["", "## What Worked and What Did Not"])
    if evidence_rows:
        lines.append("- **Worked**: Telemetry evidence collection persisted structured facts.")
    if approval is not None:
        lines.append(
            f"- **Worked**: Approval gate enforced operator `{approval.operator}` "
            f"decision (`{approval.decision}`)."
        )
    if verification is not None and verification.recovered:
        lines.append("- **Worked**: Independent live-metric verification confirmed recovery.")
    elif verification is not None and not verification.recovered:
        lines.append(
            "- **Did not work**: Applied remediation did not recover metrics within timeout."
        )
    elif approval is not None and approval.decision == "rejected":
        lines.append(
            "- **Human override**: Operator rejected the proposal; incident stayed manual."
        )
    elif incident.status == "escalated":
        lines.append(
            "- **Escalated**: Workflow escalated safely to a human responder without unsafe action."
        )

    lines.extend(
        [
            "",
            "## Suggested Follow-Ups (Suggestions Only)",
            "- [Suggestion] Review alert thresholds and runbook coverage for the primary service.",
            "- [Suggestion] Add regression tests covering the observed failure signature.",
            "- [Suggestion] Evaluate whether historical memory should add this resolved case.",
            "",
            "## Confidence and Limitations",
            "- All telemetry, services, history, and remediations are **synthetic and simulated**.",
            "- Approval identity uses the `X-Operator` header (ADR-010), not production auth.",
            f"- Report generated at `{datetime.now(UTC).isoformat()}` strictly from DB rows.",
        ]
    )

    markdown = "\n".join(lines) + "\n"

    existing_count = len(
        list(
            db.execute(
                select(PostmortemRow.id).where(PostmortemRow.incident_id == incident_id)
            ).scalars()
        )
    )
    pm = PostmortemRow(
        incident_id=incident_id,
        run_id=run_id,
        markdown=markdown,
        summary=summary,
        version=existing_count + 1,
    )
    db.add(pm)
    write_audit(
        db,
        event="postmortem.generated",
        actor="postmortem-generator",
        actor_type="system",
        incident_id=incident_id,
        run_id=run_id,
        payload={"postmortem_version": pm.version},
    )
    db.commit()
    db.refresh(pm)
    return pm
