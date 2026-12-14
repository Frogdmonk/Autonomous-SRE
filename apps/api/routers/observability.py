"""Unified Live Glass-Box Observability endpoint (Grafana, Tempo, Loki, RAG, AI)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from apps.api.db import get_db
from apps.api.models import (
    AgentRun,
    AgentStep,
    AuditLogRow,
    EvidenceItemRow,
    HistoricalIncidentRow,
    HistoricalMatchRow,
    HypothesisRow,
    Incident,
    MonitoredTargetRow,
    RemediationProposalRow,
    TargetEventRow,
    TargetProbeRow,
)
from integrations.sim_controller.client import SimControllerClient, SimControllerError

router = APIRouter(prefix="/observability", tags=["observability"])


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).isoformat()
    return dt.astimezone(UTC).isoformat()


async def _fetch_live_telemetry(prometheus_url: str) -> tuple[bool, dict[str, Any]]:
    url = f"{prometheus_url.rstrip('/')}/api/observability/live"
    try:
        async with httpx.AsyncClient(timeout=2.5, trust_env=False) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                return True, resp.json()
    except Exception:
        pass
    return False, {
        "generated_at": datetime.now(UTC).timestamp(),
        "services": {},
        "series": {},
        "alerts": [],
        "topology_edges": [],
        "traces": [],
        "logs": [],
    }


async def _fetch_sim_state(sim_url: str, sim_token: str) -> tuple[bool, dict[str, Any]]:
    client = SimControllerClient(sim_url, sim_token, timeout_seconds=3.0)
    try:
        state = await client.get_state()
        return True, state.get("services", {})
    except SimControllerError:
        return False, {}
    except Exception:
        return False, {}


def _load_run_agent_details(
    db: Session, target_run: AgentRun | None, target_incident: Incident | None
) -> dict[str, Any]:
    steps_out: list[dict[str, Any]] = []
    evidence_out: list[dict[str, Any]] = []
    hyps_out: list[dict[str, Any]] = []
    matches_out: list[dict[str, Any]] = []
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    repaired_calls = 0
    providers_used: list[str] = []
    models_used: list[str] = []

    if target_run is not None:
        steps = list(
            db.execute(
                select(AgentStep)
                .where(AgentStep.run_id == target_run.id)
                .order_by(AgentStep.created_at.asc())
            ).scalars()
        )
        for s in steps:
            ref = s.output_ref or {}
            if isinstance(ref, dict):
                prompt_tokens += int(ref.get("prompt_tokens") or 0)
                completion_tokens += int(ref.get("completion_tokens") or 0)
                total_tokens += int(ref.get("total_tokens") or 0)
                if ref.get("repaired"):
                    repaired_calls += 1
                prov = ref.get("provider")
                if isinstance(prov, str) and prov and prov not in providers_used:
                    providers_used.append(prov)
                mdl = ref.get("model_name")
                if isinstance(mdl, str) and mdl and mdl not in models_used:
                    models_used.append(mdl)
            steps_out.append(
                {
                    "id": str(s.id),
                    "node": s.node,
                    "status": s.status,
                    "latency_ms": s.latency_ms,
                    "output_ref": s.output_ref,
                    "error": s.error,
                    "created_at": _iso_utc(s.created_at),
                }
            )

        evs = list(
            db.execute(
                select(EvidenceItemRow)
                .where(EvidenceItemRow.run_id == target_run.id)
                .order_by(EvidenceItemRow.evidence_code.asc())
            ).scalars()
        )
        evidence_out = [
            {
                "code": e.evidence_code,
                "source": e.source,
                "template_id": e.template_id,
                "query": e.query,
                "summary": e.summary,
                "params": e.params,
            }
            for e in evs
        ]

        hyps = list(
            db.execute(
                select(HypothesisRow)
                .where(HypothesisRow.run_id == target_run.id)
                .order_by(HypothesisRow.rank.asc())
            ).scalars()
        )
        hyps_out = [
            {
                "rank": h.rank,
                "category": h.category,
                "culprit_service": h.culprit_service,
                "statement": h.statement,
                "confidence": h.confidence,
                "confidence_level": h.confidence_level,
                "supporting_evidence_ids": h.supporting_evidence_ids,
                "historical_support_ids": h.historical_support_ids,
            }
            for h in hyps
        ]

        match_rows = list(
            db.execute(
                select(HistoricalMatchRow, HistoricalIncidentRow)
                .join(
                    HistoricalIncidentRow,
                    HistoricalMatchRow.historical_id == HistoricalIncidentRow.id,
                )
                .where(HistoricalMatchRow.run_id == target_run.id)
                .order_by(HistoricalMatchRow.score.desc())
            ).all()
        )
        matches_out = [
            {
                "slug": hist.slug,
                "title": hist.title,
                "root_cause_category": hist.root_cause_category,
                "culprit_service": hist.culprit_service,
                "resolution": hist.resolution,
                "score": round(float(m.score), 4),
                "mode": m.mode,
            }
            for m, hist in match_rows
        ]

    return {
        "active_run": (
            {
                "run_id": str(target_run.id),
                "incident_id": str(target_run.incident_id),
                "incident_title": target_incident.title if target_incident else "",
                "incident_status": target_incident.status if target_incident else "",
                "severity": target_incident.severity if target_incident else "warning",
                "primary_service": target_incident.primary_service if target_incident else "",
                "run_status": target_run.status,
                "model": target_run.model,
                "started_at": _iso_utc(target_run.started_at),
                "finished_at": _iso_utc(target_run.finished_at),
            }
            if target_run is not None
            else None
        ),
        "steps": steps_out,
        "evidence": evidence_out,
        "hypotheses": hyps_out,
        "historical_matches": matches_out,
        "llm_telemetry": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "repaired_calls": repaired_calls,
            "providers_used": providers_used,
            "models_used": models_used,
        },
    }


@router.get("/live")
async def get_live_observability(
    request: Request,
    incident_id: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    cfg = request.app.state.settings

    telemetry_ok, telemetry = await _fetch_live_telemetry(cfg.prometheus_url)
    sim_ok, sim_services = await _fetch_sim_state(
        cfg.sim_controller_url, cfg.sim_controller_token
    )

    # Pick the target run: requested incident_id -> any currently running/awaiting -> latest run
    target_run: AgentRun | None = None
    target_incident: Incident | None = None

    if incident_id:
        try:
            import uuid

            inc_uuid = uuid.UUID(incident_id)
            target_incident = db.get(Incident, inc_uuid)
            if target_incident is not None:
                target_run = (
                    db.execute(
                        select(AgentRun)
                        .where(AgentRun.incident_id == inc_uuid)
                        .order_by(AgentRun.started_at.desc())
                    )
                    .scalars()
                    .first()
                )
        except ValueError:
            pass

    if target_run is None:
        active_runs = list(
            db.execute(
                select(AgentRun)
                .where(AgentRun.status.in_(("running", "awaiting_approval")))
                .order_by(AgentRun.started_at.desc())
            ).scalars()
        )
        now_utc = datetime.now(UTC)
        for cand in active_runs:
            if cand.status == "awaiting_approval":
                has_live_prop = (
                    db.execute(
                        select(RemediationProposalRow.id).where(
                            RemediationProposalRow.run_id == cand.id,
                            RemediationProposalRow.status == "awaiting_approval",
                            (RemediationProposalRow.expires_at.is_(None))
                            | (RemediationProposalRow.expires_at > now_utc),
                        )
                    ).first()
                    is not None
                )
                if not has_live_prop:
                    cand.status = "escalated"
                    cand.finished_at = now_utc
                    cand_inc = db.get(Incident, cand.incident_id)
                    if cand_inc is not None and cand_inc.status == "awaiting_approval":
                        cand_inc.status = "escalated"
                    db.commit()
                    continue
            target_run = cand
            break
    if target_run is None:
        target_run = (
            db.execute(select(AgentRun).order_by(AgentRun.started_at.desc()))
            .scalars()
            .first()
        )
    if target_run is not None and target_incident is None:
        target_incident = db.get(Incident, target_run.incident_id)

    steps_out: list[dict[str, Any]] = []
    evidence_out: list[dict[str, Any]] = []
    hyps_out: list[dict[str, Any]] = []
    matches_out: list[dict[str, Any]] = []

    if target_run is not None:
        steps = list(
            db.execute(
                select(AgentStep)
                .where(AgentStep.run_id == target_run.id)
                .order_by(AgentStep.created_at.asc())
            ).scalars()
        )
        steps_out = [
            {
                "id": str(s.id),
                "node": s.node,
                "status": s.status,
                "latency_ms": s.latency_ms,
                "output_ref": s.output_ref,
                "error": s.error,
                "created_at": _iso_utc(s.created_at),
            }
            for s in steps
        ]

        evs = list(
            db.execute(
                select(EvidenceItemRow)
                .where(EvidenceItemRow.run_id == target_run.id)
                .order_by(EvidenceItemRow.evidence_code.asc())
            ).scalars()
        )
        evidence_out = [
            {
                "code": e.evidence_code,
                "source": e.source,
                "template_id": e.template_id,
                "query": e.query,
                "summary": e.summary,
                "params": e.params,
            }
            for e in evs
        ]

        hyps = list(
            db.execute(
                select(HypothesisRow)
                .where(HypothesisRow.run_id == target_run.id)
                .order_by(HypothesisRow.rank.asc())
            ).scalars()
        )
        hyps_out = [
            {
                "rank": h.rank,
                "category": h.category,
                "culprit_service": h.culprit_service,
                "statement": h.statement,
                "confidence": h.confidence,
                "confidence_level": h.confidence_level,
                "supporting_evidence_ids": h.supporting_evidence_ids,
                "historical_support_ids": h.historical_support_ids,
            }
            for h in hyps
        ]

        match_rows = list(
            db.execute(
                select(HistoricalMatchRow, HistoricalIncidentRow)
                .join(
                    HistoricalIncidentRow,
                    HistoricalMatchRow.historical_id == HistoricalIncidentRow.id,
                )
                .where(HistoricalMatchRow.run_id == target_run.id)
                .order_by(HistoricalMatchRow.score.desc())
            ).all()
        )
        matches_out = [
            {
                "slug": hist.slug,
                "title": hist.title,
                "root_cause_category": hist.root_cause_category,
                "culprit_service": hist.culprit_service,
                "resolution": hist.resolution,
                "score": round(float(m.score), 4),
                "mode": m.mode,
            }
            for m, hist in match_rows
        ]

    # Pending human-in-the-loop proposal (if any)
    pending_prop_row = (
        db.execute(
            select(RemediationProposalRow)
            .where(RemediationProposalRow.status == "awaiting_approval")
            .order_by(RemediationProposalRow.created_at.desc())
        )
        .scalars()
        .first()
    )
    pending_proposal: dict[str, Any] | None = None
    if pending_prop_row is not None:
        prop_inc = db.get(Incident, pending_prop_row.incident_id)
        pending_proposal = {
            "id": str(pending_prop_row.id),
            "incident_id": str(pending_prop_row.incident_id),
            "incident_title": prop_inc.title if prop_inc else "Incident",
            "action_type": pending_prop_row.action_type,
            "target_service": pending_prop_row.target_service,
            "params": pending_prop_row.params,
            "risk_level": pending_prop_row.risk_level,
            "rationale": pending_prop_row.rationale,
            "expected_outcome": pending_prop_row.expected_outcome,
            "rollback_plan": pending_prop_row.rollback_plan,
            "expires_at": _iso_utc(pending_prop_row.expires_at),
        }

    # Recent system audit events
    audit_rows = list(
        db.execute(
            select(AuditLogRow).order_by(AuditLogRow.id.desc()).limit(25)
        ).scalars()
    )
    events_out = [
        {
            "id": a.id,
            "ts": _iso_utc(a.ts),
            "actor": a.actor,
            "actor_type": a.actor_type,
            "event": a.event,
            "incident_id": str(a.incident_id) if a.incident_id else None,
            "payload": a.payload,
        }
        for a in audit_rows
    ]

    rag_count = db.execute(select(func.count(HistoricalIncidentRow.id))).scalar() or 0
    active_fault_count = sum(
        len(svc_info.get("active_faults", {})) for svc_info in sim_services.values()
    )

    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    repaired_calls = 0
    providers_used: list[str] = []
    models_used: list[str] = []
    for st in steps_out:
        ref = st.get("output_ref") or {}
        if isinstance(ref, dict):
            prompt_tokens += int(ref.get("prompt_tokens") or 0)
            completion_tokens += int(ref.get("completion_tokens") or 0)
            total_tokens += int(ref.get("total_tokens") or 0)
            if ref.get("repaired"):
                repaired_calls += 1
            prov = ref.get("provider")
            if isinstance(prov, str) and prov and prov not in providers_used:
                providers_used.append(prov)
            mdl = ref.get("model_name")
            if isinstance(mdl, str) and mdl and mdl not in models_used:
                models_used.append(mdl)

    return {
        "generated_at": _iso_utc(datetime.now(UTC)),
        "stack": {
            "prometheus_grafana": {
                "status": "live" if telemetry_ok else "offline",
                "firing_alerts": len(telemetry.get("alerts", [])),
                "scraped_services": sum(
                    1 for s in telemetry.get("services", {}).values() if s.get("up") == 1
                ),
                "total_services": len(telemetry.get("services", {})) or 7,
            },
            "tempo": {
                "status": "live" if telemetry_ok else "offline",
                "traces_buffered": len(telemetry.get("traces", [])),
                "error_traces": sum(
                    1 for t in telemetry.get("traces", []) if t.get("has_error")
                ),
            },
            "loki": {
                "status": "live" if telemetry_ok else "offline",
                "logs_buffered": len(telemetry.get("logs", [])),
                "error_logs": sum(
                    1
                    for lg in telemetry.get("logs", [])
                    if str(lg.get("level", "")).upper() in ("ERROR", "CRITICAL")
                ),
            },
            "rag_memory": {
                "status": "live",
                "indexed_incidents": int(rag_count),
                "mode": cfg.retrieval_mode,
                "embedding_model": cfg.embedding_model,
            },
            "agent_ai": {
                "status": target_run.status if target_run else "idle",
                "provider": cfg.llm_provider,
                "primary_model": cfg.groq_model,
                "fallback_model": cfg.gemini_model,
                "active_model": target_run.model if target_run else cfg.groq_model,
            },
            "sim_controller": {
                "status": "live" if sim_ok else "offline",
                "active_faults": active_fault_count,
            },
            "voice_alerts": __import__(
                "alerting.vobizCaller", fromlist=["get_vobiz_live_status"]
            ).get_vobiz_live_status(),
        },
        "telemetry": telemetry,
        "sim_state": sim_services,
        "agent": {
            "active_run": (
                {
                    "run_id": str(target_run.id),
                    "incident_id": str(target_run.incident_id),
                    "incident_title": target_incident.title if target_incident else "",
                    "incident_status": target_incident.status if target_incident else "",
                    "severity": target_incident.severity if target_incident else "warning",
                    "primary_service": target_incident.primary_service if target_incident else "",
                    "run_status": target_run.status,
                    "model": target_run.model,
                    "started_at": _iso_utc(target_run.started_at),
                    "finished_at": _iso_utc(target_run.finished_at),
                }
                if target_run is not None
                else None
            ),
            "steps": steps_out,
            "evidence": evidence_out,
            "hypotheses": hyps_out,
            "historical_matches": matches_out,
            "pending_proposal": pending_proposal,
            "llm_telemetry": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "repaired_calls": repaired_calls,
                "providers_used": providers_used,
                "models_used": models_used,
            },
        },
        "events": events_out,
    }


_ROOT_DIR = Path(__file__).resolve().parents[3]
_RETRIEVAL_EVAL_JSON = _ROOT_DIR / "evaluation" / "results" / "retrieval_eval.json"
_E2E_EVAL_JSON = _ROOT_DIR / "evaluation" / "results" / "e2e_eval_summary.json"

_SECURITY_INVARIANTS = [
    {
        "id": "SEC-01",
        "title": "No Shell Execution by LLM",
        "rule": "Fixed 5-action Pydantic allowlist only; run_shell & arbitrary paths rejected.",
        "test": "test_negative_5_unknown_action_type_rejected_by_policy",
    },
    {
        "id": "SEC-02",
        "title": "No docker.sock & Typed Queries Only",
        "rule": "Zero docker.sock mounts; LLM invokes 10 validated telemetry templates only.",
        "test": "test_tool_registry_rejects_invalid_calls",
    },
    {
        "id": "SEC-03",
        "title": "Human Gate Binding & Hash Integrity",
        "rule": "Mandatory LangGraph interrupt() + SHA-256 params_hash check before execution.",
        "test": "test_negative_9_mutated_params_after_approval_invalidates_approval",
    },
    {
        "id": "SEC-04",
        "title": "Single-Use Operator Approval & TTL",
        "rule": "UNIQUE(proposal_id), required X-Operator header, and automatic expiry.",
        "test": "test_negative_3_execute_after_expiry_refused",
    },
    {
        "id": "SEC-05",
        "title": "Prompt Injection Delimiting",
        "rule": "Untrusted logs sanitized & wrapped in <telemetry_data>; cannot forge tools.",
        "test": "test_negative_12_prompt_injection_in_logs_cannot_create_tool_path",
    },
    {
        "id": "SEC-06",
        "title": "Append-Only Audit Trail",
        "rule": "SQL trigger blocks UPDATE and DELETE on audit_log permanently.",
        "test": "test_negative_11_audit_log_update_and_delete_blocked_by_trigger",
    },
]


@router.get("/benchmarks")
async def get_benchmarks(db: Session = Depends(get_db)) -> dict[str, Any]:
    retrieval_data: dict[str, Any] | None = None
    if _RETRIEVAL_EVAL_JSON.exists():
        try:
            retrieval_data = json.loads(_RETRIEVAL_EVAL_JSON.read_text(encoding="utf-8"))
        except Exception:
            retrieval_data = None

    e2e_data: dict[str, Any] | None = None
    if _E2E_EVAL_JSON.exists():
        try:
            e2e_data = json.loads(_E2E_EVAL_JSON.read_text(encoding="utf-8"))
        except Exception:
            e2e_data = None

    total_incidents = int(db.execute(select(func.count(Incident.id))).scalar() or 0)
    resolved_incidents = int(
        db.execute(
            select(func.count(Incident.id)).where(Incident.status == "resolved")
        ).scalar()
        or 0
    )
    total_runs = int(db.execute(select(func.count(AgentRun.id))).scalar() or 0)
    total_audit = int(db.execute(select(func.count(AuditLogRow.id))).scalar() or 0)
    total_rag = int(db.execute(select(func.count(HistoricalIncidentRow.id))).scalar() or 0)

    return {
        "generated_at": _iso_utc(datetime.now(UTC)),
        "live_stats": {
            "total_incidents": total_incidents,
            "resolved_incidents": resolved_incidents,
            "total_agent_runs": total_runs,
            "total_audit_events": total_audit,
            "indexed_rag_records": total_rag,
        },
        "retrieval": retrieval_data,
        "e2e": e2e_data,
        "security_invariants": _SECURITY_INVARIANTS,
    }


@router.get("/live-targets")
async def get_live_targets_observability(
    target_id: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    targets = list(
        db.execute(
            select(MonitoredTargetRow).order_by(MonitoredTargetRow.created_at.desc())
        ).scalars()
    )

    target_summaries: list[dict[str, Any]] = []
    selected: MonitoredTargetRow | None = None

    for row in targets:
        if target_id and str(row.id) == target_id:
            selected = row
        probes = list(
            db.execute(
                select(TargetProbeRow)
                .where(TargetProbeRow.target_id == row.id)
                .order_by(TargetProbeRow.id.desc())
                .limit(24)
            ).scalars()
        )
        ev_count = int(
            db.execute(
                select(func.count(TargetEventRow.id)).where(TargetEventRow.target_id == row.id)
            ).scalar()
            or 0
        )
        total_p = len(probes)
        ok_p = sum(1 for p in probes if p.ok)
        target_summaries.append(
            {
                "id": str(row.id),
                "name": row.name,
                "url": row.url,
                "kind": row.kind,
                "ingest_key": row.ingest_key,
                "last_status": row.last_status,
                "last_http_status": row.last_http_status,
                "last_latency_ms": row.last_latency_ms,
                "last_error": row.last_error,
                "latency_threshold_ms": row.latency_threshold_ms,
                "uptime_pct": round(ok_p * 100.0 / total_p, 1) if total_p > 0 else None,
                "event_count": ev_count,
                "last_checked_at": _iso_utc(row.last_checked_at),
            }
        )

    if selected is None and targets:
        selected = targets[0]

    if selected is None:
        return {
            "generated_at": _iso_utc(datetime.now(UTC)),
            "targets": [],
            "selected_target": None,
            "topology": None,
            "series": [],
            "status_breakdown": {"ok_2xx": 0, "err_4xx": 0, "err_5xx": 0, "js_errors": 0},
            "waterfall": [],
            "logs": [],
            "agent": _load_run_agent_details(db, None, None),
        }

    sel_summary = next(t for t in target_summaries if t["id"] == str(selected.id))
    origin_host = urlparse(selected.url).netloc or selected.name

    probes = list(
        db.execute(
            select(TargetProbeRow)
            .where(TargetProbeRow.target_id == selected.id)
            .order_by(TargetProbeRow.id.desc())
            .limit(40)
        ).scalars()
    )
    events = list(
        db.execute(
            select(TargetEventRow)
            .where(TargetEventRow.target_id == selected.id)
            .order_by(TargetEventRow.id.desc())
            .limit(80)
        ).scalars()
    )

    # Group real downstream API/resource hosts called by the latched page
    downstream_buckets: dict[str, dict[str, Any]] = {}
    status_breakdown = {"ok_2xx": 0, "err_4xx": 0, "err_5xx": 0, "js_errors": 0}
    waterfall: list[dict[str, Any]] = []
    series_raw: list[dict[str, Any]] = []

    for p in probes:
        st = int(p.http_status or 0)
        if 200 <= st < 400:
            status_breakdown["ok_2xx"] += 1
        elif 400 <= st < 500:
            status_breakdown["err_4xx"] += 1
        else:
            status_breakdown["err_5xx"] += 1

        parsed_u = urlparse(selected.url)
        waterfall.append(
            {
                "id": f"probe-{p.id}",
                "method": "GET",
                "url": selected.url,
                "host": origin_host,
                "path": (parsed_u.path or "/") + (f"?{parsed_u.query}" if parsed_u.query else ""),
                "status": p.http_status,
                "duration_ms": round(float(p.latency_ms), 1),
                "level": "error" if not p.ok else "info",
                "event_type": "http_probe",
                "source": "prober",
                "ts": _iso_utc(p.checked_at),
            }
        )
        series_raw.append(
            {
                "ts": _iso_utc(p.checked_at),
                "latency_ms": round(float(p.latency_ms), 1),
                "ok": p.ok,
                "status": p.http_status or 0,
                "source": "probe",
            }
        )

    for ev in events:
        meta = ev.meta or {}
        if ev.event_type in ("js_error", "unhandled_rejection"):
            status_breakdown["js_errors"] += 1
            continue
        if ev.event_type in (
            "net_call",
            "fetch_error",
            "xhr_error",
            "slow_fetch",
            "fetch_network_error",
        ):
            st = int(meta.get("status") or 0)
            dur = float(meta.get("duration_ms") or 0.0)
            if 200 <= st < 400:
                status_breakdown["ok_2xx"] += 1
            elif 400 <= st < 500:
                status_breakdown["err_4xx"] += 1
            else:
                status_breakdown["err_5xx"] += 1

            host = str(meta.get("target_host") or (urlparse(ev.url or "").netloc or origin_host))
            path = str(meta.get("path") or (urlparse(ev.url or "").path or "/"))
            method = str(meta.get("method") or "GET")
            bucket = downstream_buckets.setdefault(
                host,
                {
                    "host": host,
                    "calls": 0,
                    "errors": 0,
                    "latencies": [],
                    "last_status": st,
                    "sample_paths": [],
                },
            )
            bucket["calls"] += 1
            if st == 0 or st >= 400 or ev.level == "error":
                bucket["errors"] += 1
            bucket["latencies"].append(dur)
            if path and path not in bucket["sample_paths"] and len(bucket["sample_paths"]) < 3:
                bucket["sample_paths"].append(path)

            waterfall.append(
                {
                    "id": f"ev-{ev.id}",
                    "method": method,
                    "url": ev.url or selected.url,
                    "host": host,
                    "path": path,
                    "status": st or None,
                    "duration_ms": round(dur, 1),
                    "level": ev.level,
                    "event_type": ev.event_type,
                    "source": ev.source,
                    "ts": _iso_utc(ev.created_at),
                }
            )
            series_raw.append(
                {
                    "ts": _iso_utc(ev.created_at),
                    "latency_ms": round(dur, 1),
                    "ok": 200 <= st < 400,
                    "status": st,
                    "source": "browser",
                }
            )

    downstreams: list[dict[str, Any]] = []
    for b in downstream_buckets.values():
        lats = sorted(b["latencies"])
        avg_ms = round(sum(lats) / len(lats), 1) if lats else 0.0
        p95_ms = round(lats[min(len(lats) - 1, int(0.95 * len(lats)))], 1) if lats else 0.0
        calls = b["calls"]
        errs = b["errors"]
        downstreams.append(
            {
                "host": b["host"],
                "calls": calls,
                "errors": errs,
                "error_rate_pct": round(errs * 100.0 / calls, 1) if calls > 0 else 0.0,
                "avg_ms": avg_ms,
                "p95_ms": p95_ms,
                "last_status": b["last_status"],
                "sample_paths": b["sample_paths"],
            }
        )
    downstreams.sort(key=lambda d: (-d["errors"], -d["calls"]))

    # Include the origin endpoint itself if browser hasn't made external calls yet
    if not downstreams:
        probe_lats = sorted(float(p.latency_ms) for p in probes)
        avg_p = round(sum(probe_lats) / len(probe_lats), 1) if probe_lats else 0.0
        p95_p = (
            round(probe_lats[min(len(probe_lats) - 1, int(0.95 * len(probe_lats)))], 1)
            if probe_lats
            else 0.0
        )
        p_errs = sum(1 for p in probes if not p.ok)
        downstreams.append(
            {
                "host": origin_host,
                "calls": len(probes),
                "errors": p_errs,
                "error_rate_pct": round(p_errs * 100.0 / len(probes), 1) if probes else 0.0,
                "avg_ms": avg_p,
                "p95_ms": p95_p,
                "last_status": selected.last_http_status or 0,
                "sample_paths": [urlparse(selected.url).path or "/"],
            }
        )

    waterfall.sort(key=lambda w: w["ts"] or "", reverse=True)
    series_raw.sort(key=lambda s: s["ts"] or "")

    logs_out: list[dict[str, Any]] = [
        {
            "id": f"ev-{e.id}",
            "ts": _iso_utc(e.created_at),
            "level": e.level.upper(),
            "event_type": e.event_type,
            "source": e.source,
            "message": e.message,
            "url": e.url,
            "stack": e.stack,
        }
        for e in events
    ]
    for p in probes[:15]:
        if not p.ok or float(p.latency_ms) > float(selected.latency_threshold_ms):
            logs_out.append(
                {
                    "id": f"probe-log-{p.id}",
                    "ts": _iso_utc(p.checked_at),
                    "level": "ERROR" if not p.ok else "WARNING",
                    "event_type": "http_probe",
                    "source": "prober",
                    "message": (
                        p.error_message
                        or f"Slow origin response: HTTP {p.http_status} in {p.latency_ms:.0f}ms"
                    ),
                    "url": selected.url,
                    "stack": p.body_snippet,
                }
            )
    logs_out.sort(key=lambda lg: lg["ts"] or "", reverse=True)

    # Find latest AI run for this live target
    target_inc = (
        db.execute(
            select(Incident)
            .where(Incident.primary_service == selected.name)
            .order_by(Incident.opened_at.desc())
        )
        .scalars()
        .first()
    )
    target_run: AgentRun | None = None
    if target_inc is not None:
        target_run = (
            db.execute(
                select(AgentRun)
                .where(AgentRun.incident_id == target_inc.id)
                .order_by(AgentRun.started_at.desc())
            )
            .scalars()
            .first()
        )

    total_calls = (
        status_breakdown["ok_2xx"]
        + status_breakdown["err_4xx"]
        + status_breakdown["err_5xx"]
    )
    total_errs = (
        status_breakdown["err_4xx"]
        + status_breakdown["err_5xx"]
        + status_breakdown["js_errors"]
    )

    return {
        "generated_at": _iso_utc(datetime.now(UTC)),
        "targets": target_summaries,
        "selected_target": sel_summary,
        "topology": {
            "origin": {
                "name": selected.name,
                "url": selected.url,
                "host": origin_host,
                "status": selected.last_status,
                "http_status": selected.last_http_status,
                "latency_ms": selected.last_latency_ms,
                "uptime_pct": sel_summary["uptime_pct"],
                "total_calls": total_calls,
                "error_calls": total_errs,
            },
            "downstreams": downstreams[:8],
        },
        "series": series_raw[-40:],
        "status_breakdown": status_breakdown,
        "waterfall": waterfall[:45],
        "logs": logs_out[:60],
        "agent": _load_run_agent_details(db, target_run, target_inc),
    }
