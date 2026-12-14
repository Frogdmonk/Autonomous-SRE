"""Orchestration bridge connecting FastAPI, SQLAlchemy persistence, and LangGraph checkpointer."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from agents.investigator.tools import TelemetryToolRegistry
from agents.remediation.nodes import make_remediation_nodes
from apps.api.audit import write_audit
from apps.api.config import Settings, get_settings
from apps.api.decision_logger import record_decision_log
from apps.api.models import (
    AgentRun,
    AgentStep,
    DecisionLogRow,
    EvidenceItemRow,
    HistoricalIncidentRow,
    HistoricalMatchRow,
    HypothesisEvidenceRow,
    HypothesisRow,
    Incident,
)
from apps.api.postmortem import generate_postmortem_for_incident
from integrations.groq.client import GroqClient
from integrations.loki.client import LokiClient
from integrations.prometheus.client import PrometheusClient
from integrations.sim_controller.client import SimControllerClient
from integrations.tempo.client import TempoClient
from memory.retrieval import PostgresIncidentRetriever
from workflows.investigation_graph import build_investigation_graph
from workflows.state import InvestigationState


def _build_langfuse_callbacks(settings: Settings, run_id: str, incident_id: str) -> list[Any]:
    if not settings.langfuse_enabled:
        return []
    try:
        from langfuse.callback import CallbackHandler

        handler = CallbackHandler(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
            session_id=run_id,
            tags=[f"incident:{incident_id}", "synthetic"],
        )
        return [handler]
    except Exception:
        return []


def persist_investigation_artifacts(
    db: Session,
    *,
    incident_id: uuid.UUID,
    run_id: uuid.UUID,
    state: dict[str, Any],
    settings: Settings | None = None,
) -> None:
    """Persist evidence items, hypotheses, citations, historical matches, and run summary."""
    # 1. Upsert evidence items (idempotent per run_id + evidence_code)
    existing_ev = {
        row.evidence_code: row
        for row in db.execute(
            select(EvidenceItemRow).where(EvidenceItemRow.run_id == run_id)
        ).scalars()
    }
    ev_id_by_code: dict[str, uuid.UUID] = {}
    for code, item in sorted((state.get("evidence") or {}).items()):
        if code in existing_ev:
            ev_id_by_code[code] = existing_ev[code].id
            continue
        row = EvidenceItemRow(
            run_id=run_id,
            evidence_code=code,
            source=str(item.get("source", "metrics")),
            template_id=str(item.get("template_id", "")),
            params=dict(item.get("params", {})),
            time_range=dict(item.get("time_range", {})),
            query=str(item.get("query", "")),
            summary=str(item.get("summary", "")),
            data={
                "sample": item.get("data_sample", []),
                "numeric": item.get("numeric_summary", {}),
            },
        )
        db.add(row)
        db.flush()
        ev_id_by_code[code] = row.id

    # 2. Persist hypotheses + hypothesis_evidence citations (only if not yet persisted for this run)
    existing_hyps = list(
        db.execute(select(HypothesisRow).where(HypothesisRow.run_id == run_id)).scalars()
    )
    first_hyp_id: uuid.UUID | None = existing_hyps[0].id if existing_hyps else None
    if not existing_hyps:
        for rank, hyp in enumerate(state.get("hypotheses") or [], start=1):
            h_row = HypothesisRow(
                run_id=run_id,
                rank=rank,
                category=str(hyp.get("category", "unknown")),
                culprit_service=str(hyp.get("culprit_service", "unknown")),
                statement=str(hyp.get("statement", "")),
                confidence=float(hyp.get("confidence_score", 0.0)),
                confidence_level=str(hyp.get("confidence_level") or "low"),
                supporting_evidence_ids=list(hyp.get("supporting_evidence_ids", [])),
                contradicting_evidence_ids=list(hyp.get("contradicting_evidence_ids", [])),
                historical_support_ids=list(hyp.get("historical_support_ids", [])),
                missing_evidence=list(hyp.get("missing_evidence", [])),
                validated=True,
            )
            db.add(h_row)
            db.flush()
            if first_hyp_id is None:
                first_hyp_id = h_row.id

            for ev_code in hyp.get("supporting_evidence_ids", []):
                ev_uuid = ev_id_by_code.get(ev_code)
                if ev_uuid:
                    db.add(
                        HypothesisEvidenceRow(
                            hypothesis_id=h_row.id, evidence_id=ev_uuid, stance="supporting"
                        )
                    )
            for ev_code in hyp.get("contradicting_evidence_ids", []):
                ev_uuid = ev_id_by_code.get(ev_code)
                if ev_uuid:
                    db.add(
                        HypothesisEvidenceRow(
                            hypothesis_id=h_row.id, evidence_id=ev_uuid, stance="contradicting"
                        )
                    )

    # 3. Persist historical matches if any
    existing_matches = list(
        db.execute(select(HistoricalMatchRow).where(HistoricalMatchRow.run_id == run_id)).scalars()
    )
    if not existing_matches:
        for m in state.get("historical_matches") or []:
            slug = str(m.get("slug") or m.get("historical_incident_id") or "")
            hist_row = db.execute(
                select(HistoricalIncidentRow).where(HistoricalIncidentRow.slug == slug)
            ).scalar_one_or_none()
            if hist_row is not None:
                db.add(
                    HistoricalMatchRow(
                        run_id=run_id,
                        hypothesis_id=first_hyp_id,
                        historical_id=hist_row.id,
                        score=float(m.get("score", 0.0)),
                        mode=str(m.get("mode", "hybrid")),
                        matched_fields=list(m.get("matched_fields", [])),
                    )
                )

    run_row = db.get(AgentRun, run_id)
    if run_row is not None:
        run_row.model = str(state.get("model") or run_row.model)
        if state.get("report"):
            run_row.report = state["report"]
        if state.get("error"):
            run_row.error_message = str(state["error"])

    hyps = list(state.get("hypotheses") or [])
    if hyps:
        existing_dec = db.execute(
            select(DecisionLogRow.id).where(
                DecisionLogRow.run_id == run_id,
                DecisionLogRow.stage == "root_cause_selection",
            )
        ).first()
        if existing_dec is None:
            top = hyps[0]
            trace_id: str | None = None
            for item in (state.get("evidence") or {}).values():
                if item.get("source") == "traces":
                    for row in item.get("data_sample") or []:
                        tid = row.get("traceID") or row.get("trace_id")
                        if tid:
                            trace_id = str(tid)
                            break
                    if trace_id:
                        break
            rejected_hyps = [
                {
                    "option": f"{h.get('category', 'unknown')} on {h.get('culprit_service', 'unknown')}",
                    "reason": f"Lower confidence ({float(h.get('confidence_score', 0.0)):.0%}): {h.get('statement', '')[:120]}",
                    "status": "lower_ranked",
                }
                for h in hyps[1:]
            ]
            record_decision_log(
                db,
                settings or get_settings(),
                incident_id=incident_id,
                run_id=run_id,
                stage="root_cause_selection",
                chosen_action=f"{top.get('category', 'unknown')} on {top.get('culprit_service', 'unknown')}",
                rationale=str(top.get("statement", "")),
                rejected_options=rejected_hyps,
                confidence=float(top.get("confidence_score", 0.0)),
                policy_status="accepted",
                policy_reasons=[],
                grafana_trace_id=trace_id,
                service=str(top.get("culprit_service", "")),
            )

    db.commit()


class WorkflowService:
    """Manages starting and resuming checkpointed LangGraph incident runs."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        llm: GroqClient | None = None,
        prometheus: PrometheusClient | None = None,
        loki: LokiClient | None = None,
        tempo: TempoClient | None = None,
        sim_client: SimControllerClient | None = None,
        history_retriever: Callable[[str, int], Awaitable[list[dict[str, Any]]]] | None = None,
        checkpointer: Any | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self._llm = llm
        self.prometheus = prometheus or PrometheusClient(settings.prometheus_url)
        self.loki = loki or LokiClient(settings.loki_url)
        self.tempo = tempo or TempoClient(settings.tempo_url)
        self.sim_client = sim_client or SimControllerClient(
            settings.sim_controller_url,
            settings.sim_controller_token,
            timeout_seconds=settings.execution_timeout_seconds,
        )
        self._history_retriever = history_retriever
        self.checkpointer = checkpointer or MemorySaver()

    def _get_llm(self) -> GroqClient:
        if self._llm is not None:
            return self._llm
        return GroqClient(
            api_key=self.settings.groq_api_key,
            model=self.settings.groq_model,
            gemini_api_key=self.settings.gemini_api_key,
            gemini_model=self.settings.gemini_model,
            provider=self.settings.llm_provider,
        )

    def _make_history_retriever(
        self,
    ) -> Callable[[str, int], Awaitable[list[dict[str, Any]]]] | None:
        if self._history_retriever is not None:
            return self._history_retriever
        mode = self.settings.retrieval_mode
        if self.settings.database_url.startswith("postgresql"):
            engine = self.session_factory().get_bind()
            retriever = PostgresIncidentRetriever(engine)

            async def _retrieve_pg(query: str, k: int) -> list[dict[str, Any]]:
                items = retriever.retrieve(
                    query, mode=mode, k=k, min_semantic_score=0.69  # type: ignore[arg-type]
                )
                return [item.model_dump(mode="json") for item in items]

            return _retrieve_pg

        # Local SQLite dev fallback using cached fastembed ONNX embeddings
        if ":memory:" in self.settings.database_url:
            return None

        if not hasattr(self, "_local_retriever"):
            from memory.embeddings import get_embedder
            from memory.ingest import load_seed_records
            from memory.retrieval import InMemoryIncidentRetriever

            self._local_retriever = InMemoryIncidentRetriever(
                load_seed_records(),
                embedder=get_embedder(
                    model_name=self.settings.embedding_model,
                    cache_dir=self.settings.embedding_cache_dir,
                ),
            )

        async def _retrieve_local(query: str, k: int) -> list[dict[str, Any]]:
            items = self._local_retriever.retrieve(
                query, mode=mode, k=k, min_semantic_score=0.69  # type: ignore[arg-type]
            )
            return [item.model_dump(mode="json") for item in items]

        return _retrieve_local

    def _build_graph(self, run_id: uuid.UUID, incident_id: uuid.UUID) -> Any:
        def _record_step(step: dict[str, Any]) -> None:
            with self.session_factory() as db:
                db.add(
                    AgentStep(
                        run_id=run_id,
                        node=str(step["node"]),
                        status=str(step["status"]),
                        latency_ms=int(step.get("latency_ms", 0)),
                        output_ref=dict(step.get("output_ref", {})),
                        error=step.get("error"),
                    )
                )
                db.commit()

        tools = TelemetryToolRegistry(self.prometheus, self.loki, self.tempo)
        llm = self._get_llm()
        rem_nodes = make_remediation_nodes(
            llm=llm,
            session_factory=self.session_factory,
            sim_client=self.sim_client,
            prometheus=self.prometheus,
            approval_ttl_minutes=self.settings.approval_ttl_minutes,
            execution_timeout_seconds=self.settings.execution_timeout_seconds,
            verify_settle_seconds=self.settings.verify_settle_seconds,
            verify_poll_seconds=self.settings.verify_poll_seconds,
            verify_timeout_seconds=self.settings.verify_timeout_seconds,
            step_recorder=_record_step,
            settings=self.settings,
        )

        async def _postmortem_node(state: InvestigationState) -> dict[str, Any]:
            t0 = datetime.now(UTC)
            with self.session_factory() as db:
                persist_investigation_artifacts(
                    db, incident_id=incident_id, run_id=run_id, state=dict(state)
                )
                pm = await generate_postmortem_for_incident(
                    db, incident_id=incident_id, run_id=run_id
                )
                markdown = pm.markdown
            elapsed_ms = int((datetime.now(UTC) - t0).total_seconds() * 1000)
            _record_step(
                {
                    "node": "generate_postmortem",
                    "status": "succeeded",
                    "latency_ms": elapsed_ms,
                    "output_ref": {"length": len(markdown)},
                }
            )
            return {"postmortem_markdown": markdown}

        return build_investigation_graph(
            tools=tools,
            llm=llm,
            history_retriever=self._make_history_retriever(),
            step_recorder=_record_step,
            remediation_nodes=rem_nodes,
            postmortem_node=_postmortem_node,
            checkpointer=self.checkpointer,
        )

    async def start_run(self, incident_id: uuid.UUID, run_id: uuid.UUID) -> dict[str, Any]:
        with self.session_factory() as db:
            inc = db.get(Incident, incident_id)
            run_row = db.get(AgentRun, run_id)
            if inc is None or run_row is None:
                raise ValueError("Incident or AgentRun not found")
            inc.status = "investigating"
            run_row.status = "running"
            write_audit(
                db,
                event="run.started",
                actor="workflow-service",
                actor_type="agent",
                incident_id=incident_id,
                run_id=run_id,
                payload={"primary_service": inc.primary_service},
            )
            db.commit()
            inc_dict = {
                "id": str(inc.id),
                "title": inc.title,
                "severity": inc.severity,
                "primary_service": inc.primary_service,
            }

        graph = self._build_graph(run_id, incident_id)
        callbacks = _build_langfuse_callbacks(self.settings, str(run_id), str(incident_id))
        config: dict[str, Any] = {"configurable": {"thread_id": str(run_id)}}
        if callbacks:
            config["callbacks"] = callbacks

        initial_state: InvestigationState = {
            "incident_id": str(incident_id),
            "run_id": str(run_id),
            "incident": inc_dict,
            "evidence": {},
            "evidence_counter": 0,
            "gaps": [],
            "steps": [],
            "status": "running",
        }
        result: dict[str, Any] = await graph.ainvoke(initial_state, config=config)

        with self.session_factory() as db:
            persist_investigation_artifacts(
                db, incident_id=incident_id, run_id=run_id, state=result
            )
            run_row = db.get(AgentRun, run_id)
            if run_row is not None:
                if "__interrupt__" in result:
                    run_row.status = "awaiting_approval"
                else:
                    final_status = str(result.get("status") or "completed")
                    run_row.status = (
                        final_status
                        if final_status in ("completed", "failed", "escalated", "rejected")
                        else "completed"
                    )
                    run_row.finished_at = datetime.now(UTC)
                    write_audit(
                        db,
                        event="run.completed",
                        actor="workflow-service",
                        actor_type="system",
                        incident_id=incident_id,
                        run_id=run_id,
                        payload={"status": run_row.status},
                    )
            db.commit()

        return result

    async def resume_run(
        self,
        *,
        incident_id: uuid.UUID,
        run_id: uuid.UUID,
        proposal_id: uuid.UUID | None = None,
        decision: str,
        operator: str,
        reason: str = "",
    ) -> dict[str, Any]:
        graph = self._build_graph(run_id, incident_id)
        config: dict[str, Any] = {"configurable": {"thread_id": str(run_id)}}

        state_snap = graph.get_state(config)
        has_interrupt = bool(getattr(state_snap, "next", ()))
        if not has_interrupt:
            return await self._resume_without_checkpoint(
                incident_id=incident_id,
                run_id=run_id,
                proposal_id=proposal_id,
                decision=decision,
            )

        result: dict[str, Any] = await graph.ainvoke(
            Command(resume={"decision": decision, "operator": operator, "reason": reason}),
            config=config,
        )

        with self.session_factory() as db:
            persist_investigation_artifacts(
                db, incident_id=incident_id, run_id=run_id, state=result
            )
            run_row = db.get(AgentRun, run_id)
            if run_row is not None:
                if "__interrupt__" in result:
                    run_row.status = "awaiting_approval"
                else:
                    final_status = str(result.get("status") or "completed")
                    run_row.status = (
                        final_status
                        if final_status in ("completed", "failed", "escalated", "rejected")
                        else "completed"
                    )
                    run_row.finished_at = datetime.now(UTC)
                    write_audit(
                        db,
                        event="run.completed",
                        actor="workflow-service",
                        actor_type="system",
                        incident_id=incident_id,
                        run_id=run_id,
                        payload={"status": run_row.status, "decision": decision},
                    )
            db.commit()
        return result

    async def _resume_without_checkpoint(
        self,
        *,
        incident_id: uuid.UUID,
        run_id: uuid.UUID,
        proposal_id: uuid.UUID | None,
        decision: str,
    ) -> dict[str, Any]:
        """Fallback resume path when an in-memory checkpointer was reset across restarts."""
        from agents.remediation.executor import ExecutionRefusedError, execute_approved_proposal
        from agents.remediation.verifier import verify_service_recovery
        from apps.api.models import RemediationProposalRow, VerificationRow

        final_status = "rejected" if decision == "rejected" else "completed"
        if decision == "approved" and proposal_id is not None:
            with self.session_factory() as db:
                prop = db.get(RemediationProposalRow, proposal_id)
                target_service = prop.target_service if prop else "checkout-api"
                try:
                    exec_row = await execute_approved_proposal(
                        db,
                        proposal_id=proposal_id,
                        sim_client=self.sim_client,
                        timeout_seconds=self.settings.execution_timeout_seconds,
                    )
                    exec_ok = exec_row.status == "succeeded"
                    exec_id = exec_row.id
                except ExecutionRefusedError:
                    exec_ok = False
                    exec_id = None

            if exec_ok and exec_id is not None:
                outcome = await verify_service_recovery(
                    self.prometheus,
                    service=target_service,
                    settle_seconds=self.settings.verify_settle_seconds,
                    poll_seconds=self.settings.verify_poll_seconds,
                    timeout_seconds=self.settings.verify_timeout_seconds,
                )
                with self.session_factory() as db:
                    db.add(
                        VerificationRow(
                            execution_id=exec_id,
                            recovered=outcome.recovered,
                            consecutive_healthy=outcome.consecutive_healthy,
                            checks=outcome.checks,
                            summary=outcome.summary,
                        )
                    )
                    write_audit(
                        db,
                        event="verification.passed" if outcome.recovered else "verification.failed",
                        actor="recovery-verifier",
                        actor_type="system",
                        incident_id=incident_id,
                        run_id=run_id,
                        payload={"execution_id": str(exec_id), "recovered": outcome.recovered},
                    )
                    inc = db.get(Incident, incident_id)
                    if inc is not None:
                        inc.status = "resolved" if outcome.recovered else "escalated"
                        if outcome.recovered:
                            inc.resolved_at = datetime.now(UTC)
                    db.commit()
                final_status = "completed" if outcome.recovered else "escalated"
            else:
                final_status = "escalated"

        with self.session_factory() as db:
            t_pm = datetime.now(UTC)
            pm = await generate_postmortem_for_incident(db, incident_id=incident_id, run_id=run_id)
            db.add(
                AgentStep(
                    run_id=run_id,
                    node="generate_postmortem",
                    status="succeeded",
                    latency_ms=int((datetime.now(UTC) - t_pm).total_seconds() * 1000),
                    output_ref={"length": len(pm.markdown)},
                )
            )
            run_row = db.get(AgentRun, run_id)
            if run_row is not None:
                run_row.status = final_status
                run_row.finished_at = datetime.now(UTC)
            write_audit(
                db,
                event="run.completed",
                actor="workflow-service",
                actor_type="system",
                incident_id=incident_id,
                run_id=run_id,
                payload={"status": final_status, "decision": decision, "resumed_fallback": True},
            )
            db.commit()
        return {"status": final_status}
