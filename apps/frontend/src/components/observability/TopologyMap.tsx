"use client";

import type { LiveObservabilitySnapshot } from "@/lib/types";
import {
  Activity,
  Brain,
  Database,
  Flame,
  GitBranch,
  Layers,
  Radio,
  Server,
  ShieldAlert,
  Sparkles,
  UserCheck,
  Zap,
} from "lucide-react";

interface TopologyMapProps {
  data: LiveObservabilitySnapshot;
  selectedService: string | null;
  onSelectService: (svc: string | null) => void;
  onFocusTab?: (tab: "metrics" | "tempo" | "agent" | "logs") => void;
}

function getServiceHealth(
  svc: string,
  data: LiveObservabilitySnapshot,
): {
  status: "healthy" | "degraded" | "critical";
  faultNames: string[];
  rps: number;
  p95: number;
  errPct: number;
  cpuPct: number;
  version: string;
  replicas: number;
} {
  const sim = data.sim_state[svc];
  const tel = data.telemetry.services[svc];
  const faultNames = sim ? Object.keys(sim.active_faults || {}) : [];
  const rps = tel?.rps ?? 0;
  const p95 = tel?.p95_ms ?? 0;
  const errPct = tel?.error_rate_pct ?? 0;
  const cpuPct = tel?.cpu_pct ?? 0;
  const version = sim?.version ?? tel?.version ?? "—";
  const replicas = sim?.replicas ?? 1;

  let status: "healthy" | "degraded" | "critical" = "healthy";
  if (faultNames.length > 0 || errPct >= 5) {
    status = "critical";
  } else if (p95 >= 500 || cpuPct >= 70) {
    status = "degraded";
  }

  return { status, faultNames, rps, p95, errPct, cpuPct, version, replicas };
}

const RING_STYLE = {
  healthy: "border-[#30D158]/30 bg-[#30D158]/[0.05] hover:border-[#30D158]/50",
  degraded: "border-[#FF9F0A]/40 bg-[#FF9F0A]/[0.08] hover:border-[#FF9F0A]/60",
  critical:
    "border-[#FF453A]/60 bg-[#FF453A]/[0.1] shadow-[0_0_24px_rgba(255,69,58,0.22)] hover:border-[#FF453A]",
};

const DOT_STYLE = {
  healthy: "bg-[#30D158]",
  degraded: "bg-[#FF9F0A]",
  critical: "bg-[#FF453A]",
};

export function TopologyMap({
  data,
  selectedService,
  onSelectService,
  onFocusTab,
}: TopologyMapProps) {
  const checkout = getServiceHealth("checkout-api", data);
  const payments = getServiceHealth("payments-service", data);
  const inventory = getServiceHealth("inventory-service", data);
  const db = getServiceHealth("sim-db", data);

  const edgeByPair = new Map(
    data.telemetry.topology_edges.map((e) => [`${e.from}->${e.to}`, e]),
  );

  const edgeStroke = (from: string, to: string) => {
    const e = edgeByPair.get(`${from}->${to}`);
    if (!e) return "#30D158";
    if (e.error_rate_pct >= 5 || e.timeout_rate > 0.2) return "#FF453A";
    if (e.p95_ms >= 500) return "#FF9F0A";
    return "#30D158";
  };

  const renderServiceCard = (
    id: string,
    label: string,
    subtitle: string,
    h: ReturnType<typeof getServiceHealth>,
    isDb = false,
  ) => {
    const selected = selectedService === id;
    return (
      <button
        type="button"
        onClick={() => onSelectService(selected ? null : id)}
        className={`group relative w-full rounded-2xl border p-3.5 text-left transition ${RING_STYLE[h.status]} ${
          selected ? "ring-2 ring-[#0A84FF] ring-offset-2 ring-offset-[#0b0e14]" : ""
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <span className="relative flex h-2.5 w-2.5 shrink-0">
              {h.status === "critical" && (
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#FF453A] opacity-75" />
              )}
              <span className={`relative inline-flex h-2.5 w-2.5 rounded-full ${DOT_STYLE[h.status]}`} />
            </span>
            <span className="truncate font-mono-code text-[12.5px] font-semibold text-white">
              {label}
            </span>
          </div>
          <span className="rounded-md bg-white/[0.08] px-1.5 py-0.5 font-mono-code text-[10px] text-zinc-300">
            {h.version}
          </span>
        </div>

        <p className="mt-1 text-[11px] text-zinc-400">{subtitle}</p>

        {!isDb ? (
          <div className="mt-2.5 grid grid-cols-3 gap-1.5 rounded-xl bg-black/30 px-2.5 py-1.5 font-mono-code text-[10.5px] tabular-nums">
            <div>
              <div className="text-[9px] uppercase text-zinc-500">RPS</div>
              <div className="font-semibold text-zinc-200">{h.rps.toFixed(1)}</div>
            </div>
            <div>
              <div className="text-[9px] uppercase text-zinc-500">P95</div>
              <div
                className={`font-semibold ${
                  h.p95 >= 1000
                    ? "text-[#FF453A]"
                    : h.p95 >= 400
                      ? "text-[#FF9F0A]"
                      : "text-[#30D158]"
                }`}
              >
                {Math.round(h.p95)}ms
              </div>
            </div>
            <div>
              <div className="text-[9px] uppercase text-zinc-500">5xx</div>
              <div
                className={`font-semibold ${
                  h.errPct >= 5 ? "text-[#FF453A]" : "text-zinc-200"
                }`}
              >
                {h.errPct.toFixed(1)}%
              </div>
            </div>
          </div>
        ) : (
          <div className="mt-2.5 flex items-center justify-between rounded-xl bg-black/30 px-2.5 py-1.5 font-mono-code text-[10.5px] tabular-nums">
            <span className="text-zinc-400">PostgreSQL Sim</span>
            <span className="text-zinc-200">{h.replicas} primary</span>
          </div>
        )}

        {h.faultNames.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1">
            {h.faultNames.map((f) => (
              <span
                key={f}
                className="inline-flex items-center gap-1 rounded-full bg-[#FF453A]/20 px-2 py-0.5 text-[10px] font-semibold text-[#FF6961]"
              >
                <Flame className="h-2.5 w-2.5" />
                {f}
              </span>
            ))}
          </div>
        )}
      </button>
    );
  };

  const agentStatus = data.stack.agent_ai.status;
  const agentActive = agentStatus === "running" || agentStatus === "awaiting_approval";
  const lastStep = data.agent.steps[data.agent.steps.length - 1];

  return (
    <div className="overflow-hidden rounded-3xl border border-white/[0.09] bg-[#0e121a]/85 p-5 shadow-[0_12px_40px_rgba(0,0,0,0.45)] backdrop-blur-xl">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <span className="inline-flex h-2 w-2 animate-pulse rounded-full bg-[#30D158]" />
            <h2 className="text-[15px] font-semibold tracking-tight text-white">
              Live System Architecture &amp; Control Loop
            </h2>
          </div>
          <p className="mt-0.5 text-xs text-zinc-400">
            Real-time traffic flowing through microservices → scraped by Prometheus/Tempo/Loki → analyzed by Agentic AI → safely remediated after Human Gate.
          </p>
        </div>
        <div className="flex items-center gap-3 text-[11px] text-zinc-400">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-[#30D158]" /> Healthy
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-[#FF9F0A]" /> Degraded
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-[#FF453A]" /> Fault Active
          </span>
        </div>
      </div>

      {/* LAYER 1: Live Microservices Traffic Flow */}
      <div className="mt-5 rounded-2xl border border-white/[0.06] bg-black/25 p-4">
        <div className="mb-3 flex items-center justify-between">
          <span className="text-[10px] font-semibold uppercase tracking-[0.14em] text-zinc-500">
            1 · Live Microservice Mesh (click a service to filter charts &amp; logs)
          </span>
          {selectedService && (
            <button
              type="button"
              onClick={() => onSelectService(null)}
              className="text-[11px] font-medium text-[#0A84FF] hover:underline"
            >
              Clear filter ({selectedService})
            </button>
          )}
        </div>

        <div className="grid grid-cols-1 items-center gap-3 lg:grid-cols-[150px_32px_1fr_32px_1.15fr_32px_185px]">
          {/* Loadgen */}
          <div className="rounded-2xl border border-[#0A84FF]/30 bg-[#0A84FF]/[0.07] p-3.5">
            <div className="flex items-center gap-2 text-[#64D2FF]">
              <Radio className="h-4 w-4 animate-pulse" />
              <span className="font-mono-code text-xs font-semibold text-white">loadgen</span>
            </div>
            <p className="mt-1 text-[11px] text-zinc-400">Synthetic traffic</p>
            <div className="mt-2 rounded-lg bg-black/30 px-2 py-1 font-mono-code text-[11px] text-[#64D2FF] tabular-nums">
              {checkout.rps.toFixed(1)} req/s
            </div>
          </div>

          {/* Arrow 1 */}
          <div className="hidden items-center justify-center lg:flex">
            <svg width="32" height="24" viewBox="0 0 32 24" className="overflow-visible">
              <line
                x1="0"
                y1="12"
                x2="26"
                y2="12"
                stroke={edgeStroke("loadgen", "checkout-api")}
                strokeWidth="2"
                strokeDasharray="4 4"
              >
                <animate
                  attributeName="stroke-dashoffset"
                  from="16"
                  to="0"
                  dur="1s"
                  repeatCount="indefinite"
                />
              </line>
              <polygon
                points="24,7 32,12 24,17"
                fill={edgeStroke("loadgen", "checkout-api")}
              />
            </svg>
          </div>

          {/* checkout-api */}
          {renderServiceCard("checkout-api", "checkout-api", "Edge API · POST /checkout", checkout)}

          {/* Arrow 2 (fork) */}
          <div className="hidden items-center justify-center lg:flex">
            <svg width="32" height="120" viewBox="0 0 32 120" className="overflow-visible">
              <path
                d="M 0 60 C 16 60, 14 25, 28 25"
                fill="none"
                stroke={edgeStroke("checkout-api", "payments-service")}
                strokeWidth="2"
                strokeDasharray="4 4"
              >
                <animate
                  attributeName="stroke-dashoffset"
                  from="16"
                  to="0"
                  dur="0.9s"
                  repeatCount="indefinite"
                />
              </path>
              <polygon
                points="24,20 32,25 24,30"
                fill={edgeStroke("checkout-api", "payments-service")}
              />
              <path
                d="M 0 60 C 16 60, 14 95, 28 95"
                fill="none"
                stroke={edgeStroke("checkout-api", "inventory-service")}
                strokeWidth="2"
                strokeDasharray="4 4"
              >
                <animate
                  attributeName="stroke-dashoffset"
                  from="16"
                  to="0"
                  dur="0.9s"
                  repeatCount="indefinite"
                />
              </path>
              <polygon
                points="24,90 32,95 24,100"
                fill={edgeStroke("checkout-api", "inventory-service")}
              />
            </svg>
          </div>

          {/* payments + inventory */}
          <div className="space-y-3">
            {renderServiceCard(
              "payments-service",
              "payments-service",
              "Billing · POST /charge",
              payments,
            )}
            {renderServiceCard(
              "inventory-service",
              "inventory-service",
              "Stock · POST /reserve",
              inventory,
            )}
          </div>

          {/* Arrow 3 (merge to DB) */}
          <div className="hidden items-center justify-center lg:flex">
            <svg width="32" height="120" viewBox="0 0 32 120" className="overflow-visible">
              <path
                d="M 0 25 C 16 25, 14 60, 28 60"
                fill="none"
                stroke={edgeStroke("payments-service", "sim-db")}
                strokeWidth="2"
                strokeDasharray="4 4"
              >
                <animate
                  attributeName="stroke-dashoffset"
                  from="16"
                  to="0"
                  dur="1.1s"
                  repeatCount="indefinite"
                />
              </path>
              <path
                d="M 0 95 C 16 95, 14 60, 28 60"
                fill="none"
                stroke={edgeStroke("inventory-service", "sim-db")}
                strokeWidth="2"
                strokeDasharray="4 4"
              >
                <animate
                  attributeName="stroke-dashoffset"
                  from="16"
                  to="0"
                  dur="1.1s"
                  repeatCount="indefinite"
                />
              </path>
              <polygon
                points="24,55 32,60 24,65"
                fill={
                  db.status === "critical"
                    ? "#FF453A"
                    : edgeStroke("payments-service", "sim-db")
                }
              />
            </svg>
          </div>

          {/* sim-db */}
          {renderServiceCard("sim-db", "sim-db", "State store", db, true)}
        </div>
      </div>

      {/* Connector Strip */}
      <div className="my-2.5 flex items-center justify-center gap-6 text-[10.5px] font-medium text-zinc-500">
        <span className="inline-flex items-center gap-1.5">
          <Activity className="h-3 w-3 text-[#FF9F0A]" /> /metrics every 2s
        </span>
        <span className="inline-flex items-center gap-1.5">
          <GitBranch className="h-3 w-3 text-[#64D2FF]" /> OTel spans (trace_id)
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Layers className="h-3 w-3 text-[#BF5AF2]" /> JSON structured logs
        </span>
      </div>

      {/* LAYER 2: Observability -> Agentic AI -> Human Gate -> Remediation */}
      <div className="rounded-2xl border border-white/[0.06] bg-black/25 p-4">
        <div className="mb-3 text-[10px] font-semibold uppercase tracking-[0.14em] text-zinc-500">
          2 · Observability Stack &amp; Autonomous AI Loop (click any pillar to inspect)
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-5">
          {/* Prometheus / Grafana */}
          <button
            type="button"
            onClick={() => onFocusTab?.("metrics")}
            className={`rounded-2xl border p-3.5 text-left transition ${
              data.stack.prometheus_grafana.firing_alerts > 0
                ? "border-[#FF9F0A]/50 bg-[#FF9F0A]/[0.08]"
                : "border-white/[0.08] bg-white/[0.025] hover:border-white/[0.18]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-white">
                <Activity className="h-3.5 w-3.5 text-[#FF9F0A]" />
                Grafana / Prom
              </span>
              <span className="h-2 w-2 rounded-full bg-[#30D158]" />
            </div>
            <p className="mt-1 text-[11px] text-zinc-400">
              {data.stack.prometheus_grafana.scraped_services}/3 services scraped
            </p>
            <div className="mt-2 font-mono-code text-[11px] tabular-nums">
              {data.stack.prometheus_grafana.firing_alerts > 0 ? (
                <span className="font-semibold text-[#FF9F0A]">
                  {data.stack.prometheus_grafana.firing_alerts} alert(s) firing
                </span>
              ) : (
                <span className="text-[#30D158]">0 alerts firing</span>
              )}
            </div>
          </button>

          {/* Tempo */}
          <button
            type="button"
            onClick={() => onFocusTab?.("tempo")}
            className={`rounded-2xl border p-3.5 text-left transition ${
              data.stack.tempo.error_traces > 0
                ? "border-[#64D2FF]/45 bg-[#64D2FF]/[0.07]"
                : "border-white/[0.08] bg-white/[0.025] hover:border-white/[0.18]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-white">
                <GitBranch className="h-3.5 w-3.5 text-[#64D2FF]" />
                Tempo Traces
              </span>
              <span className="h-2 w-2 rounded-full bg-[#30D158]" />
            </div>
            <p className="mt-1 text-[11px] text-zinc-400">
              {data.stack.tempo.traces_buffered} live waterfalls
            </p>
            <div className="mt-2 font-mono-code text-[11px] tabular-nums">
              {data.stack.tempo.error_traces > 0 ? (
                <span className="font-semibold text-[#FF6961]">
                  {data.stack.tempo.error_traces} with 5xx/errors
                </span>
              ) : (
                <span className="text-[#30D158]">All traces 200 OK</span>
              )}
            </div>
          </button>

          {/* Loki */}
          <button
            type="button"
            onClick={() => onFocusTab?.("logs")}
            className="rounded-2xl border border-white/[0.08] bg-white/[0.025] p-3.5 text-left transition hover:border-white/[0.18]"
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-white">
                <Server className="h-3.5 w-3.5 text-[#BF5AF2]" />
                Loki Logs
              </span>
              <span className="h-2 w-2 rounded-full bg-[#30D158]" />
            </div>
            <p className="mt-1 text-[11px] text-zinc-400">
              {data.stack.loki.logs_buffered} recent lines
            </p>
            <div className="mt-2 font-mono-code text-[11px] tabular-nums">
              {data.stack.loki.error_logs > 0 ? (
                <span className="font-semibold text-[#FF6961]">
                  {data.stack.loki.error_logs} ERROR entries
                </span>
              ) : (
                <span className="text-zinc-300">0 ERROR entries</span>
              )}
            </div>
          </button>

          {/* Agentic AI + RAG */}
          <button
            type="button"
            onClick={() => onFocusTab?.("agent")}
            className={`rounded-2xl border p-3.5 text-left transition ${
              agentActive
                ? "border-[#0A84FF]/60 bg-[#0A84FF]/[0.1] shadow-[0_0_20px_rgba(10,132,255,0.2)]"
                : "border-white/[0.08] bg-white/[0.025] hover:border-white/[0.18]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-white">
                <Brain className="h-3.5 w-3.5 text-[#0A84FF]" />
                Agentic AI + RAG
              </span>
              <span
                className={`h-2 w-2 rounded-full ${
                  agentActive ? "animate-ping bg-[#0A84FF]" : "bg-[#30D158]"
                }`}
              />
            </div>
            <p className="mt-1 truncate font-mono-code text-[10.5px] text-zinc-400">
              {data.stack.agent_ai.active_model}
            </p>
            <div className="mt-2 flex items-center gap-1.5 text-[11px]">
              <Sparkles className="h-3 w-3 text-[#64D2FF]" />
              <span className="truncate font-medium text-zinc-200">
                {lastStep ? lastStep.node.replaceAll("_", " ") : "Standing by"}
              </span>
            </div>
          </button>

          {/* Human Gate & Sim Controller */}
          <button
            type="button"
            onClick={() => onFocusTab?.("agent")}
            className={`rounded-2xl border p-3.5 text-left transition ${
              data.agent.pending_proposal
                ? "border-[#FF9F0A]/60 bg-[#FF9F0A]/[0.1] shadow-[0_0_20px_rgba(255,159,10,0.2)]"
                : "border-white/[0.08] bg-white/[0.025] hover:border-white/[0.18]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-white">
                {data.agent.pending_proposal ? (
                  <ShieldAlert className="h-3.5 w-3.5 text-[#FF9F0A]" />
                ) : (
                  <UserCheck className="h-3.5 w-3.5 text-[#30D158]" />
                )}
                Human Gate
              </span>
              <Zap className="h-3 w-3 text-zinc-500" />
            </div>
            <p className="mt-1 text-[11px] text-zinc-400">
              {data.stack.rag_memory.indexed_incidents} RAG records · Allowlist
            </p>
            <div className="mt-2 text-[11px] font-medium">
              {data.agent.pending_proposal ? (
                <span className="text-[#FFD60A]">Approval needed now</span>
              ) : (
                <span className="text-[#30D158]">Protected &amp; ready</span>
              )}
            </div>
          </button>
        </div>
      </div>

      {/* Subtle DB / RAG footer */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 px-1 text-[11px] text-zinc-500">
        <span className="inline-flex items-center gap-1.5">
          <Database className="h-3 w-3" />
          Hybrid RAG ({data.stack.rag_memory.mode} · {data.stack.rag_memory.embedding_model})
        </span>
        <span>
          LLM Failover: <span className="font-mono-code text-zinc-300">{data.stack.agent_ai.primary_model}</span> →{" "}
          <span className="font-mono-code text-zinc-300">{data.stack.agent_ai.fallback_model}</span>
        </span>
      </div>
    </div>
  );
}
