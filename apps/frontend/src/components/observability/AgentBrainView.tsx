"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import type { LiveObservabilitySnapshot } from "@/lib/types";
import {
  ArrowRight,
  BookOpen,
  Brain,
  CheckCircle2,
  Clock,
  Cpu,
  Database,
  FileSearch,
  Loader2,
  ShieldAlert,
  Sparkles,
  Terminal,
  XCircle,
} from "lucide-react";
import { Button } from "@/components/ui";

const GRAPH_STAGES = [
  { id: "collect_evidence", label: "Collect Telemetry", sub: "Prom · Loki · Tempo" },
  { id: "normalize_evidence", label: "Normalize Evidence", sub: "EV-0001..N index" },
  { id: "retrieve_history", label: "Hybrid RAG Memory", sub: "BGE + BM25 RRF" },
  { id: "generate_hypotheses", label: "LLM Root Cause", sub: "Groq / Gemini" },
  { id: "validate_hypotheses", label: "Validate Citations", sub: "Grounding guard" },
  { id: "build_report", label: "Build Report", sub: "Structured JSON" },
  { id: "propose_remediation", label: "Propose Remedy", sub: "Allowlisted action" },
  { id: "policy_check", label: "Policy Check", sub: "Blast-radius guard" },
  { id: "approval_gate", label: "Human Gate", sub: "Operator sign-off" },
  { id: "execute_action", label: "Execute Action", sub: "Sim Controller" },
  { id: "verify_recovery", label: "Verify Recovery", sub: "Live SLO check" },
  { id: "generate_postmortem", label: "Postmortem", sub: "Markdown + Audit" },
] as const;

const SOURCE_STYLE: Record<string, string> = {
  metrics: "bg-[#FF9F0A]/15 text-[#FFD60A] border-[#FF9F0A]/30",
  logs: "bg-[#BF5AF2]/15 text-[#DA8FFF] border-[#BF5AF2]/30",
  traces: "bg-[#64D2FF]/15 text-[#64D2FF] border-[#64D2FF]/30",
  topology: "bg-[#30D158]/15 text-[#30D158] border-[#30D158]/30",
};

export function AgentBrainView({
  data,
  onApprove,
  onReject,
  isDeciding = false,
}: {
  data: LiveObservabilitySnapshot;
  onApprove?: (proposalId: string) => void;
  onReject?: (proposalId: string) => void;
  isDeciding?: boolean;
}) {
  const { active_run, steps, evidence, hypotheses, historical_matches, llm_telemetry, pending_proposal } =
    data.agent;

  const stepByNode = useMemo(() => {
    const map = new Map<string, (typeof steps)[number]>();
    for (const s of steps) {
      map.set(s.node, s);
    }
    return map;
  }, [steps]);

  const activeStageIndex = useMemo(() => {
    if (!active_run) return -1;
    if (active_run.run_status === "awaiting_approval") {
      return GRAPH_STAGES.findIndex((s) => s.id === "approval_gate");
    }
    if (active_run.run_status === "running") {
      let lastDone = -1;
      GRAPH_STAGES.forEach((st, idx) => {
        if (stepByNode.has(st.id)) lastDone = idx;
      });
      return Math.min(GRAPH_STAGES.length - 1, lastDone + 1);
    }
    return -1;
  }, [active_run, stepByNode]);

  return (
    <div className="space-y-4">
      {/* Header + Live LangGraph Pipeline */}
      <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <Brain className="h-4 w-4 text-[#0A84FF]" />
              <h3 className="text-[14.5px] font-semibold text-white">
                Agentic AI Execution Pipeline (LangGraph)
              </h3>
              {active_run && (
                <span className="rounded-full border border-[#0A84FF]/35 bg-[#0A84FF]/15 px-2.5 py-0.5 font-mono-code text-[10.5px] font-medium text-[#64D2FF]">
                  {active_run.model}
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-zinc-400">
              {active_run ? (
                <>
                  Inspecting incident{" "}
                  <Link
                    href={`/incidents/${active_run.incident_id}`}
                    className="font-medium text-white underline decoration-white/30 underline-offset-2 hover:text-[#64D2FF]"
                  >
                    {active_run.incident_title}
                  </Link>{" "}
                  · Status:{" "}
                  <span className="font-mono-code text-zinc-200">{active_run.run_status}</span>
                </>
              ) : (
                "No agent runs yet. Click 'Inject New Fault & Watch Live' above to see every stage light up."
              )}
            </p>
          </div>
          {active_run && (
            <div className="flex flex-wrap items-center gap-2">
              {llm_telemetry && llm_telemetry.total_tokens > 0 && (
                <div className="inline-flex items-center gap-2 rounded-full border border-white/[0.1] bg-black/35 px-3 py-1.5 font-mono-code text-[11px] text-zinc-300 tabular-nums">
                  <span className="text-[#64D2FF]">
                    {llm_telemetry.total_tokens.toLocaleString()} tok
                  </span>
                  <span className="text-zinc-500">
                    ({llm_telemetry.prompt_tokens.toLocaleString()}p /{" "}
                    {llm_telemetry.completion_tokens.toLocaleString()}c)
                  </span>
                  {llm_telemetry.repaired_calls > 0 && (
                    <span className="rounded bg-[#FF9F0A]/20 px-1.5 py-0.5 text-[10px] text-[#FFD60A]">
                      {llm_telemetry.repaired_calls} JSON repaired
                    </span>
                  )}
                  {llm_telemetry.providers_used.length > 0 && (
                    <span className="text-zinc-400">
                      via {llm_telemetry.providers_used.join("→")}
                    </span>
                  )}
                </div>
              )}
              <Link
                href={`/incidents/${active_run.incident_id}`}
                className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-white/[0.06] px-3 py-1.5 text-xs font-medium text-white transition hover:bg-white/[0.12]"
              >
                Open Full Incident
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          )}
        </div>

        {/* 12-Node Pipeline Grid */}
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {GRAPH_STAGES.map((stage, idx) => {
            const rec = stepByNode.get(stage.id);
            const isWaitingApproval =
              stage.id === "approval_gate" && active_run?.run_status === "awaiting_approval";
            const isCurrent = idx === activeStageIndex && !isWaitingApproval;
            const isDone = Boolean(rec) && !isWaitingApproval;

            return (
              <div
                key={stage.id}
                className={`rounded-xl border p-2.5 transition ${
                  isWaitingApproval
                    ? "border-[#FF9F0A]/60 bg-[#FF9F0A]/[0.12] shadow-[0_0_16px_rgba(255,159,10,0.2)]"
                    : isCurrent
                      ? "border-[#0A84FF]/60 bg-[#0A84FF]/[0.12]"
                      : isDone
                        ? "border-[#30D158]/30 bg-[#30D158]/[0.05]"
                        : "border-white/[0.06] bg-black/25 opacity-60"
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="font-mono-code text-[10px] text-zinc-500">
                    {String(idx + 1).padStart(2, "0")}
                  </span>
                  {isWaitingApproval ? (
                    <ShieldAlert className="h-3.5 w-3.5 animate-pulse text-[#FFD60A]" />
                  ) : isCurrent ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-[#64D2FF]" />
                  ) : isDone ? (
                    <CheckCircle2 className="h-3.5 w-3.5 text-[#30D158]" />
                  ) : (
                    <Clock className="h-3 w-3 text-zinc-600" />
                  )}
                </div>
                <div className="mt-1 text-[11.5px] font-semibold text-white">{stage.label}</div>
                <div className="text-[10px] text-zinc-400">{stage.sub}</div>
                {rec && (
                  <div className="mt-1.5 font-mono-code text-[10px] text-[#30D158] tabular-nums">
                    {rec.latency_ms >= 1000
                      ? `${(rec.latency_ms / 1000).toFixed(2)}s`
                      : `${rec.latency_ms}ms`}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Inline Human Gate Approval Prompt right under 09 Human Gate */}
        {pending_proposal && (
          <div className="mt-4 rounded-[12px] border border-[#FF9F0A]/45 bg-[#FF9F0A]/[0.07] p-4">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="max-w-2xl space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <ShieldAlert className="h-4 w-4 text-[#FF9F0A]" />
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-[#FF9F0A]">
                    Human Gate · Operator Sign-Off Required
                  </span>
                  <span className="rounded bg-white/[0.08] px-1.5 py-0.5 font-mono-code text-[10px] text-zinc-200">
                    risk: {pending_proposal.risk_level}
                  </span>
                </div>
                <div className="text-[14px] font-semibold text-[#F5F5F7]">
                  <span className="font-mono-code text-[#FFB340]">
                    {pending_proposal.action_type}
                  </span>{" "}
                  on <span className="font-mono-code">{pending_proposal.target_service}</span>
                </div>
                <p className="text-xs leading-relaxed text-[#D1D1D6]">
                  {pending_proposal.rationale}
                </p>
                {pending_proposal.rollback_plan && (
                  <p className="text-[11.5px] text-[#98989F]">
                    <span className="font-semibold text-[#D1D1D6]">Rollback plan:</span>{" "}
                    {pending_proposal.rollback_plan}
                  </p>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {onReject && (
                  <Button
                    variant="danger"
                    size="sm"
                    disabled={isDeciding}
                    onClick={() => onReject(pending_proposal.id)}
                  >
                    <XCircle className="h-3.5 w-3.5" />
                    Reject
                  </Button>
                )}
                {onApprove && (
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={isDeciding}
                    onClick={() => onApprove(pending_proposal.id)}
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {isDeciding ? "Executing…" : "Approve & Execute"}
                  </Button>
                )}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* 3-Column Glass Box: Tool Calls | RAG Memory | LLM Reasoning */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* Column 1: Exact Queries the Agent Executed */}
        <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <FileSearch className="h-4 w-4 text-[#FF9F0A]" />
              <h4 className="text-[13px] font-semibold text-white">
                1 · What the Agent Queried
              </h4>
            </div>
            <span className="font-mono-code text-[11px] text-zinc-500">
              {evidence.length} calls
            </span>
          </div>
          <p className="mt-1 text-[11px] text-zinc-400">
            Exact read-only queries run against Prometheus, Loki, Tempo &amp; Topology.
          </p>
          <div className="mt-3 max-h-[340px] space-y-2 overflow-y-auto pr-1">
            {evidence.length === 0 ? (
              <div className="rounded-xl border border-dashed border-white/[0.08] p-6 text-center text-xs text-zinc-500">
                Tool queries appear here as soon as the agent collects telemetry.
              </div>
            ) : (
              evidence.map((ev) => (
                <div
                  key={ev.code}
                  className="rounded-xl border border-white/[0.06] bg-black/30 p-2.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono-code text-[11px] font-bold text-white">
                      {ev.code}
                    </span>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${
                        SOURCE_STYLE[ev.source] ?? "border-white/10 bg-white/5 text-zinc-300"
                      }`}
                    >
                      {ev.source}
                    </span>
                  </div>
                  {ev.query && (
                    <div className="mt-1.5 overflow-x-auto rounded-lg bg-black/50 px-2 py-1 font-mono-code text-[10px] text-[#64D2FF]">
                      {ev.query}
                    </div>
                  )}
                  <p className="mt-1.5 text-[11.5px] leading-snug text-zinc-300">{ev.summary}</p>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Column 2: Hybrid RAG Historical Records */}
        <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <BookOpen className="h-4 w-4 text-[#BF5AF2]" />
              <h4 className="text-[13px] font-semibold text-white">
                2 · Past Records Found (RAG)
              </h4>
            </div>
            <span className="font-mono-code text-[11px] text-zinc-500">
              {historical_matches.length} matched
            </span>
          </div>
          <p className="mt-1 text-[11px] text-zinc-400">
            Similar incidents retrieved via {data.stack.rag_memory.mode} search ({data.stack.rag_memory.indexed_incidents} indexed).
          </p>
          <div className="mt-3 max-h-[340px] space-y-2 overflow-y-auto pr-1">
            {historical_matches.length === 0 ? (
              <div className="rounded-xl border border-dashed border-white/[0.08] p-6 text-center text-xs text-zinc-500">
                Historical matches appear here after the RAG node runs.
              </div>
            ) : (
              historical_matches.map((m) => (
                <div
                  key={m.slug}
                  className="rounded-xl border border-[#BF5AF2]/20 bg-[#BF5AF2]/[0.05] p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono-code text-[11px] font-semibold text-[#DA8FFF]">
                      {m.slug}
                    </span>
                    <span className="rounded-full bg-white/[0.08] px-2 py-0.5 font-mono-code text-[10px] text-zinc-200 tabular-nums">
                      score {m.score.toFixed(3)}
                    </span>
                  </div>
                  <div className="mt-1 text-[12px] font-semibold text-white">{m.title}</div>
                  <div className="mt-1 text-[10.5px] text-zinc-400">
                    {m.root_cause_category} · {m.culprit_service}
                  </div>
                  <p className="mt-1.5 rounded-lg bg-black/35 p-2 text-[11px] leading-snug text-zinc-300">
                    <span className="font-semibold text-[#30D158]">Past fix: </span>
                    {m.resolution}
                  </p>
                </div>
              ))
            )}
          </div>
        </div>

        {/* Column 3: LLM Root-Cause Hypotheses */}
        <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-[#0A84FF]" />
              <h4 className="text-[13px] font-semibold text-white">
                3 · LLM Root-Cause Reasoning
              </h4>
            </div>
            <span className="font-mono-code text-[11px] text-zinc-500">
              {hypotheses.length} ranked
            </span>
          </div>
          <p className="mt-1 text-[11px] text-zinc-400">
            Grounded diagnoses validated against cited evidence IDs before remediation.
          </p>
          <div className="mt-3 max-h-[340px] space-y-2.5 overflow-y-auto pr-1">
            {hypotheses.length === 0 ? (
              <div className="rounded-xl border border-dashed border-white/[0.08] p-6 text-center text-xs text-zinc-500">
                Hypotheses appear here once the LLM finishes analyzing telemetry.
              </div>
            ) : (
              hypotheses.map((h) => {
                const pct = Math.round(h.confidence * 100);
                return (
                  <div
                    key={h.rank}
                    className={`rounded-xl border p-3 ${
                      h.rank === 1
                        ? "border-[#0A84FF]/40 bg-[#0A84FF]/[0.08]"
                        : "border-white/[0.06] bg-black/30"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono-code text-[11px] font-semibold text-[#64D2FF]">
                        #{h.rank} · {h.category}
                      </span>
                      <span className="font-mono-code text-[11px] font-bold text-white tabular-nums">
                        {pct}%
                      </span>
                    </div>
                    <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-[#0A84FF] to-[#30D158]"
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                    <p className="mt-2 text-[11.5px] leading-relaxed text-zinc-200">
                      {h.statement}
                    </p>
                    <div className="mt-2 flex flex-wrap items-center gap-1 text-[10px]">
                      <span className="rounded bg-white/[0.08] px-1.5 py-0.5 font-mono-code text-zinc-300">
                        {h.culprit_service}
                      </span>
                      {h.supporting_evidence_ids.slice(0, 5).map((id) => (
                        <span
                          key={id}
                          className="rounded bg-[#30D158]/15 px-1.5 py-0.5 font-mono-code text-[#30D158]"
                        >
                          {id}
                        </span>
                      ))}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export function LiveLogsAndEventsView({
  data,
  selectedService,
}: {
  data: LiveObservabilitySnapshot;
  selectedService: string | null;
}) {
  const [levelFilter, setLevelFilter] = useState<"ALL" | "ERROR" | "INFO">("ALL");

  const filteredLogs = useMemo(() => {
    let list = data.telemetry.logs ?? [];
    if (selectedService && selectedService !== "sim-db") {
      list = list.filter((l) => l.service === selectedService);
    }
    if (levelFilter === "ERROR") {
      list = list.filter((l) => l.level === "ERROR" || l.level === "WARNING" || l.level === "CRITICAL");
    } else if (levelFilter === "INFO") {
      list = list.filter((l) => l.level === "INFO");
    }
    return list;
  }, [data.telemetry.logs, selectedService, levelFilter]);

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.35fr_1fr]">
      {/* Loki Structured Logs */}
      <div className="rounded-2xl border border-white/[0.08] bg-[#0e121a]/80 p-4 backdrop-blur-xl">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Terminal className="h-4 w-4 text-[#BF5AF2]" />
            <h3 className="text-[13.5px] font-semibold text-white">Loki Live Structured Logs</h3>
          </div>
          <div className="flex gap-1 rounded-lg bg-black/35 p-0.5 text-[11px]">
            {(["ALL", "ERROR", "INFO"] as const).map((lv) => (
              <button
                key={lv}
                type="button"
                onClick={() => setLevelFilter(lv)}
                className={`rounded-md px-2 py-0.5 font-medium transition ${
                  levelFilter === lv
                    ? "bg-white/[0.14] text-white"
                    : "text-zinc-400 hover:text-zinc-200"
                }`}
              >
                {lv}
              </button>
            ))}
          </div>
        </div>

        <div className="mt-3 max-h-[380px] space-y-1 overflow-y-auto rounded-xl bg-black/45 p-3 font-mono-code text-[11px]">
          {filteredLogs.length === 0 ? (
            <div className="py-8 text-center text-zinc-500">No logs matching filter.</div>
          ) : (
            filteredLogs.map((lg, i) => (
              <div
                key={`${lg.ts_ms}-${i}`}
                className="flex items-start gap-2 border-b border-white/[0.03] pb-1 last:border-0"
              >
                <span className="shrink-0 text-zinc-600 tabular-nums">
                  {lg.ts ? lg.ts.slice(11, 19) : ""}
                </span>
                <span
                  className={`shrink-0 rounded px-1 text-[9.5px] font-bold ${
                    lg.level === "ERROR" || lg.level === "CRITICAL"
                      ? "bg-[#FF453A]/20 text-[#FF6961]"
                      : lg.level === "WARNING"
                        ? "bg-[#FF9F0A]/20 text-[#FFD60A]"
                        : "bg-white/[0.06] text-zinc-400"
                  }`}
                >
                  {lg.level}
                </span>
                <span className="shrink-0 text-[#64D2FF]">{lg.service}</span>
                <span className="min-w-0 flex-1 break-words text-zinc-200">{lg.msg}</span>
                {lg.duration_ms !== null && (
                  <span className="shrink-0 text-zinc-500 tabular-nums">
                    {lg.duration_ms.toFixed(1)}ms
                  </span>
                )}
              </div>
            ))
          )}
        </div>
      </div>

      {/* Platform Audit & Agent Event Stream */}
      <div className="rounded-2xl border border-white/[0.08] bg-[#0e121a]/80 p-4 backdrop-blur-xl">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Cpu className="h-4 w-4 text-[#30D158]" />
            <h3 className="text-[13.5px] font-semibold text-white">
              Autonomous SRE Audit Timeline
            </h3>
          </div>
          <span className="inline-flex items-center gap-1 font-mono-code text-[10.5px] text-zinc-500">
            <Database className="h-3 w-3" /> append-only
          </span>
        </div>

        <div className="mt-3 max-h-[380px] space-y-2 overflow-y-auto pr-1">
          {data.events.length === 0 ? (
            <div className="rounded-xl border border-dashed border-white/[0.08] p-6 text-center text-xs text-zinc-500">
              Audit events appear here as incidents, approvals, and remediations occur.
            </div>
          ) : (
            data.events.map((ev) => (
              <div
                key={ev.id}
                className="rounded-xl border border-white/[0.06] bg-black/30 px-3 py-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono-code text-[11.5px] font-semibold text-white">
                    {ev.event}
                  </span>
                  <span className="font-mono-code text-[10px] text-zinc-500 tabular-nums">
                    {ev.ts ? ev.ts.slice(11, 19) : ""}
                  </span>
                </div>
                <div className="mt-0.5 flex items-center justify-between text-[10.5px] text-zinc-400">
                  <span>
                    {ev.actor} <span className="text-zinc-600">({ev.actor_type})</span>
                  </span>
                  {ev.incident_id && (
                    <Link
                      href={`/incidents/${ev.incident_id}`}
                      className="font-mono-code text-[#0A84FF] hover:underline"
                    >
                      {ev.incident_id.slice(0, 8)}
                    </Link>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
