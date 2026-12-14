"""Controlled, idempotent, DB-verified remediation executor.

NEVER trusts in-memory approval flags alone: always re-reads `remediation_proposals` and
`approvals` from the database, checks single-use binding, expiry, and `params_hash` match.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.remediation.registry import get_action_spec
from agents.remediation.schemas import compute_idempotency_key, compute_params_hash
from apps.api.audit import write_audit
from apps.api.models import ApprovalRow, ExecutionRow, RemediationProposalRow
from integrations.remediation_backends import RemediationBackend, SimControllerBackend
from integrations.sim_controller.client import SimControllerClient, SimControllerError


class ExecutionRefusedError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def execute_approved_proposal(
    db: Session,
    *,
    proposal_id: uuid.UUID,
    sim_client: SimControllerClient,
    timeout_seconds: float = 10.0,
    approval_id_override: uuid.UUID | None = None,
    backend: RemediationBackend | None = None,
) -> ExecutionRow:
    """Verify DB approval invariants and execute an allowlisted action with idempotency."""
    proposal = db.execute(
        select(RemediationProposalRow).where(RemediationProposalRow.id == proposal_id)
    ).scalar_one_or_none()
    if proposal is None:
        raise ExecutionRefusedError("PROPOSAL_NOT_FOUND", f"Proposal {proposal_id} not found")

    spec = get_action_spec(proposal.action_type)
    if spec is None or proposal.policy_status != "accepted":
        write_audit(
            db,
            event="execution.refused",
            actor="remediation-executor",
            actor_type="system",
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            payload={"proposal_id": str(proposal.id), "reason": "policy_not_accepted"},
        )
        db.commit()
        raise ExecutionRefusedError("POLICY_REJECTED", "Proposal is not allowlist-approved")

    now = datetime.now(UTC)

    if spec.protected:
        approval = db.execute(
            select(ApprovalRow).where(ApprovalRow.proposal_id == proposal.id)
        ).scalar_one_or_none()

        if approval_id_override is not None:
            supplied = db.execute(
                select(ApprovalRow).where(ApprovalRow.id == approval_id_override)
            ).scalar_one_or_none()
            if supplied is None or supplied.proposal_id != proposal.id:
                write_audit(
                    db,
                    event="execution.refused",
                    actor="remediation-executor",
                    actor_type="system",
                    incident_id=proposal.incident_id,
                    run_id=proposal.run_id,
                    payload={
                        "proposal_id": str(proposal.id),
                        "reason": "approval_proposal_mismatch",
                    },
                )
                db.commit()
                raise ExecutionRefusedError(
                    "APPROVAL_PROPOSAL_MISMATCH",
                    "Approval belongs to a different proposal",
                )

        if approval is None:
            write_audit(
                db,
                event="execution.refused",
                actor="remediation-executor",
                actor_type="system",
                incident_id=proposal.incident_id,
                run_id=proposal.run_id,
                payload={"proposal_id": str(proposal.id), "reason": "missing_approval"},
            )
            db.commit()
            raise ExecutionRefusedError(
                "APPROVAL_REQUIRED",
                "Protected action cannot execute without an explicit human approval record",
            )

        if approval.decision != "approved":
            write_audit(
                db,
                event="execution.refused",
                actor="remediation-executor",
                actor_type="system",
                incident_id=proposal.incident_id,
                run_id=proposal.run_id,
                payload={
                    "proposal_id": str(proposal.id),
                    "reason": f"decision_{approval.decision}",
                },
            )
            db.commit()
            raise ExecutionRefusedError(
                "APPROVAL_NOT_APPROVED",
                f"Cannot execute proposal with approval decision={approval.decision!r}",
            )

        if proposal.expires_at is not None and _ensure_utc(proposal.expires_at) <= now:
            proposal.status = "expired"
            write_audit(
                db,
                event="approval.expired",
                actor="remediation-executor",
                actor_type="system",
                incident_id=proposal.incident_id,
                run_id=proposal.run_id,
                payload={"proposal_id": str(proposal.id)},
            )
            db.commit()
            raise ExecutionRefusedError("APPROVAL_EXPIRED", "Approval window has expired")

        current_hash = compute_params_hash(
            proposal.action_type, proposal.target_service, dict(proposal.params or {})
        )
        if current_hash != approval.params_hash or current_hash != proposal.params_hash:
            write_audit(
                db,
                event="execution.refused",
                actor="remediation-executor",
                actor_type="system",
                incident_id=proposal.incident_id,
                run_id=proposal.run_id,
                payload={
                    "proposal_id": str(proposal.id),
                    "reason": "params_hash_mismatch",
                    "approved_hash": approval.params_hash,
                    "current_hash": current_hash,
                },
            )
            db.commit()
            raise ExecutionRefusedError(
                "PARAMS_HASH_MISMATCH",
                "Proposal parameters changed after approval; approval is invalidated",
            )

    # Idempotency check: same (incident, proposal, action, params_hash) executes at most once
    idem_key = compute_idempotency_key(
        str(proposal.incident_id),
        str(proposal.id),
        proposal.action_type,
        proposal.params_hash,
    )
    existing = db.execute(
        select(ExecutionRow).where(ExecutionRow.idempotency_key == idem_key)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    active_backend: RemediationBackend = backend or SimControllerBackend(sim_client)

    # Capture previous working state before executing any fix
    previous_state: dict[str, Any] = {}
    try:
        full_state = await asyncio.wait_for(active_backend.get_state(), timeout=timeout_seconds)
        svc_snapshot = dict(full_state.get("services", {}).get(proposal.target_service, {}))
        previous_state = {
            "service": proposal.target_service,
            "captured_at": datetime.now(UTC).isoformat(),
            **svc_snapshot,
        }
    except Exception:
        previous_state = {
            "service": proposal.target_service,
            "captured_at": datetime.now(UTC).isoformat(),
        }

    execution = ExecutionRow(
        proposal_id=proposal.id,
        idempotency_key=idem_key,
        status="started",
        previous_state=previous_state,
        result={},
    )
    db.add(execution)
    write_audit(
        db,
        event="execution.started",
        actor="remediation-executor",
        actor_type="agent",
        incident_id=proposal.incident_id,
        run_id=proposal.run_id,
        payload={
            "proposal_id": str(proposal.id),
            "action_type": proposal.action_type,
            "target_service": proposal.target_service,
            "idempotency_key": idem_key,
        },
    )
    db.commit()

    try:
        result = await asyncio.wait_for(
            _dispatch_action(
                active_backend,
                proposal.action_type,
                proposal.target_service,
                dict(proposal.params or {}),
            ),
            timeout=timeout_seconds,
        )
        execution.status = "succeeded"
        execution.result = result
        execution.finished_at = datetime.now(UTC)
        proposal.status = "executed"
        write_audit(
            db,
            event="execution.succeeded",
            actor="remediation-executor",
            actor_type="agent",
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            payload={"execution_id": str(execution.id), "result": result},
        )
    except TimeoutError:
        execution.status = "timed_out"
        execution.error = f"Execution timed out after {timeout_seconds}s"
        execution.finished_at = datetime.now(UTC)
        proposal.status = "failed"
        write_audit(
            db,
            event="execution.failed",
            actor="remediation-executor",
            actor_type="agent",
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            payload={"execution_id": str(execution.id), "error": execution.error},
        )
    except (SimControllerError, Exception) as exc:
        execution.status = "failed"
        execution.error = str(exc)
        execution.finished_at = datetime.now(UTC)
        proposal.status = "failed"
        write_audit(
            db,
            event="execution.failed",
            actor="remediation-executor",
            actor_type="agent",
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            payload={"execution_id": str(execution.id), "error": str(exc)},
        )

    db.commit()
    db.refresh(execution)
    return execution


async def _dispatch_action(
    backend: RemediationBackend,
    action_type: str,
    target_service: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    if action_type == "restart_service":
        return await backend.restart_service(target_service)
    if action_type == "rollback_deployment":
        return await backend.rollback_deployment(target_service, str(params["target_version"]))
    if action_type == "scale_service":
        return await backend.scale_service(target_service, int(params["replicas"]))
    if action_type == "clear_cache":
        return await backend.clear_cache(target_service)
    if action_type == "toggle_feature_flag":
        return await backend.toggle_feature_flag(
            target_service, str(params["flag"]), bool(params["enabled"])
        )
    if action_type in ("get_service_status", "run_health_check"):
        state = await backend.get_state()
        return {
            "service": target_service,
            "state": state.get("services", {}).get(target_service, {}),
        }
    raise ExecutionRefusedError("UNKNOWN_ACTION", f"Unsupported action_type: {action_type}")


async def rollback_execution(
    db: Session,
    *,
    execution_id: uuid.UUID,
    sim_client: SimControllerClient,
    actor: str = "remediation-rollback",
    actor_type: str = "system",
    reason: str = "",
    timeout_seconds: float = 10.0,
    backend: RemediationBackend | None = None,
) -> ExecutionRow:
    """Undo a previously executed fix by restoring the saved pre-execution working state."""
    execution = db.get(ExecutionRow, execution_id)
    if execution is None:
        raise ExecutionRefusedError("EXECUTION_NOT_FOUND", f"Execution {execution_id} not found")

    proposal = db.get(RemediationProposalRow, execution.proposal_id)
    if proposal is None:
        raise ExecutionRefusedError(
            "PROPOSAL_NOT_FOUND", f"Proposal {execution.proposal_id} not found"
        )

    if execution.rollback_status == "succeeded":
        return execution

    active_backend: RemediationBackend = backend or SimControllerBackend(sim_client)
    prev = dict(execution.previous_state or {})
    target_service = proposal.target_service
    params = dict(proposal.params or {})

    execution.rollback_status = "pending"
    db.commit()

    restored_actions: list[dict[str, Any]] = []
    try:
        if proposal.action_type == "rollback_deployment" and prev.get("version"):
            res = await asyncio.wait_for(
                active_backend.rollback_deployment(target_service, str(prev["version"])),
                timeout=timeout_seconds,
            )
            restored_actions.append({"action": "restore_version", "version": prev["version"], "res": res})
        elif proposal.action_type == "scale_service" and prev.get("replicas") is not None:
            res = await asyncio.wait_for(
                active_backend.scale_service(target_service, int(prev["replicas"])),
                timeout=timeout_seconds,
            )
            restored_actions.append(
                {"action": "restore_replicas", "replicas": int(prev["replicas"]), "res": res}
            )
        elif proposal.action_type == "toggle_feature_flag" and params.get("flag"):
            flag = str(params["flag"])
            prev_flags = dict(prev.get("feature_flags") or {})
            prev_enabled = bool(prev_flags.get(flag, not bool(params.get("enabled", True))))
            res = await asyncio.wait_for(
                active_backend.toggle_feature_flag(target_service, flag, prev_enabled),
                timeout=timeout_seconds,
            )
            restored_actions.append(
                {"action": "restore_feature_flag", "flag": flag, "enabled": prev_enabled, "res": res}
            )
        else:
            # For restart_service / clear_cache, restore any recorded version/replicas or verify state
            if prev.get("version"):
                res = await asyncio.wait_for(
                    active_backend.rollback_deployment(target_service, str(prev["version"])),
                    timeout=timeout_seconds,
                )
                restored_actions.append(
                    {"action": "restore_version", "version": prev["version"], "res": res}
                )
            if prev.get("replicas") is not None:
                res = await asyncio.wait_for(
                    active_backend.scale_service(target_service, int(prev["replicas"])),
                    timeout=timeout_seconds,
                )
                restored_actions.append(
                    {"action": "restore_replicas", "replicas": int(prev["replicas"]), "res": res}
                )
            if not restored_actions:
                snap = await asyncio.wait_for(active_backend.get_state(), timeout=timeout_seconds)
                restored_actions.append(
                    {
                        "action": "state_verified",
                        "current": snap.get("services", {}).get(target_service, {}),
                    }
                )

        execution.rollback_status = "succeeded"
        execution.rollback_result = {
            "reason": reason or "Restored pre-remediation working state",
            "previous_state": prev,
            "restored_actions": restored_actions,
        }
        execution.rolled_back_at = datetime.now(UTC)
        proposal.status = "rolled_back"
        write_audit(
            db,
            event="execution.rolled_back",
            actor=actor,
            actor_type=actor_type,
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            payload={
                "execution_id": str(execution.id),
                "proposal_id": str(proposal.id),
                "reason": reason,
                "restored_actions": restored_actions,
            },
        )
    except Exception as exc:
        execution.rollback_status = "failed"
        execution.rollback_result = {"error": str(exc), "reason": reason, "previous_state": prev}
        execution.rolled_back_at = datetime.now(UTC)
        write_audit(
            db,
            event="execution.rollback_failed",
            actor=actor,
            actor_type=actor_type,
            incident_id=proposal.incident_id,
            run_id=proposal.run_id,
            payload={
                "execution_id": str(execution.id),
                "proposal_id": str(proposal.id),
                "error": str(exc),
            },
        )

    db.commit()
    db.refresh(execution)
    return execution
