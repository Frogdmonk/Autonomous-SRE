"""LangGraph investigation nodes: evidence collection, RAG, hypotheses, validation."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from agents.investigator.prompts import (
    INVESTIGATION_SYSTEM_PROMPT,
    build_hypothesis_user_prompt,
)
from agents.investigator.tools import (
    TelemetryToolRegistry,
    ToolExecutionError,
    get_topology_neighbourhood,
    load_topology,
)
from agents.root_cause_analyzer.validator import validate_hypotheses
from agents.schemas import (
    Hypothesis,
    HypothesisCategory,
    HypothesisGenerationOutput,
    InvestigationReport,
)
from integrations.groq.client import GroqClient, GroqClientError
from workflows.state import InvestigationState

HistoryRetrieverFn = Callable[[str, int], Awaitable[list[dict[str, Any]]]]
StepRecorderFn = Callable[[dict[str, Any]], None]

MAX_EXTRA_TOOL_CALLS = 4
MAX_EVIDENCE_LOOPS = 2
MAX_CITATION_RETRIES = 1


def _record_step(
    state: InvestigationState,
    *,
    node: str,
    status: str,
    started_at: float,
    output_ref: dict[str, Any] | None = None,
    error: str | None = None,
    step_recorder: StepRecorderFn | None = None,
) -> list[dict[str, Any]]:
    step = {
        "node": node,
        "status": status,
        "latency_ms": int((time.perf_counter() - started_at) * 1000),
        "output_ref": output_ref or {},
        "error": error,
    }
    if step_recorder is not None:
        step_recorder(step)
    return [*list(state.get("steps", [])), step]


def build_deterministic_history_query(
    incident: dict[str, Any], evidence: dict[str, dict[str, Any]]
) -> str:
    """Build a retrieval query strictly from live incident metadata and evidence summaries."""
    parts = [
        str(incident.get("title", "")),
        f"service {incident.get('primary_service', '')}",
        f"severity {incident.get('severity', '')}",
    ]
    for ev_id in sorted(evidence.keys()):
        item = evidence[ev_id]
        if item.get("source") in ("metrics", "logs", "traces", "status"):
            parts.append(str(item.get("summary", "")))
    return " | ".join(p for p in parts if p).strip()[:1200]


def make_investigation_nodes(
    *,
    tools: TelemetryToolRegistry,
    llm: GroqClient,
    history_retriever: HistoryRetrieverFn | None = None,
    step_recorder: StepRecorderFn | None = None,
) -> dict[str, Callable[[InvestigationState], Awaitable[dict[str, Any]]]]:
    async def collect_evidence(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        incident = state.get("incident", {})
        primary = str(incident.get("primary_service", "checkout-api"))
        topology = state.get("topology") or load_topology(tools.topology_path)
        evidence = dict(state.get("evidence", {}))
        counter = int(state.get("evidence_counter", 0))
        gaps = list(state.get("gaps", []))
        extra_used = int(state.get("extra_tool_calls_used", 0))
        pending = list(state.get("pending_tool_requests", []))
        loop_count = int(state.get("evidence_loop_count", 0))

        calls: list[tuple[str, dict[str, Any]]] = []
        if not evidence:
            # Phase A: deterministic evidence pack for alerting service + topology neighbours
            calls.append(("get_service_topology", {}))
            neighbours = get_topology_neighbourhood(primary, topology)
            for svc in neighbours:
                if svc == "sim-db":
                    continue
                calls.extend(
                    [
                        ("get_service_status", {"service": svc, "window": "5m"}),
                        ("error_rate", {"service": svc, "window": "5m"}),
                        ("latency_p95", {"service": svc, "window": "5m"}),
                        ("request_rate", {"service": svc, "window": "5m"}),
                        ("cpu_usage", {"service": svc, "window": "5m"}),
                        ("db_pool_usage", {"service": svc, "window": "5m"}),
                        ("log_pattern_counts", {"service": svc, "window": "5m"}),
                        ("top_error_logs", {"service": svc, "window": "5m", "limit": 10}),
                        ("slow_traces", {"service": svc, "window": "5m", "min_ms": 500}),
                    ]
                )
        elif pending:
            # Phase B: bounded LLM-requested extra template calls (max 4 total)
            remaining = max(0, MAX_EXTRA_TOOL_CALLS - extra_used)
            for req in pending[:remaining]:
                calls.append((str(req.get("tool_name", "")), dict(req.get("params", {}))))
                extra_used += 1
            loop_count += 1

        # Pre-assign deterministic sequential evidence IDs
        scheduled: list[tuple[str, str, dict[str, Any]]] = []
        for tool_name, params in calls:
            counter += 1
            scheduled.append((f"EV-{counter:04d}", tool_name, params))

        async def _run_one(ev_id: str, tname: str, params: dict[str, Any]) -> tuple[str, Any]:
            try:
                item = await tools.execute(tname, params, evidence_id=ev_id)
                return ("ok", item)
            except ToolExecutionError as exc:
                return ("gap", f"{tname}({params}) failed [{exc.code}]: {exc.message}")
            except Exception as exc:
                return ("gap", f"{tname}({params}) unexpected error: {exc}")

        results = await asyncio.gather(*(_run_one(eid, tn, pr) for eid, tn, pr in scheduled))
        added = 0
        for kind, payload in results:
            if kind == "ok":
                evidence[payload.id] = payload.model_dump(mode="json")
                added += 1
            else:
                gaps.append(str(payload))

        steps = _record_step(
            state,
            node="collect_evidence",
            status="succeeded",
            started_at=t0,
            output_ref={
                "evidence_added": added,
                "total_evidence": len(evidence),
                "gaps": len(gaps),
            },
            step_recorder=step_recorder,
        )
        return {
            "topology": topology,
            "evidence": evidence,
            "evidence_counter": counter,
            "gaps": gaps,
            "pending_tool_requests": [],
            "extra_tool_calls_used": extra_used,
            "evidence_loop_count": loop_count,
            "needs_more_evidence": False,
            "steps": steps,
        }

    async def normalize_evidence(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        evidence = state.get("evidence", {})
        by_source: dict[str, int] = {}
        summary_lines: list[str] = []
        for ev_id in sorted(evidence.keys()):
            item = evidence[ev_id]
            src = str(item.get("source", "unknown"))
            by_source[src] = by_source.get(src, 0) + 1
            summary_lines.append(f"[{ev_id}] ({src}) {item.get('summary', '')}")
        normalized = "\n".join(summary_lines)
        steps = _record_step(
            state,
            node="normalize_evidence",
            status="succeeded",
            started_at=t0,
            output_ref={"counts_by_source": by_source},
            step_recorder=step_recorder,
        )
        return {"normalized_summary": normalized, "steps": steps}

    async def retrieve_history(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        gaps = list(state.get("gaps", []))
        if history_retriever is None:
            steps = _record_step(
                state,
                node="retrieve_history",
                status="skipped",
                started_at=t0,
                output_ref={"reason": "no_retriever_configured"},
                step_recorder=step_recorder,
            )
            return {"historical_matches": list(state.get("historical_matches", [])), "steps": steps}

        query = build_deterministic_history_query(
            state.get("incident", {}), state.get("evidence", {})
        )
        try:
            matches = await history_retriever(query, 5)
            steps = _record_step(
                state,
                node="retrieve_history",
                status="succeeded",
                started_at=t0,
                output_ref={"match_count": len(matches), "query_chars": len(query)},
                step_recorder=step_recorder,
            )
            return {"historical_matches": matches[:5], "steps": steps}
        except Exception as exc:
            gaps.append(f"Historical incident retrieval unavailable: {exc}")
            steps = _record_step(
                state,
                node="retrieve_history",
                status="failed",
                started_at=t0,
                error=str(exc),
                step_recorder=step_recorder,
            )
            return {"historical_matches": [], "gaps": gaps, "steps": steps}

    async def generate_hypotheses(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        evidence = state.get("evidence", {})
        live_count = sum(
            1
            for item in evidence.values()
            if item.get("source") in ("metrics", "logs", "traces", "status")
        )
        if live_count == 0:
            fallback = Hypothesis(
                id="HYP-01",
                category=HypothesisCategory.UNKNOWN,
                culprit_service="unknown",
                statement="No live telemetry evidence was retrieved for this incident.",
                confidence_score=0.2,
                supporting_evidence_ids=[],
                missing_evidence=["Live metrics, logs, and traces were unavailable."],
            )
            steps = _record_step(
                state,
                node="generate_hypotheses",
                status="succeeded",
                started_at=t0,
                output_ref={"fallback": "no_live_evidence"},
                step_recorder=step_recorder,
            )
            return {
                "hypotheses": [fallback.model_dump(mode="json")],
                "needs_more_evidence": False,
                "pending_tool_requests": [],
                "model": llm.model_name,
                "steps": steps,
            }

        remaining_calls = max(0, MAX_EXTRA_TOOL_CALLS - int(state.get("extra_tool_calls_used", 0)))
        user_prompt = build_hypothesis_user_prompt(
            incident=state.get("incident", {}),
            evidence=evidence,
            historical_matches=list(state.get("historical_matches", [])),
            gaps=list(state.get("gaps", [])),
            validation_errors=list(state.get("validation_errors", [])),
            remaining_extra_calls=remaining_calls,
        )

        try:
            res = await llm.structured_output(
                HypothesisGenerationOutput,
                system_prompt=INVESTIGATION_SYSTEM_PROMPT,
                user_prompt=user_prompt,
            )
        except GroqClientError as exc:
            steps = _record_step(
                state,
                node="generate_hypotheses",
                status="failed",
                started_at=t0,
                error=str(exc),
                step_recorder=step_recorder,
            )
            return {
                "status": "failed",
                "error": f"LLM hypothesis generation failed: {exc}",
                "model": llm.model_name,
                "steps": steps,
            }

        parsed = res.parsed
        steps = _record_step(
            state,
            node="generate_hypotheses",
            status="succeeded",
            started_at=t0,
            output_ref={
                "hypothesis_count": len(parsed.hypotheses),
                "repaired": res.repaired,
                "requested_tools": len(parsed.requested_tools),
                "prompt_tokens": res.usage.prompt_tokens,
                "completion_tokens": res.usage.completion_tokens,
                "total_tokens": res.usage.total_tokens,
                "provider": res.provider,
                "model_name": res.model_name,
            },
            step_recorder=step_recorder,
        )
        return {
            "hypotheses": [h.model_dump(mode="json") for h in parsed.hypotheses],
            "needs_more_evidence": parsed.needs_more_evidence and bool(parsed.requested_tools),
            "pending_tool_requests": [r.model_dump(mode="json") for r in parsed.requested_tools],
            "model": llm.model_name,
            "steps": steps,
        }

    async def validate_hypotheses_node(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        if state.get("status") == "failed":
            return {}

        raw_models = [Hypothesis.model_validate(h) for h in state.get("hypotheses", [])]
        outcome = validate_hypotheses(
            raw_models,
            state.get("evidence", {}),
            list(state.get("historical_matches", [])),
        )
        citation_retries = int(state.get("citation_retry_count", 0))

        if (
            not outcome.valid
            and outcome.needs_regeneration
            and citation_retries < MAX_CITATION_RETRIES
        ):
            citation_retries += 1
            steps = _record_step(
                state,
                node="validate_hypotheses",
                status="failed",
                started_at=t0,
                output_ref={"action": "retry_generation", "errors": outcome.errors},
                error="; ".join(outcome.errors),
                step_recorder=step_recorder,
            )
            return {
                "validation_errors": outcome.errors,
                "citation_retry_count": citation_retries,
                "steps": steps,
            }

        if not outcome.valid:
            if outcome.hypotheses:
                steps = _record_step(
                    state,
                    node="validate_hypotheses",
                    status="succeeded",
                    started_at=t0,
                    output_ref={
                        "validated_count": len(outcome.hypotheses),
                        "dropped_errors": outcome.errors,
                    },
                    step_recorder=step_recorder,
                )
                return {
                    "hypotheses": [h.model_dump(mode="json") for h in outcome.hypotheses],
                    "validation_errors": [],
                    "needs_more_evidence": False,
                    "steps": steps,
                }
            # Exhausted regeneration retry with zero valid hypotheses -> safe unknown fallback
            fallback = Hypothesis(
                id="HYP-01",
                category=HypothesisCategory.UNKNOWN,
                culprit_service=str(state.get("incident", {}).get("primary_service", "unknown")),
                statement="Unable to validate cited root-cause hypotheses after retry.",
                confidence_score=0.2,
                supporting_evidence_ids=[],
                missing_evidence=outcome.errors,
            )
            steps = _record_step(
                state,
                node="validate_hypotheses",
                status="succeeded",
                started_at=t0,
                output_ref={"fallback": "validation_exhausted", "errors": outcome.errors},
                step_recorder=step_recorder,
            )
            return {
                "hypotheses": [fallback.model_dump(mode="json")],
                "validation_errors": [],
                "needs_more_evidence": False,
                "steps": steps,
            }

        steps = _record_step(
            state,
            node="validate_hypotheses",
            status="succeeded",
            started_at=t0,
            output_ref={"validated_count": len(outcome.hypotheses)},
            step_recorder=step_recorder,
        )
        return {
            "hypotheses": [h.model_dump(mode="json") for h in outcome.hypotheses],
            "validation_errors": [],
            "steps": steps,
        }

    async def build_report(state: InvestigationState) -> dict[str, Any]:
        t0 = time.perf_counter()
        evidence = state.get("evidence", {})
        evidence_index = [
            {
                "id": ev_id,
                "source": item.get("source"),
                "template_id": item.get("template_id"),
                "summary": item.get("summary"),
            }
            for ev_id, item in sorted(evidence.items())
        ]
        hyps = [Hypothesis.model_validate(h) for h in state.get("hypotheses", [])]
        report = InvestigationReport(
            incident_id=str(state.get("incident_id", "")),
            run_id=str(state.get("run_id", "")),
            hypotheses=hyps,
            evidence_index=evidence_index,
            historical_matches=list(state.get("historical_matches", [])),
            gaps=list(state.get("gaps", [])),
            model=str(state.get("model", "")),
            status=str(state.get("status", "completed")),
        )
        steps = _record_step(
            state,
            node="build_report",
            status="succeeded",
            started_at=t0,
            output_ref={"hypotheses": len(hyps), "evidence": len(evidence_index)},
            step_recorder=step_recorder,
        )
        return {"report": report.model_dump(mode="json"), "steps": steps}

    return {
        "collect_evidence": collect_evidence,
        "normalize_evidence": normalize_evidence,
        "retrieve_history": retrieve_history,
        "generate_hypotheses": generate_hypotheses,
        "validate_hypotheses": validate_hypotheses_node,
        "build_report": build_report,
    }
