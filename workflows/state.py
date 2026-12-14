"""LangGraph typed workflow state for the incident response lifecycle."""

from __future__ import annotations

from typing import Any, TypedDict


class InvestigationState(TypedDict, total=False):
    incident_id: str
    run_id: str
    incident: dict[str, Any]
    topology: dict[str, Any]

    # Evidence & RAG
    evidence: dict[str, dict[str, Any]]
    evidence_counter: int
    normalized_summary: str
    historical_matches: list[dict[str, Any]]
    pending_tool_requests: list[dict[str, Any]]
    extra_tool_calls_used: int

    # Hypotheses & validation
    hypotheses: list[dict[str, Any]]
    validation_errors: list[str]
    citation_retry_count: int
    evidence_loop_count: int
    needs_more_evidence: bool

    # Remediation, approval, execution, verification (Day 5)
    proposals: list[dict[str, Any]]
    active_proposal: dict[str, Any] | None
    policy_rejected_proposals: list[dict[str, Any]]
    approval_decision: str | None
    approval_operator: str | None
    approval_reason: str | None
    execution: dict[str, Any] | None
    verification: dict[str, Any] | None
    remediation_retry_count: int
    failed_action_keys: list[str]

    # Escalation, postmortem & run bookkeeping
    escalated: bool
    escalation_reason: str | None
    postmortem_markdown: str | None
    report: dict[str, Any] | None
    gaps: list[str]
    model: str
    status: str
    error: str | None
    steps: list[dict[str, Any]]
