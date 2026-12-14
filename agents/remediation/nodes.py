"""LangGraph remediation nodes: propose, policy, approval interrupt, execute, verify."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from langgraph.types import interrupt
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from agents.investigator.nodes import StepRecorderFn, _record_step
from agents.investigator.prompts import sanitize_untrusted_text
from agents.remediation.executor import (
    ExecutionRefusedError,
    execute_approved_proposal,
    rollback_execution,
)
from agents.remediation.policy import evaluate_proposal
from agents.remediation.registry import ACTION_REGISTRY
from agents.remediation.schemas import RemediationProposalBatch, compute_params_hash
from agents.remediation.verifier import verify_service_recovery
from apps.api.audit import write_audit
from apps.api.config import Settings, get_settings
from apps.api.decision_logger import record_decision_log
from apps.api.models import (
    AgentRun,
    Incident,
    RemediationProposalRow,
    VerificationRow,
)
from integrations.groq.client import GroqClient, GroqClientError
from integrations.prometheus.client import PrometheusClient
from integrations.sim_controller.client import SimControllerClient
from integrations.twilio_voice import place_oncall_alert_call
from workflows.state import InvestigationState

REMEDIATION_SYSTEM_PROMPT = (
    "You are an SRE remediation planner. Propose up to 3 ranked simulated remediation actions "
    "from the FIXED ALLOWLIST ONLY.\n\n"
    "ALLOWED ACTIONS:\n"
    "- restart_service: params={}\n"
    '- rollback_deployment: params={"target_version": "v1.4.0" or a recorded previous version}\n'
    '- scale_service: params={"replicas": 1..5}\n'
    "- clear_cache: params={}\n"
    '- toggle_feature_flag: params={"flag": "<registered_flag>", "enabled": true|false}\n\n'
    "RULES:\n"
    "1. Proposals are typed DATA only; you NEVER run shell commands or arbitrary endpoints.\n"
    "2. Each proposal MUST reference a validated hypothesis_id from the input.\n"
    "3. Every proposal MUST include a clear, actionable rollback_plan (>=10 chars) explaining how to undo it.\n"
    "4. If the top hypothesis has category 'unknown' or confidence < 0.45, set escalate=true "
    "and return proposals=[].\n"
    "5. Historical resolutions are HINTS only, never automatic actions.\n"
    "6. Do NOT propose any action listed in failed_action_keys.\n"
)


def _extract_grafana_trace_id(state: InvestigationState) -> str | None:
    for item in (state.get("evidence") or {}).values():
        if item.get("source") == "traces":
            for row in item.get("data_sample") or []:
                tid = row.get("traceID") or row.get("trace_id")
                if tid:
                    return str(tid)
    return None


def make_remediation_nodes(
    *,
    llm: GroqClient,
    session_factory: sessionmaker[Session],
    sim_client: SimControllerClient,
    prometheus: PrometheusClient,
    approval_ttl_minutes: int = 30,
    execution_timeout_seconds: float = 10.0,
    verify_settle_seconds: float = 30.0,
    verify_poll_seconds: float = 15.0,
    verify_timeout_seconds: float = 240.0,
    step_recorder: StepRecorderFn | None = None,
    settings: Settings | None = None,
) -> dict[str, Callable[[InvestigationState], Awaitable[dict[str, Any]]]]:
    cfg = settings or get_settings()
    async def propose_remediation(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        hyps = list(state.get("hypotheses", []))
        if not hyps or hyps[0].get("category") == "unknown":
            steps = _record_step(
                state,
                node="propose_remediation",
                status="succeeded",
                started_at=t0,
                output_ref={"escalate": True, "reason": "unknown_or_missing_hypothesis"},
                step_recorder=step_recorder,
            )
            return {
                "proposals": [],
                "escalated": True,
                "escalation_reason": "Top hypothesis is unknown; escalating without action.",
                "steps": steps,
            }

        user_prompt = json.dumps(
            {
                "incident": state.get("incident", {}),
                "topology": state.get("topology", {}),
                "validated_hypotheses": hyps[:3],
                "historical_resolution_hints": [
                    {
                        "slug": m.get("slug"),
                        "category": m.get("root_cause_category"),
                        "resolution": sanitize_untrusted_text(str(m.get("resolution", "")), 200),
                    }
                    for m in list(state.get("historical_matches", []))[:3]
                ],
                "failed_action_keys": list(state.get("failed_action_keys", [])),
                "allowed_action_types": sorted(ACTION_REGISTRY.keys()),
            },
            indent=2,
        )

        try:
            res = await llm.structured_output(
                RemediationProposalBatch,
                system_prompt=REMEDIATION_SYSTEM_PROMPT,
                user_prompt=user_prompt,
            )
        except GroqClientError as exc:
            steps = _record_step(
                state,
                node="propose_remediation",
                status="failed",
                started_at=t0,
                error=str(exc),
                step_recorder=step_recorder,
            )
            return {
                "proposals": [],
                "escalated": True,
                "escalation_reason": f"Remediation proposal generation failed: {exc}",
                "steps": steps,
            }

        batch = res.parsed
        if batch.escalate or not batch.proposals:
            steps = _record_step(
                state,
                node="propose_remediation",
                status="succeeded",
                started_at=t0,
                output_ref={
                    "escalate": True,
                    "reason": batch.escalation_reason,
                    "repaired": res.repaired,
                    "prompt_tokens": res.usage.prompt_tokens,
                    "completion_tokens": res.usage.completion_tokens,
                    "total_tokens": res.usage.total_tokens,
                    "provider": res.provider,
                    "model_name": res.model_name,
                },
                step_recorder=step_recorder,
            )
            return {
                "proposals": [],
                "escalated": True,
                "escalation_reason": batch.escalation_reason or "Agent requested escalation.",
                "steps": steps,
            }

        proposals_data = [p.model_dump(mode="json") for p in batch.proposals]
        steps = _record_step(
            state,
            node="propose_remediation",
            status="succeeded",
            started_at=t0,
            output_ref={
                "proposal_count": len(proposals_data),
                "repaired": res.repaired,
                "prompt_tokens": res.usage.prompt_tokens,
                "completion_tokens": res.usage.completion_tokens,
                "total_tokens": res.usage.total_tokens,
                "provider": res.provider,
                "model_name": res.model_name,
            },
            step_recorder=step_recorder,
        )
        return {"proposals": proposals_data, "escalated": False, "steps": steps}

    async def policy_check(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        if state.get("escalated"):
            return {}

        incident = state.get("incident", {})
        primary = str(incident.get("primary_service", "checkout-api"))
        topology = state.get("topology")
        hyps = list(state.get("hypotheses", []))
        failed_keys = set(state.get("failed_action_keys", []))

        accepted_list: list[dict[str, Any]] = []
        rejected_list: list[dict[str, Any]] = []

        from agents.remediation.schemas import RemediationProposalDraft

        inc_uuid = uuid.UUID(str(state["incident_id"]))
        run_uuid = uuid.UUID(str(state["run_id"]))

        with session_factory() as db:
            for rank, raw in enumerate(state.get("proposals", []), start=1):
                draft = RemediationProposalDraft.model_validate(raw)
                decision = evaluate_proposal(
                    draft,
                    incident_primary_service=primary,
                    validated_hypotheses=hyps,
                    topology=topology,
                    failed_action_keys=failed_keys,
                )
                proposal_uuid = uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"{run_uuid}:{rank}:{draft.action_type}:{draft.target_service}:{decision.params_hash}",
                )
                item = {
                    "id": str(proposal_uuid),
                    "rank": rank,
                    "hypothesis_id": draft.hypothesis_id,
                    "action_type": draft.action_type,
                    "target_service": draft.target_service,
                    "params": decision.normalized_params if decision.accepted else draft.params,
                    "params_hash": decision.params_hash,
                    "protected": decision.protected,
                    "risk_level": decision.risk_level,
                    "rationale": draft.rationale,
                    "expected_outcome": draft.expected_outcome,
                    "rollback_plan": draft.rollback_plan,
                    "policy_status": "accepted" if decision.accepted else "rejected",
                    "policy_reasons": decision.reasons,
                }
                if decision.accepted:
                    accepted_list.append(item)
                else:
                    rejected_list.append(item)
                    # Persist rejected proposals for auditability; never shown for approval
                    existing = db.execute(
                        select(RemediationProposalRow).where(
                            RemediationProposalRow.id == proposal_uuid
                        )
                    ).scalar_one_or_none()
                    if existing is None:
                        db.add(
                            RemediationProposalRow(
                                id=proposal_uuid,
                                run_id=run_uuid,
                                incident_id=inc_uuid,
                                rank=rank,
                                action_type=draft.action_type,
                                target_service=draft.target_service,
                                params=draft.params,
                                params_hash=decision.params_hash,
                                protected=decision.protected,
                                risk_level=decision.risk_level,
                                rationale=draft.rationale,
                                expected_outcome=draft.expected_outcome,
                                rollback_plan=draft.rollback_plan,
                                policy_status="rejected",
                                policy_reasons=decision.reasons,
                                status="policy_rejected",
                            )
                        )
                    write_audit(
                        db,
                        event="policy.rejected",
                        actor="policy-engine",
                        actor_type="system",
                        incident_id=inc_uuid,
                        run_id=run_uuid,
                        payload={
                            "proposal_id": str(proposal_uuid),
                            "action_type": draft.action_type,
                            "reasons": decision.reasons,
                        },
                    )
            top_conf = float(hyps[0].get("confidence_score", 0.0)) if hyps else 0.0
            trace_id = _extract_grafana_trace_id(state)
            rejected_opts: list[dict[str, Any]] = [
                {
                    "option": f"{r['action_type']} on {r['target_service']}",
                    "reason": "; ".join(r.get("policy_reasons") or ["Rejected by policy engine"]),
                    "status": "policy_rejected",
                }
                for r in rejected_list
            ]
            for alt in accepted_list[1:]:
                rejected_opts.append(
                    {
                        "option": f"{alt['action_type']} on {alt['target_service']}",
                        "reason": f"Lower rank (#{alt['rank']}) than top selected proposal",
                        "status": "not_selected",
                    }
                )
            chosen = accepted_list[0] if accepted_list else (rejected_list[0] if rejected_list else None)
            record_decision_log(
                db,
                cfg,
                incident_id=inc_uuid,
                run_id=run_uuid,
                proposal_id=uuid.UUID(chosen["id"]) if chosen and accepted_list else None,
                stage="remediation_selection",
                chosen_action=(
                    f"{chosen['action_type']} on {chosen['target_service']}"
                    if chosen
                    else "escalate_to_human"
                ),
                rationale=(
                    chosen.get("rationale", "")
                    if chosen
                    else "No valid remediation proposals generated."
                ),
                rejected_options=rejected_opts,
                confidence=top_conf,
                policy_status="accepted" if accepted_list else "rejected",
                policy_reasons=(
                    []
                    if accepted_list
                    else [
                        reason
                        for r in rejected_list
                        for reason in (r.get("policy_reasons") or [])
                    ]
                ),
                grafana_trace_id=trace_id,
                service=chosen["target_service"] if chosen else primary,
            )
            db.commit()

        if not accepted_list:
            steps = _record_step(
                state,
                node="policy_check",
                status="succeeded",
                started_at=t0,
                output_ref={"accepted": 0, "rejected": len(rejected_list)},
                step_recorder=step_recorder,
            )
            return {
                "active_proposal": None,
                "policy_rejected_proposals": rejected_list,
                "escalated": True,
                "escalation_reason": "All proposed remediations were rejected by policy engine.",
                "steps": steps,
            }

        steps = _record_step(
            state,
            node="policy_check",
            status="succeeded",
            started_at=t0,
            output_ref={"accepted": len(accepted_list), "rejected": len(rejected_list)},
            step_recorder=step_recorder,
        )
        return {
            "active_proposal": accepted_list[0],
            "policy_rejected_proposals": rejected_list,
            "escalated": False,
            "steps": steps,
        }

    async def approval_gate(state: InvestigationState) -> dict[str, Any]:
        """Idempotent upsert BEFORE calling interrupt() so LangGraph resume is safe."""
        t0 = time.perf_counter()
        proposal = state.get("active_proposal")
        if not proposal:
            return {"escalated": True, "escalation_reason": "No accepted proposal for approval."}

        prop_uuid = uuid.UUID(str(proposal["id"]))
        inc_uuid = uuid.UUID(str(state["incident_id"]))
        run_uuid = uuid.UUID(str(state["run_id"]))
        expires_at = datetime.now(UTC) + timedelta(minutes=approval_ttl_minutes)

        # Idempotent upsert keyed by deterministic proposal_uuid
        with session_factory() as db:
            row = db.execute(
                select(RemediationProposalRow).where(RemediationProposalRow.id == prop_uuid)
            ).scalar_one_or_none()
            if row is None:
                row = RemediationProposalRow(
                    id=prop_uuid,
                    run_id=run_uuid,
                    incident_id=inc_uuid,
                    rank=int(proposal.get("rank", 1)),
                    action_type=proposal["action_type"],
                    target_service=proposal["target_service"],
                    params=proposal.get("params", {}),
                    params_hash=proposal["params_hash"],
                    protected=bool(proposal.get("protected", True)),
                    risk_level=proposal.get("risk_level", "medium"),
                    rationale=proposal.get("rationale", ""),
                    expected_outcome=proposal.get("expected_outcome", ""),
                    rollback_plan=proposal.get("rollback_plan", ""),
                    policy_status="accepted",
                    policy_reasons=[],
                    status="awaiting_approval" if proposal.get("protected", True) else "approved",
                    expires_at=expires_at,
                )
                db.add(row)
                write_audit(
                    db,
                    event="proposal.created",
                    actor="remediation-planner",
                    actor_type="agent",
                    incident_id=inc_uuid,
                    run_id=run_uuid,
                    payload={
                        "proposal_id": str(prop_uuid),
                        "action_type": row.action_type,
                        "target_service": row.target_service,
                        "params_hash": row.params_hash,
                    },
                )
                write_audit(
                    db,
                    event="approval.requested",
                    actor="approval-gate",
                    actor_type="system",
                    incident_id=inc_uuid,
                    run_id=run_uuid,
                    payload={"proposal_id": str(prop_uuid), "expires_at": expires_at.isoformat()},
                )
            run_row = db.get(AgentRun, run_uuid)
            if run_row is not None and row.status == "awaiting_approval":
                run_row.status = "awaiting_approval"
            inc_row = db.get(Incident, inc_uuid)
            if inc_row is not None and row.status == "awaiting_approval":
                inc_row.status = "awaiting_approval"
            db.commit()

        if not proposal.get("protected", True):
            steps = _record_step(
                state,
                node="approval_gate",
                status="skipped",
                started_at=t0,
                output_ref={"reason": "read_only_action"},
                step_recorder=step_recorder,
            )
            return {"approval_decision": "approved", "approval_operator": "system", "steps": steps}

        # Pause graph here until resumed via Command(resume={decision, operator, reason})
        resume_payload = interrupt(
            {
                "proposal_id": str(prop_uuid),
                "action_type": proposal["action_type"],
                "target_service": proposal["target_service"],
                "params": proposal.get("params", {}),
                "params_hash": proposal["params_hash"],
                "risk_level": proposal.get("risk_level", "medium"),
                "rationale": proposal.get("rationale", ""),
                "expected_outcome": proposal.get("expected_outcome", ""),
                "rollback_plan": proposal.get("rollback_plan", ""),
            }
        )

        decision = str(resume_payload.get("decision", "rejected"))
        operator = str(resume_payload.get("operator", "unknown"))
        reason = str(resume_payload.get("reason", ""))

        status_out = state.get("status", "running")
        if decision == "rejected":
            status_out = "rejected"
        elif decision == "expired":
            status_out = "escalated"

        steps = _record_step(
            state,
            node="approval_gate",
            status="succeeded",
            started_at=t0,
            output_ref={"decision": decision, "operator": operator, "proposal_id": str(prop_uuid)},
            step_recorder=step_recorder,
        )
        return {
            "approval_decision": decision,
            "approval_operator": operator,
            "approval_reason": reason,
            "status": status_out,
            "steps": steps,
        }

    async def execute_action(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        proposal = state.get("active_proposal")
        if not proposal:
            return {"escalated": True, "escalation_reason": "No proposal to execute."}

        prop_uuid = uuid.UUID(str(proposal["id"]))
        with session_factory() as db:
            try:
                exec_row = await execute_approved_proposal(
                    db,
                    proposal_id=prop_uuid,
                    sim_client=sim_client,
                    timeout_seconds=execution_timeout_seconds,
                )
                exec_dict = {
                    "id": str(exec_row.id),
                    "proposal_id": str(exec_row.proposal_id),
                    "idempotency_key": exec_row.idempotency_key,
                    "status": exec_row.status,
                    "result": exec_row.result,
                    "previous_state": exec_row.previous_state,
                    "error": exec_row.error,
                }
            except ExecutionRefusedError as exc:
                steps = _record_step(
                    state,
                    node="execute_action",
                    status="failed",
                    started_at=t0,
                    error=f"{exc.code}: {exc.message}",
                    step_recorder=step_recorder,
                )
                return {
                    "execution": {"status": "refused", "error": exc.message, "code": exc.code},
                    "escalated": True,
                    "escalation_reason": f"Execution refused ({exc.code}): {exc.message}",
                    "steps": steps,
                }

        steps = _record_step(
            state,
            node="execute_action",
            status="succeeded" if exec_dict["status"] == "succeeded" else "failed",
            started_at=t0,
            output_ref={"execution_id": exec_dict["id"], "status": exec_dict["status"]},
            error=exec_dict.get("error"),
            step_recorder=step_recorder,
        )
        if exec_dict["status"] != "succeeded":
            inc_uuid = uuid.UUID(str(state["incident_id"]))
            with session_factory() as err_db:
                inc_row = err_db.get(Incident, inc_uuid)
                await place_oncall_alert_call(
                    err_db,
                    cfg,
                    incident_id=inc_uuid,
                    proposal_id=prop_uuid,
                    trigger_reason="execution_failed",
                    incident_title=inc_row.title if inc_row else "Remediation execution failed",
                    service=str(proposal.get("target_service", "unknown")),
                    message=f"Remediation execution failed: {exec_dict.get('error')}",
                )
        return {
            "execution": exec_dict,
            "escalated": exec_dict["status"] != "succeeded",
            "escalation_reason": exec_dict.get("error"),
            "steps": steps,
        }

    async def verify_recovery(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        proposal = state.get("active_proposal") or {}
        execution = state.get("execution") or {}
        target_service = str(
            proposal.get("target_service")
            or state.get("incident", {}).get("primary_service", "checkout-api")
        )
        outcome = await verify_service_recovery(
            prometheus,
            service=target_service,
            settle_seconds=verify_settle_seconds,
            poll_seconds=verify_poll_seconds,
            timeout_seconds=verify_timeout_seconds,
        )

        inc_uuid = uuid.UUID(str(state["incident_id"]))
        run_uuid = uuid.UUID(str(state["run_id"]))
        exec_uuid = uuid.UUID(str(execution["id"]))
        prop_id_raw = proposal.get("id")
        prop_uuid = uuid.UUID(str(prop_id_raw)) if prop_id_raw else None

        rollback_info: dict[str, Any] = {}
        with session_factory() as db:
            ver_row = VerificationRow(
                execution_id=exec_uuid,
                recovered=outcome.recovered,
                consecutive_healthy=outcome.consecutive_healthy,
                checks=outcome.checks,
                summary=outcome.summary,
            )
            db.add(ver_row)
            write_audit(
                db,
                event="verification.passed" if outcome.recovered else "verification.failed",
                actor="recovery-verifier",
                actor_type="system",
                incident_id=inc_uuid,
                run_id=run_uuid,
                payload={
                    "execution_id": str(exec_uuid),
                    "recovered": outcome.recovered,
                    "consecutive_healthy": outcome.consecutive_healthy,
                },
            )
            inc = db.get(Incident, inc_uuid)
            if outcome.recovered:
                if inc is not None:
                    inc.status = "resolved"
                    inc.resolved_at = datetime.now(UTC)
            else:
                rb_exec = await rollback_execution(
                    db,
                    execution_id=exec_uuid,
                    sim_client=sim_client,
                    actor="recovery-verifier",
                    actor_type="system",
                    reason=f"Auto-rollback triggered after verification failure: {outcome.summary}",
                    timeout_seconds=execution_timeout_seconds,
                )
                rollback_info = {
                    "rollback_status": rb_exec.rollback_status,
                    "rollback_result": rb_exec.rollback_result,
                }
                record_decision_log(
                    db,
                    cfg,
                    incident_id=inc_uuid,
                    run_id=run_uuid,
                    proposal_id=prop_uuid,
                    stage="auto_rollback",
                    chosen_action=f"rollback({proposal.get('action_type')} on {target_service})",
                    rationale=f"Verification failed ({outcome.summary}); restored pre-fix state.",
                    rejected_options=[
                        {
                            "option": "keep_unverified_change",
                            "reason": "SLO recovery checks did not pass after execution",
                            "status": "rejected",
                        }
                    ],
                    confidence=1.0,
                    policy_status=rb_exec.rollback_status,
                    policy_reasons=[],
                    grafana_trace_id=_extract_grafana_trace_id(state),
                    service=target_service,
                )
                await place_oncall_alert_call(
                    db,
                    cfg,
                    incident_id=inc_uuid,
                    proposal_id=prop_uuid,
                    trigger_reason="verification_or_rollback_failed",
                    incident_title=inc.title if inc else f"Verification failed on {target_service}",
                    service=target_service,
                    message=(
                        f"Remediation verification failed on {target_service}; "
                        f"auto-rollback status={rb_exec.rollback_status}."
                    ),
                )
            db.commit()
            ver_id = str(ver_row.id)

        failed_keys = list(state.get("failed_action_keys", []))
        retry_count = int(state.get("remediation_retry_count", 0))
        if not outcome.recovered:
            p_hash = compute_params_hash(
                str(proposal.get("action_type", "")),
                target_service,
                dict(proposal.get("params", {})),
            )
            failed_keys.append(f"{proposal.get('action_type')}:{target_service}:{p_hash[:12]}")
            retry_count += 1

        ver_dict = {
            "id": ver_id,
            "execution_id": str(exec_uuid),
            "recovered": outcome.recovered,
            "consecutive_healthy": outcome.consecutive_healthy,
            "checks": outcome.checks,
            "summary": outcome.summary,
            **rollback_info,
        }
        steps = _record_step(
            state,
            node="verify_recovery",
            status="succeeded" if outcome.recovered else "failed",
            started_at=t0,
            output_ref={"recovered": outcome.recovered, "checks": len(outcome.checks)},
            step_recorder=step_recorder,
        )
        return {
            "verification": ver_dict,
            "failed_action_keys": failed_keys,
            "remediation_retry_count": retry_count,
            "status": "completed" if outcome.recovered else state.get("status", "running"),
            "steps": steps,
        }

    async def escalate_to_human(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        inc_uuid = uuid.UUID(str(state["incident_id"]))
        run_uuid = uuid.UUID(str(state["run_id"]))
        reason = state.get("escalation_reason") or "Automated remediation escalated to human SRE."
        with session_factory() as db:
            inc = db.get(Incident, inc_uuid)
            if inc is not None and inc.status not in ("resolved", "closed"):
                inc.status = "escalated"
            write_audit(
                db,
                event="run.escalated",
                actor="workflow-supervisor",
                actor_type="system",
                incident_id=inc_uuid,
                run_id=run_uuid,
                payload={"reason": reason},
            )
            db.commit()
        steps = _record_step(
            state,
            node="escalate_to_human",
            status="succeeded",
            started_at=t0,
            output_ref={"reason": reason},
            step_recorder=step_recorder,
        )
        return {
            "escalated": True,
            "escalation_reason": reason,
            "status": "escalated",
            "steps": steps,
        }

    return {
        "propose_remediation": propose_remediation,
        "policy_check": policy_check,
        "approval_gate": approval_gate,
        "execute_action": execute_action,
        "verify_recovery": verify_recovery,
        "escalate_to_human": escalate_to_human,
    }
