"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  Brain,
  CheckCircle2,
  Cpu,
  Eye,
  GitBranch,
  Globe,
  Pause,
  Play,
  RotateCcw,
  ShieldAlert,
  Terminal,
  Zap,
} from "lucide-react";
import { api } from "@/lib/api";
import { useOperator } from "@/components/providers";
import { TopologyMap } from "@/components/observability/TopologyMap";
import { MetricsCharts } from "@/components/observability/MetricsCharts";
import { TraceWaterfall } from "@/components/observability/TraceWaterfall";
import {
  AgentBrainView,
  LiveLogsAndEventsView,
} from "@/components/observability/AgentBrainView";
import { LiveTargetGlassBox } from "@/components/observability/LiveTargetGlassBox";

type TabId = "all" | "metrics" | "tempo" | "agent" | "logs";
type ModePreference = "auto" | "targets" | "sim";

export default function LiveObservabilityPage() {
  const queryClient = useQueryClient();
  const { operator } = useOperator();
  const [livePaused, setLivePaused] = useState(false);
  const [modePref, setModePref] = useState<ModePreference>("auto");
  const [selectedTargetId, setSelectedTargetId] = useState<string | null>(null);
  const [selectedService, setSelectedService] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<TabId>("all");
  const [bannerMsg, setBannerMsg] = useState<{ kind: "info" | "error" | "ok"; text: string } | null>(
    null,
  );

  const targetsQ = useQuery({
    queryKey: ["live-targets-observability", selectedTargetId],
    queryFn: () => api.getLiveTargetsObservability(selectedTargetId ?? undefined),
    refetchInterval: livePaused ? false : 2000,
  });

  const hasLiveTargets = (targetsQ.data?.targets.length ?? 0) > 0;
  const effectiveMode: "targets" | "sim" =
    modePref === "auto" ? (hasLiveTargets ? "targets" : "sim") : modePref;

  const liveQ = useQuery({
    queryKey: ["live-observability"],
    queryFn: () => api.getLiveObservability(),
    enabled: effectiveMode === "sim",
    refetchInterval: livePaused || effectiveMode !== "sim" ? false : 2000,
  });

  const injectMut = useMutation({
    mutationFn: () =>
      api.launchFaultAndInvestigate({
        mode: "random",
        duration_seconds: 240,
        auto_investigate: true,
      }),
    onSuccess: (res) => {
      setBannerMsg({
        kind: "info",
        text: `Injected ${res.fault} — watch Topology, Grafana charts, Tempo traces, and Agentic AI react live!`,
      });
      void queryClient.invalidateQueries({ queryKey: ["live-observability"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
    },
    onError: (err: Error) => {
      setBannerMsg({ kind: "error", text: err.message });
    },
  });

  const approveMut = useMutation({
    mutationFn: (proposalId: string) =>
      api.approveProposal(
        proposalId,
        operator.trim() || "sre-operator",
        "Approved live from Glass Box Mission Control",
      ),
    onSuccess: () => {
      setBannerMsg({
        kind: "ok",
        text: "Remediation approved & executing! Watch the active fault clear and charts return to green.",
      });
      void queryClient.invalidateQueries({ queryKey: ["live-observability"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
    },
    onError: (err: Error) => {
      setBannerMsg({ kind: "error", text: err.message });
    },
  });

  const resetMut = useMutation({
    mutationFn: api.resetSimulation,
    onSuccess: () => {
      setBannerMsg({ kind: "ok", text: "All simulated microservices reset to healthy baseline." });
      void queryClient.invalidateQueries({ queryKey: ["live-observability"] });
    },
  });

  const data = liveQ.data;
  const pending = data?.agent.pending_proposal;

  return (
    <div className="space-y-6">
      {/* Apple-style Hero Header */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="inline-flex items-center gap-2 rounded-full border border-white/[0.1] bg-white/[0.04] px-3 py-1 text-[11px] font-medium text-zinc-300">
            <span
              className={`h-2 w-2 rounded-full ${
                livePaused ? "bg-[#FF9F0A]" : "animate-pulse bg-[#30D158]"
              }`}
            />
            {livePaused ? "Stream Paused" : "Live Glass Box · 2s telemetry stream"}
          </div>
          <h1 className="mt-2.5 text-[28px] font-semibold tracking-tight text-white">
            {effectiveMode === "targets"
              ? "Live Glass Box — Connected Websites & Network Calls"
              : "Live Glass Box — Simulated Microservices Lab"}
          </h1>
          <p className="mt-1 max-w-2xl text-[13.5px] text-zinc-400">
            {effectiveMode === "targets"
              ? "Real-time topology, response latency charts, fetch/XHR waterfalls, JS error streams, and AI root-cause reasoning directly from the live websites & Chrome tabs you latched onto."
              : "Watch synthetic traffic across simulated microservices, Grafana/Prometheus metrics, Tempo trace waterfalls, Loki logs, and LangGraph steps."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Source Switcher: Latched Live Websites vs Simulated Lab */}
          <div className="inline-flex rounded-full border border-white/[0.1] bg-[#0e121a] p-1">
            <button
              type="button"
              onClick={() => setModePref("targets")}
              className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition ${
                effectiveMode === "targets"
                  ? "bg-[#30D158]/20 text-[#5CE17E]"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <Globe className="h-3.5 w-3.5" />
              Latched Websites ({targetsQ.data?.targets.length ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setModePref("sim")}
              className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition ${
                effectiveMode === "sim"
                  ? "bg-[#0A84FF]/25 text-[#64D2FF]"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <Cpu className="h-3.5 w-3.5" />
              Simulated Lab
            </button>
          </div>

          <button
            type="button"
            onClick={() => setLivePaused((p) => !p)}
            className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.1] bg-white/[0.05] px-3.5 py-2 text-xs font-medium text-zinc-200 transition hover:bg-white/[0.1]"
          >
            {livePaused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}
            {livePaused ? "Resume" : "Pause"}
          </button>

          {effectiveMode === "sim" && (
            <>
              <button
                type="button"
                onClick={() => resetMut.mutate()}
                disabled={resetMut.isPending}
                className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.1] bg-white/[0.05] px-3.5 py-2 text-xs font-medium text-zinc-200 transition hover:bg-white/[0.1] disabled:opacity-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Reset Faults
              </button>

              <button
                type="button"
                onClick={() => injectMut.mutate()}
                disabled={injectMut.isPending}
                className="inline-flex items-center gap-2 rounded-full bg-[#0A84FF] px-4 py-2 text-xs font-semibold text-white shadow-[0_6px_20px_rgba(10,132,255,0.4)] transition hover:bg-[#3395ff] disabled:opacity-60"
              >
                <Zap className="h-3.5 w-3.5" />
                {injectMut.isPending ? "Injecting & Collecting…" : "Inject New Fault & Watch Live"}
              </button>
            </>
          )}
        </div>
      </div>

      {/* Mode 1: Real Latched Websites & Their Live Network Calls */}
      {effectiveMode === "targets" ? (
        targetsQ.isLoading || !targetsQ.data ? (
          <div className="rounded-3xl border border-white/[0.08] bg-[#0e121a]/80 p-12 text-center text-sm text-zinc-400">
            Loading live latched website telemetry…
          </div>
        ) : (
          <LiveTargetGlassBox
            data={targetsQ.data}
            selectedTargetId={selectedTargetId}
            onSelectTargetId={setSelectedTargetId}
          />
        )
      ) : (
        <>
          {/* Mode 2: Simulated Microservices Lab */}
          {bannerMsg && (
            <div
              className={`flex items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-xs ${
                bannerMsg.kind === "error"
                  ? "border-[#FF453A]/40 bg-[#FF453A]/10 text-[#FF6961]"
                  : bannerMsg.kind === "ok"
                    ? "border-[#30D158]/40 bg-[#30D158]/10 text-[#30D158]"
                    : "border-[#0A84FF]/40 bg-[#0A84FF]/10 text-[#64D2FF]"
              }`}
            >
              <span>{bannerMsg.text}</span>
              <button
                type="button"
                onClick={() => setBannerMsg(null)}
                className="text-zinc-400 hover:text-white"
              >
                Dismiss
              </button>
            </div>
          )}

          {pending && (
            <div className="rounded-3xl border border-[#FF9F0A]/55 bg-gradient-to-r from-[#FF9F0A]/[0.14] via-[#FF9F0A]/[0.08] to-[#0A84FF]/[0.08] p-5 shadow-[0_0_32px_rgba(255,159,10,0.16)]">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="max-w-2xl">
                  <div className="flex items-center gap-2">
                    <ShieldAlert className="h-4 w-4 animate-pulse text-[#FFD60A]" />
                    <span className="text-[11px] font-bold uppercase tracking-wider text-[#FFD60A]">
                      Human Gate · Agent Proposed a Live Fix
                    </span>
                  </div>
                  <h2 className="mt-1 text-[16px] font-semibold text-white">
                    <span className="font-mono-code text-[#FFD60A]">{pending.action_type}</span> on{" "}
                    <span className="font-mono-code">{pending.target_service}</span>
                  </h2>
                  <p className="mt-1 text-xs leading-relaxed text-zinc-200">{pending.rationale}</p>
                </div>
                <div className="flex flex-wrap items-center gap-2.5">
                  <Link
                    href={`/incidents/${pending.incident_id}`}
                    className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.15] bg-black/30 px-4 py-2 text-xs font-medium text-white transition hover:bg-black/50"
                  >
                    Inspect Full Diagnosis &amp; Record
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                  <button
                    type="button"
                    onClick={() => approveMut.mutate(pending.id)}
                    disabled={approveMut.isPending}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[#30D158] px-4 py-2 text-xs font-semibold text-black shadow-[0_6px_20px_rgba(48,209,88,0.35)] transition hover:bg-[#3ee066] disabled:opacity-60"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {approveMut.isPending ? "Executing…" : "Approve & Watch It Fix Live"}
                  </button>
                </div>
              </div>
            </div>
          )}

          {liveQ.isLoading || !data ? (
            <div className="rounded-3xl border border-white/[0.08] bg-[#0e121a]/80 p-12 text-center text-sm text-zinc-400">
              Connecting to simulated telemetry stream…
            </div>
          ) : (
            <>
              <TopologyMap
                data={data}
                selectedService={selectedService}
                onSelectService={setSelectedService}
                onFocusTab={(tab) => setActiveTab(tab)}
              />

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="inline-flex flex-wrap gap-1 rounded-2xl border border-white/[0.08] bg-[#0e121a]/90 p-1">
                  {(
                    [
                      ["all", "All Live Pillars", Eye],
                      ["metrics", "Grafana / Prometheus", Activity],
                      ["tempo", "Tempo Traces", GitBranch],
                      ["agent", "Agentic AI & RAG", Brain],
                      ["logs", "Loki Logs & Audit", Terminal],
                    ] as const
                  ).map(([id, label, Icon]) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setActiveTab(id)}
                      className={`inline-flex items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-medium transition ${
                        activeTab === id
                          ? "bg-white/[0.14] text-white shadow-sm"
                          : "text-zinc-400 hover:text-zinc-200"
                      }`}
                    >
                      <Icon className="h-3.5 w-3.5" />
                      {label}
                    </button>
                  ))}
                </div>

                {selectedService && (
                  <div className="text-xs text-zinc-400">
                    Filtered to{" "}
                    <span className="font-mono-code font-semibold text-[#64D2FF]">
                      {selectedService}
                    </span>
                  </div>
                )}
              </div>

              {(activeTab === "all" || activeTab === "metrics") && (
                <section className="space-y-2.5">
                  <div className="flex items-center gap-2 px-1">
                    <Activity className="h-4 w-4 text-[#FF9F0A]" />
                    <h2 className="text-[14px] font-semibold text-white">
                      Prometheus &amp; Grafana — Live Golden Signals
                    </h2>
                  </div>
                  <MetricsCharts data={data} selectedService={selectedService} />
                </section>
              )}

              {(activeTab === "all" || activeTab === "tempo") && (
                <section className="space-y-2.5">
                  <div className="flex items-center gap-2 px-1">
                    <GitBranch className="h-4 w-4 text-[#64D2FF]" />
                    <h2 className="text-[14px] font-semibold text-white">
                      Tempo — Live Distributed Trace Waterfalls
                    </h2>
                  </div>
                  <TraceWaterfall data={data} selectedService={selectedService} />
                </section>
              )}

              {(activeTab === "all" || activeTab === "agent") && (
                <section className="space-y-2.5">
                  <div className="flex items-center gap-2 px-1">
                    <Brain className="h-4 w-4 text-[#0A84FF]" />
                    <h2 className="text-[14px] font-semibold text-white">
                      Agentic AI — Live LangGraph Steps, Tool Queries &amp; RAG Reasoning
                    </h2>
                  </div>
                  <AgentBrainView data={data} />
                </section>
              )}

              {(activeTab === "all" || activeTab === "logs") && (
                <section className="space-y-2.5">
                  <div className="flex items-center gap-2 px-1">
                    <Terminal className="h-4 w-4 text-[#BF5AF2]" />
                    <h2 className="text-[14px] font-semibold text-white">
                      Loki Logs &amp; Immutable Audit Timeline
                    </h2>
                  </div>
                  <LiveLogsAndEventsView data={data} selectedService={selectedService} />
                </section>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
