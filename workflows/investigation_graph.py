"""LangGraph state machine for the full incident investigation and remediation lifecycle."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from agents.investigator.nodes import (
    MAX_EVIDENCE_LOOPS,
    MAX_EXTRA_TOOL_CALLS,
    HistoryRetrieverFn,
    StepRecorderFn,
    make_investigation_nodes,
)
from agents.investigator.tools import TelemetryToolRegistry
from integrations.groq.client import GroqClient
from workflows.state import InvestigationState

NodeFn = Callable[[InvestigationState], Awaitable[dict[str, Any]]]


async def _noop_propose(state: InvestigationState) -> dict[str, Any]:
    return {"proposals": list(state.get("proposals", []))}


async def _noop_policy_check(state: InvestigationState) -> dict[str, Any]:
    return {}


async def _noop_approval_gate(state: InvestigationState) -> dict[str, Any]:
    return {}


async def _noop_execute_action(state: InvestigationState) -> dict[str, Any]:
    return {}


async def _noop_verify_recovery(state: InvestigationState) -> dict[str, Any]:
    return {}


async def _noop_escalate(state: InvestigationState) -> dict[str, Any]:
    return {"escalated": True, "status": state.get("status") or "escalated"}


async def _noop_postmortem(state: InvestigationState) -> dict[str, Any]:
    return {"status": state.get("status") or "completed"}


def build_investigation_graph(
    *,
    tools: TelemetryToolRegistry,
    llm: GroqClient,
    history_retriever: HistoryRetrieverFn | None = None,
    step_recorder: StepRecorderFn | None = None,
    remediation_nodes: dict[str, NodeFn] | None = None,
    postmortem_node: NodeFn | None = None,
    checkpointer: Any | None = None,
    investigation_only: bool = False,
) -> Any:
    """Compile the LangGraph workflow matching docs/architecture/agent-workflow.md."""
    inv = make_investigation_nodes(
        tools=tools,
        llm=llm,
        history_retriever=history_retriever,
        step_recorder=step_recorder,
    )
    rem = remediation_nodes or {}

    graph = StateGraph(InvestigationState)

    graph.add_node("collect_evidence", inv["collect_evidence"])
    graph.add_node("normalize_evidence", inv["normalize_evidence"])
    graph.add_node("retrieve_history", inv["retrieve_history"])
    graph.add_node("generate_hypotheses", inv["generate_hypotheses"])
    graph.add_node("validate_hypotheses", inv["validate_hypotheses"])
    graph.add_node("build_report", inv["build_report"])

    graph.add_node("propose_remediation", rem.get("propose_remediation", _noop_propose))
    graph.add_node("policy_check", rem.get("policy_check", _noop_policy_check))
    graph.add_node("approval_gate", rem.get("approval_gate", _noop_approval_gate))
    graph.add_node("execute_action", rem.get("execute_action", _noop_execute_action))
    graph.add_node("verify_recovery", rem.get("verify_recovery", _noop_verify_recovery))
    graph.add_node("escalate_to_human", rem.get("escalate_to_human", _noop_escalate))
    graph.add_node("generate_postmortem", postmortem_node or _noop_postmortem)

    graph.add_edge(START, "collect_evidence")
    graph.add_edge("collect_evidence", "normalize_evidence")
    graph.add_edge("normalize_evidence", "retrieve_history")
    graph.add_edge("retrieve_history", "generate_hypotheses")

    def _after_generate(state: InvestigationState) -> str:
        if state.get("status") == "failed":
            return "build_report"
        return "validate_hypotheses"

    graph.add_conditional_edges(
        "generate_hypotheses",
        _after_generate,
        {"validate_hypotheses": "validate_hypotheses", "build_report": "build_report"},
    )

    def _after_validate(state: InvestigationState) -> str:
        if state.get("status") == "failed":
            return "build_report"
        if state.get("validation_errors"):
            return "generate_hypotheses"
        if (
            state.get("needs_more_evidence")
            and state.get("pending_tool_requests")
            and int(state.get("evidence_loop_count", 0)) < MAX_EVIDENCE_LOOPS
            and int(state.get("extra_tool_calls_used", 0)) < MAX_EXTRA_TOOL_CALLS
        ):
            return "collect_evidence"
        return "build_report"

    graph.add_conditional_edges(
        "validate_hypotheses",
        _after_validate,
        {
            "generate_hypotheses": "generate_hypotheses",
            "collect_evidence": "collect_evidence",
            "build_report": "build_report",
        },
    )

    def _after_report(state: InvestigationState) -> str:
        if investigation_only or state.get("status") == "failed":
            return "generate_postmortem"
        return "propose_remediation"

    graph.add_conditional_edges(
        "build_report",
        _after_report,
        {
            "propose_remediation": "propose_remediation",
            "generate_postmortem": "generate_postmortem",
        },
    )

    graph.add_edge("propose_remediation", "policy_check")

    def _after_policy(state: InvestigationState) -> str:
        if state.get("status") == "failed" or state.get("escalated"):
            return "escalate_to_human"
        if state.get("active_proposal"):
            return "approval_gate"
        return "escalate_to_human"

    graph.add_conditional_edges(
        "policy_check",
        _after_policy,
        {"approval_gate": "approval_gate", "escalate_to_human": "escalate_to_human"},
    )

    def _after_approval(state: InvestigationState) -> str:
        decision = state.get("approval_decision")
        if decision == "approved":
            return "execute_action"
        if decision in ("rejected", "expired"):
            return "generate_postmortem"
        return "escalate_to_human"

    graph.add_conditional_edges(
        "approval_gate",
        _after_approval,
        {
            "execute_action": "execute_action",
            "generate_postmortem": "generate_postmortem",
            "escalate_to_human": "escalate_to_human",
        },
    )

    def _after_execute(state: InvestigationState) -> str:
        execution = state.get("execution") or {}
        if execution.get("status") == "succeeded":
            return "verify_recovery"
        return "escalate_to_human"

    graph.add_conditional_edges(
        "execute_action",
        _after_execute,
        {"verify_recovery": "verify_recovery", "escalate_to_human": "escalate_to_human"},
    )

    def _after_verify(state: InvestigationState) -> str:
        ver = state.get("verification") or {}
        if ver.get("recovered"):
            return "generate_postmortem"
        if int(state.get("remediation_retry_count", 0)) < 1:
            return "propose_remediation"
        return "escalate_to_human"

    graph.add_conditional_edges(
        "verify_recovery",
        _after_verify,
        {
            "generate_postmortem": "generate_postmortem",
            "propose_remediation": "propose_remediation",
            "escalate_to_human": "escalate_to_human",
        },
    )

    graph.add_edge("escalate_to_human", "generate_postmortem")
    graph.add_edge("generate_postmortem", END)

    return graph.compile(checkpointer=checkpointer or MemorySaver())


async def run_with_timeout(
    compiled_graph: Any,
    initial_state: InvestigationState,
    *,
    thread_id: str,
    timeout_seconds: float = 120.0,
    callbacks: list[Any] | None = None,
) -> dict[str, Any]:
    config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
    if callbacks:
        config["callbacks"] = callbacks
    try:
        result: dict[str, Any] = await asyncio.wait_for(
            compiled_graph.ainvoke(initial_state, config=config),
            timeout=timeout_seconds,
        )
        return result
    except TimeoutError:
        return {
            **initial_state,
            "status": "failed",
            "error": f"Investigation run exceeded global timeout of {timeout_seconds}s",
        }
    except Exception as exc:
        return {
            **initial_state,
            "status": "failed",
            "error": f"Investigation run failed: {exc}",
        }
