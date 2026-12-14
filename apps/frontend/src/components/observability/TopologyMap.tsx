"use client";

import type { LiveObservabilitySnapshot } from "@/lib/types";
import {
  Activity,
  ArrowRight,
  Brain,
  Database,
  Flame,
  GitBranch,
  Layers,
  PhoneCall,
  Radio,
  Server,
  ShieldAlert,
  Sparkles,
  UserCheck,
  X,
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
  healthy: "border-white/[0.08] bg-[#111114] hover:border-white/[0.16]",
  degraded: "border-[#FF9F0A]/45 bg-[#111114] bg-gradient-to-b from-[#FF9F0A]/[0.06] to-transparent",
  critical:
    "border-[#FF453A]/55 bg-[#111114] bg-gradient-to-b from-[#FF453A]/[0.09] to-transparent",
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
  const searchSvc = getServiceHealth("catalog-search-service", data);
  const cartSvc = getServiceHealth("cart-service", data);
  const inventory = getServiceHealth("inventory-service", data);
  const payments = getServiceHealth("payments-service", data);
  const shipping = getServiceHealth("shipping-service", data);
  const notifications = getServiceHealth("notifications-service", data);
  const db = getServiceHealth("sim-db", data);

  const downstreamCards = [
    {
      id: "catalog-search-service",
      label: "catalog-search-service",
      subtitle: "Search & Recs · GET /search",
      health: searchSvc,
    },
    {
      id: "cart-service",
      label: "cart-service",
      subtitle: "Carts & Promos · POST /carts/price",
      health: cartSvc,
    },
    {
      id: "inventory-service",
      label: "inventory-service",
      subtitle: "4 Warehouses · POST /reserve",
      health: inventory,
    },
    {
      id: "payments-service",
      label: "payments-service",
      subtitle: "Billing & Fraud · POST /charge",
      health: payments,
    },
    {
      id: "shipping-service",
      label: "shipping-service",
      subtitle: "Carriers & Track · POST /shipments",
      health: shipping,
    },
    {
      id: "notifications-service",
      label: "notifications-service",
      subtitle: "Email & SMS · POST /send",
      health: notifications,
    },
  ];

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
        key={id}
        type="button"
        onClick={() => onSelectService(selected ? null : id)}
        className={`group relative flex w-full flex-col justify-between rounded-[12px] border p-3.5 text-left transition-all duration-150 ${RING_STYLE[h.status]} ${
          selected ? "ring-1 ring-[#F5F5F7] ring-offset-2 ring-offset-[#0A0A0C]" : ""
        }`}
      >
        <div>
          <div className="flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2">
              <span className="relative flex h-2.5 w-2.5 shrink-0">
                {h.status === "critical" && (
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#FF453A] opacity-75" />
                )}
                <span className={`relative inline-flex h-2.5 w-2.5 rounded-full ${DOT_STYLE[h.status]}`} />
              </span>
              <span className="truncate font-mono-code text-[13px] font-semibold text-[#F5F5F7]">
                {label}
              </span>
            </div>
            <span className="shrink-0 rounded-[6px] border border-white/[0.06] bg-white/[0.05] px-1.5 py-0.5 font-mono-code text-[10.5px] text-[#98989F]">
              {h.version}
            </span>
          </div>

          <p className="mt-1 text-[12px] text-[#8E8E93]">{subtitle}</p>
        </div>

        <div className="mt-3">
          {!isDb ? (
            <div className="grid grid-cols-3 gap-2 rounded-[8px] border border-white/[0.05] bg-[#0A0A0C] px-3 py-2 font-mono-code tabular-nums">
              <div>
                <div className="text-[10px] uppercase tracking-wider text-[#63636A]">RPS</div>
                <div className="mt-0.5 text-[12.5px] font-semibold text-[#F5F5F7]">
                  {h.rps.toFixed(1)}
                </div>
              </div>
              <div>
                <div className="text-[10px] uppercase tracking-wider text-[#63636A]">P95</div>
                <div
                  className={`mt-0.5 text-[12.5px] font-semibold ${
                    h.p95 >= 1000
                      ? "text-[#FF453A]"
                      : h.p95 >= 400
                        ? "text-[#FF9F0A]"
                        : "text-[#F5F5F7]"
                  }`}
                >
                  {Math.round(h.p95)}ms
                </div>
              </div>
              <div>
                <div className="text-[10px] uppercase tracking-wider text-[#63636A]">5xx</div>
                <div
                  className={`mt-0.5 text-[12.5px] font-semibold ${
                    h.errPct >= 5 ? "text-[#FF453A]" : "text-[#F5F5F7]"
                  }`}
                >
                  {h.errPct.toFixed(1)}%
                </div>
              </div>
            </div>
          ) : (
            <div className="flex items-center justify-between rounded-[8px] border border-white/[0.05] bg-[#0A0A0C] px-3 py-2 font-mono-code text-[12px] tabular-nums">
              <span className="text-[#8E8E93]">PostgreSQL Sim</span>
              <span className="font-semibold text-[#F5F5F7]">{h.replicas} primary</span>
            </div>
          )}

          {h.faultNames.length > 0 && (
            <div className="mt-2.5 flex flex-wrap gap-1.5">
              {h.faultNames.map((f) => (
                <span
                  key={f}
                  className="inline-flex items-center gap-1 rounded-full border border-[#FF453A]/30 bg-[#FF453A]/15 px-2.5 py-0.5 text-[11px] font-medium text-[#FF6961]"
                >
                  <Flame className="h-3 w-3" />
                  {f}
                </span>
              ))}
            </div>
          )}
        </div>
      </button>
    );
  };

  const agentStatus = data.stack.agent_ai.status;
  const agentActive = agentStatus === "running" || agentStatus === "awaiting_approval";
  const lastStep = data.agent.steps[data.agent.steps.length - 1];
  const voice = data.stack.voice_alerts;
  const latestCall = voice?.recent_calls?.[0];
  const callActiveOrRecent = Boolean(
    latestCall && (latestCall.status === "initiated" || latestCall.escalated_to_backup),
  );

  return (
    <div className="overflow-hidden rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 shadow-[inset_0_1px_0_rgba(255,255,255,0.04)]">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.06] pb-4">
        <div>
          <h2 className="text-[15px] font-semibold tracking-tight text-[#F5F5F7]">
            Live System Architecture &amp; Control Loop
          </h2>
          <p className="mt-0.5 text-[12.5px] text-[#8E8E93]">
            Click any service node to filter time-series metrics, distributed traces, and structured logs.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-4 text-[12px] text-[#98989F]">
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

      {/* LAYER 1: Live Microservice Mesh */}
      <div className="mt-4 rounded-[12px] border border-white/[0.06] bg-[#0A0A0C] p-4 sm:p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[#8E8E93]">
            1 · Live Microservice Mesh
          </span>
          {selectedService ? (
            <button
              type="button"
              onClick={() => onSelectService(null)}
              className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-white/[0.06] px-2.5 py-1 text-[11.5px] font-medium text-[#F5F5F7] transition hover:bg-white/[0.1]"
            >
              <span>Filtered: <span className="font-mono-code">{selectedService}</span></span>
              <X className="h-3 w-3 text-[#98989F]" />
            </button>
          ) : (
            <span className="text-[11.5px] text-[#63636A]">
              Select a node to scope charts, traces &amp; logs
            </span>
          )}
        </div>

        {/* Tier 1: Ingress -> Edge Gateway -> State Store */}
        <div className="grid grid-cols-1 items-stretch gap-3 lg:grid-cols-[200px_32px_1fr_32px_240px]">
          {/* Loadgen */}
          <div className="flex flex-col justify-between rounded-[12px] border border-white/[0.08] bg-[#111114] p-3.5">
            <div>
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-2 font-mono-code text-[13px] font-semibold text-[#F5F5F7]">
                  <Radio className="h-3.5 w-3.5 text-[#30D158]" />
                  loadgen
                </span>
                <span className="rounded-[6px] border border-white/[0.06] bg-white/[0.05] px-1.5 py-0.5 text-[10.5px] text-[#98989F]">
                  ingress
                </span>
              </div>
              <p className="mt-1 text-[12px] text-[#8E8E93]">Synthetic e-com traffic</p>
            </div>
            <div className="mt-3 flex items-center justify-between rounded-[8px] border border-white/[0.05] bg-[#0A0A0C] px-3 py-2 font-mono-code text-[12px] tabular-nums">
              <span className="text-[#8E8E93]">Rate</span>
              <span className="font-semibold text-[#F5F5F7]">{checkout.rps.toFixed(1)} req/s</span>
            </div>
          </div>

          {/* Connector 1 */}
          <div className="hidden items-center justify-center lg:flex">
            <ArrowRight className="h-4 w-4 text-[#63636A]" style={{ color: edgeStroke("loadgen", "checkout-api") }} />
          </div>

          {/* Edge API */}
          {renderServiceCard(
            "checkout-api",
            "checkout-api",
            "Edge API & Order Saga · POST /checkout",
            checkout,
          )}

          {/* Connector 2 */}
          <div className="hidden items-center justify-center lg:flex">
            <ArrowRight
              className="h-4 w-4"
              style={{
                color:
                  db.status === "critical"
                    ? "#FF453A"
                    : edgeStroke("payments-service", "sim-db"),
              }}
            />
          </div>

          {/* State Store */}
          {renderServiceCard("sim-db", "sim-db", "Shared state store", db, true)}
        </div>

        {/* Tier 2 Label */}
        <div className="mt-4 mb-2.5 flex items-center gap-2">
          <div className="h-px flex-1 bg-white/[0.06]" />
          <span className="text-[10.5px] font-medium uppercase tracking-[0.12em] text-[#63636A]">
            Downstream Domain Services (fan-out from checkout-api)
          </span>
          <div className="h-px flex-1 bg-white/[0.06]" />
        </div>

        {/* Tier 2: 6 Downstream Services in a spacious 3x2 grid */}
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {downstreamCards.map((svc) =>
            renderServiceCard(svc.id, svc.label, svc.subtitle, svc.health),
          )}
        </div>
      </div>

      {/* Telemetry Bus Divider */}
      <div className="my-3 flex flex-wrap items-center justify-center gap-x-6 gap-y-1.5 text-[11.5px] text-[#8E8E93]">
        <span className="inline-flex items-center gap-1.5">
          <Activity className="h-3.5 w-3.5 text-[#98989F]" /> /metrics scraped every 2s
        </span>
        <span className="inline-flex items-center gap-1.5">
          <GitBranch className="h-3.5 w-3.5 text-[#98989F]" /> OTel trace_id spans
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Layers className="h-3.5 w-3.5 text-[#98989F]" /> Structured JSON logs
        </span>
      </div>

      {/* LAYER 2: Telemetry & Control Pipeline */}
      <div className="rounded-[12px] border border-white/[0.06] bg-[#0A0A0C] p-4 sm:p-5">
        <div className="mb-3.5 flex items-center justify-between">
          <span className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[#8E8E93]">
            2 · Telemetry &amp; Control Pipeline
          </span>
          <span className="text-[11.5px] text-[#63636A]">Click any stage to jump to its view</span>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
          {/* 01 Prometheus */}
          <button
            type="button"
            onClick={() => onFocusTab?.("metrics")}
            className={`rounded-[11px] border p-3.5 text-left transition ${
              data.stack.prometheus_grafana.firing_alerts > 0
                ? "border-[#FF9F0A]/45 bg-[#FF9F0A]/[0.06]"
                : "border-white/[0.07] bg-[#111114] hover:border-white/[0.16]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[#F5F5F7]">
                <Activity className="h-3.5 w-3.5 text-[#98989F]" />
                Prometheus
              </span>
              <span className="font-mono-code text-[10px] text-[#63636A]">01</span>
            </div>
            <p className="mt-1.5 text-[12px] text-[#8E8E93]">
              {data.stack.prometheus_grafana.scraped_services}/
              {data.stack.prometheus_grafana.total_services ?? 7} services scraped
            </p>
            <div className="mt-2 font-mono-code text-[12px] tabular-nums">
              {data.stack.prometheus_grafana.firing_alerts > 0 ? (
                <span className="font-semibold text-[#FF9F0A]">
                  {data.stack.prometheus_grafana.firing_alerts} firing alerts
                </span>
              ) : (
                <span className="text-[#98989F]">0 firing alerts</span>
              )}
            </div>
          </button>

          {/* 02 Tempo */}
          <button
            type="button"
            onClick={() => onFocusTab?.("tempo")}
            className={`rounded-[11px] border p-3.5 text-left transition ${
              data.stack.tempo.error_traces > 0
                ? "border-[#FF453A]/35 bg-[#FF453A]/[0.05]"
                : "border-white/[0.07] bg-[#111114] hover:border-white/[0.16]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[#F5F5F7]">
                <GitBranch className="h-3.5 w-3.5 text-[#98989F]" />
                Tempo Traces
              </span>
              <span className="font-mono-code text-[10px] text-[#63636A]">02</span>
            </div>
            <p className="mt-1.5 text-[12px] text-[#8E8E93]">
              {data.stack.tempo.traces_buffered} waterfalls
            </p>
            <div className="mt-2 font-mono-code text-[12px] tabular-nums">
              {data.stack.tempo.error_traces > 0 ? (
                <span className="font-semibold text-[#FF6961]">
                  {data.stack.tempo.error_traces} with errors
                </span>
              ) : (
                <span className="text-[#98989F]">All 200 OK</span>
              )}
            </div>
          </button>

          {/* 03 Loki */}
          <button
            type="button"
            onClick={() => onFocusTab?.("logs")}
            className="rounded-[11px] border border-white/[0.07] bg-[#111114] p-3.5 text-left transition hover:border-white/[0.16]"
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[#F5F5F7]">
                <Server className="h-3.5 w-3.5 text-[#98989F]" />
                Loki Logs
              </span>
              <span className="font-mono-code text-[10px] text-[#63636A]">03</span>
            </div>
            <p className="mt-1.5 text-[12px] text-[#8E8E93]">
              {data.stack.loki.logs_buffered} buffered lines
            </p>
            <div className="mt-2 font-mono-code text-[12px] tabular-nums">
              {data.stack.loki.error_logs > 0 ? (
                <span className="font-semibold text-[#FF6961]">
                  {data.stack.loki.error_logs} errors
                </span>
              ) : (
                <span className="text-[#98989F]">0 errors</span>
              )}
            </div>
          </button>

          {/* 04 LangGraph Agent */}
          <button
            type="button"
            onClick={() => onFocusTab?.("agent")}
            className={`rounded-[11px] border p-3.5 text-left transition ${
              agentActive
                ? "border-white/25 bg-white/[0.06]"
                : "border-white/[0.07] bg-[#111114] hover:border-white/[0.16]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[#F5F5F7]">
                <Brain className="h-3.5 w-3.5 text-[#98989F]" />
                LangGraph Agent
              </span>
              <span className="flex items-center gap-1.5">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    agentActive ? "animate-ping bg-[#0A84FF]" : "bg-[#30D158]"
                  }`}
                />
                <span className="font-mono-code text-[10px] text-[#63636A]">04</span>
              </span>
            </div>
            <p className="mt-1.5 truncate font-mono-code text-[11.5px] text-[#8E8E93]">
              {data.stack.agent_ai.active_model}
            </p>
            <div className="mt-2 flex items-center gap-1.5 text-[12px]">
              <Sparkles className="h-3 w-3 shrink-0 text-[#98989F]" />
              <span className="truncate font-medium text-[#E5E5EA]">
                {lastStep ? lastStep.node.replaceAll("_", " ") : "Standing by"}
              </span>
            </div>
          </button>

          {/* 05 Human Gate */}
          <button
            type="button"
            onClick={() => onFocusTab?.("agent")}
            className={`rounded-[11px] border p-3.5 text-left transition ${
              data.agent.pending_proposal
                ? "border-[#FF9F0A]/50 bg-[#FF9F0A]/[0.07]"
                : "border-white/[0.07] bg-[#111114] hover:border-white/[0.16]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[#F5F5F7]">
                {data.agent.pending_proposal ? (
                  <ShieldAlert className="h-3.5 w-3.5 text-[#FF9F0A]" />
                ) : (
                  <UserCheck className="h-3.5 w-3.5 text-[#98989F]" />
                )}
                Human Gate
              </span>
              <Zap className="h-3 w-3 text-[#63636A]" />
            </div>
            <p className="mt-1.5 text-[12px] text-[#8E8E93]">
              {data.stack.rag_memory.indexed_incidents} RAG records
            </p>
            <div className="mt-2 text-[12px] font-medium">
              {data.agent.pending_proposal ? (
                <span className="text-[#FF9F0A]">Approval needed</span>
              ) : (
                <span className="text-[#98989F]">Allowlisted</span>
              )}
            </div>
          </button>

          {/* 06 On-Call Voice (Vobiz) */}
          <button
            type="button"
            onClick={() => onFocusTab?.("logs")}
            className={`rounded-[11px] border p-3.5 text-left transition ${
              latestCall?.status === "failed"
                ? "border-[#FF453A]/45 bg-[#FF453A]/[0.07]"
                : callActiveOrRecent
                  ? "border-[#FF9F0A]/50 bg-[#FF9F0A]/[0.07]"
                  : "border-white/[0.07] bg-[#111114] hover:border-white/[0.16]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[#F5F5F7]">
                <PhoneCall
                  className={`h-3.5 w-3.5 ${
                    callActiveOrRecent ? "text-[#FF9F0A]" : "text-[#98989F]"
                  }`}
                />
                On-Call Voice
              </span>
              <span className="flex items-center gap-1.5">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    callActiveOrRecent
                      ? "animate-ping bg-[#FF9F0A]"
                      : voice?.enabled
                        ? "bg-[#30D158]"
                        : "bg-[#63636A]"
                  }`}
                />
                <span className="font-mono-code text-[10px] text-[#63636A]">06</span>
              </span>
            </div>
            <p className="mt-1.5 truncate font-mono-code text-[11.5px] text-[#8E8E93]">
              {latestCall
                ? `${latestCall.is_backup ? "Backup: " : "Primary: "}${latestCall.to_number}`
                : voice?.oncall_numbers?.length
                  ? `${voice.oncall_numbers.length} responders ready`
                  : "Unconfigured"}
            </p>
            <div className="mt-2 font-mono-code text-[11.5px] font-medium tabular-nums">
              {latestCall ? (
                <span
                  className={
                    latestCall.escalated_to_backup || latestCall.is_backup
                      ? "text-[#FF9F0A]"
                      : latestCall.status === "initiated"
                        ? "text-[#30D158]"
                        : "text-[#98989F]"
                  }
                >
                  {latestCall.escalated_to_backup
                    ? "Escalated → Backup"
                    : latestCall.hangup_cause
                      ? `${latestCall.hangup_status || latestCall.status} (${latestCall.hangup_cause})`
                      : latestCall.status}
                </span>
              ) : (
                <span className="text-[#98989F]">
                  {voice?.calls_last_hour ?? 0}/{voice?.max_calls_per_hour ?? 5} calls/hr
                </span>
              )}
            </div>
          </button>
        </div>

        {/* Live Vobiz Voice Failover Strip */}
        {voice && (voice.oncall_numbers.length > 0 || voice.recent_calls.length > 0) && (
          <div className="mt-3.5 rounded-[10px] border border-white/[0.06] bg-[#111114] px-3.5 py-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
              <div className="flex flex-wrap items-center gap-2 text-[#D1D1D6]">
                <span className="font-semibold text-[#F5F5F7]">Voice Escalation Chain:</span>
                <span className="rounded bg-white/[0.06] px-2 py-0.5 font-mono-code text-[11px] text-[#8E8E93]">
                  CRITICAL Log / Incident
                </span>
                <ArrowRight className="h-3 w-3 text-[#63636A]" />
                {voice.oncall_numbers.map((num, idx) => {
                  const activeForNum =
                    latestCall && latestCall.to_number === num ? latestCall : null;
                  return (
                    <span key={num} className="inline-flex items-center gap-1.5">
                      {idx > 0 && (
                        <>
                          <span className="text-[10.5px] text-[#63636A]">if no answer</span>
                          <ArrowRight className="h-3 w-3 text-[#63636A]" />
                        </>
                      )}
                      <span
                        className={`rounded-md border px-2 py-0.5 font-mono-code text-[11px] ${
                          activeForNum?.status === "initiated"
                            ? "border-[#FF9F0A]/45 bg-[#FF9F0A]/15 text-[#FFB340]"
                            : "border-white/[0.08] bg-[#0A0A0C] text-[#E5E5EA]"
                        }`}
                      >
                        {idx === 0 ? "1st " : "2nd "}
                        {num}
                      </span>
                    </span>
                  );
                })}
              </div>
              <span className="font-mono-code text-[11px] text-[#8E8E93] tabular-nums">
                {voice.calls_last_hour}/{voice.max_calls_per_hour} calls/hr
                {voice.dry_run ? " · DRY_RUN" : ""}
              </span>
            </div>
            {latestCall && (
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.05] pt-2 text-[11px] text-[#98989F]">
                <span className="truncate">
                  Latest call: <span className="text-[#E5E5EA]">{latestCall.summary}</span>
                </span>
                <span className="font-mono-code text-[#D1D1D6]">
                  {latestCall.status}
                  {latestCall.hangup_cause ? ` · ${latestCall.hangup_cause}` : ""}
                  {latestCall.call_uuid ? ` · ${latestCall.call_uuid.slice(0, 8)}` : ""}
                </span>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Subtle DB / RAG footer */}
      <div className="mt-3.5 flex flex-wrap items-center justify-between gap-2 px-1 text-[11.5px] text-[#8E8E93]">
        <span className="inline-flex items-center gap-1.5">
          <Database className="h-3.5 w-3.5 text-[#63636A]" />
          Hybrid RAG ({data.stack.rag_memory.mode} · {data.stack.rag_memory.embedding_model})
        </span>
        <span>
          LLM Failover:{" "}
          <span className="font-mono-code text-[#D1D1D6]">{data.stack.agent_ai.primary_model}</span>{" "}
          →{" "}
          <span className="font-mono-code text-[#D1D1D6]">{data.stack.agent_ai.fallback_model}</span>
        </span>
      </div>
    </div>
  );
}
