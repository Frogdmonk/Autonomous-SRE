"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  Brain,
  CheckCircle2,
  GitBranch,
  Pause,
  Play,
  RotateCcw,
  ShieldAlert,
  Terminal,
  XCircle,
  Zap,
} from "lucide-react";
import { Button, PageHeader, SegmentedControl } from "@/components/ui";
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
        text: "Remediation approved & executing! Watch stages 10–12 run and metrics return to green.",
      });
      void queryClient.invalidateQueries({ queryKey: ["live-observability"] });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
    },
    onError: (err: Error) => {
      setBannerMsg({ kind: "error", text: err.message });
    },
  });

  const rejectMut = useMutation({
    mutationFn: (proposalId: string) =>
      api.rejectProposal(
        proposalId,
        operator.trim() || "sre-operator",
        "Rejected live from Glass Box Mission Control",
      ),
    onSuccess: () => {
      setBannerMsg({
        kind: "info",
        text: "Remediation proposal rejected. No infrastructure changes were executed.",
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
      {/* Apple Carbon Header */}
      <PageHeader
        title={
          effectiveMode === "targets"
            ? "Glass Box — Connected Applications"
            : "Glass Box — Microservice Mesh"
        }
        description={
          effectiveMode === "targets"
            ? "Real-time topology, latency curves, browser fetch/XHR waterfalls, JS error streams, and AI root-cause reasoning."
            : "Live Prometheus metrics, Tempo distributed traces, Loki structured logs, and LangGraph diagnostic stages."
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <SegmentedControl
              value={effectiveMode}
              onChange={(m) => setModePref(m)}
              options={[
                {
                  id: "targets",
                  label: `Latched Apps (${targetsQ.data?.targets.length ?? 0})`,
                },
                { id: "sim", label: "Microservices Lab" },
              ]}
            />
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setLivePaused((p) => !p)}
            >
              {livePaused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}
              {livePaused ? "Resume" : "Pause"}
            </Button>
            {effectiveMode === "sim" && (
              <>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => resetMut.mutate()}
                  disabled={resetMut.isPending}
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Reset
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => injectMut.mutate()}
                  disabled={injectMut.isPending}
                >
                  <Zap className="h-3.5 w-3.5" />
                  {injectMut.isPending ? "Injecting…" : "Inject Fault"}
                </Button>
              </>
            )}
          </div>
        }
      />

      {/* Mode 1: Real Latched Websites & Their Live Network Calls */}
      {effectiveMode === "targets" ? (
        targetsQ.isLoading || !targetsQ.data ? (
          <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-12 text-center text-sm text-[#8E8E93]">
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
            <div className="rounded-[14px] border border-[#FF9F0A]/40 bg-[#111114] bg-gradient-to-b from-[#FF9F0A]/[0.06] to-transparent p-5">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="max-w-2xl">
                  <div className="flex items-center gap-2">
                    <ShieldAlert className="h-4 w-4 text-[#FF9F0A]" />
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-[#FF9F0A]">
                      Human Gate · Approval Required
                    </span>
                  </div>
                  <h2 className="mt-1 text-[15px] font-semibold text-[#F5F5F7]">
                    <span className="font-mono-code text-[#FFB340]">{pending.action_type}</span> on{" "}
                    <span className="font-mono-code">{pending.target_service}</span>
                  </h2>
                  <p className="mt-1 text-xs leading-relaxed text-[#98989F]">{pending.rationale}</p>
                </div>
                <div className="flex flex-wrap items-center gap-2.5">
                  <Link
                    href={`/incidents/${pending.incident_id}`}
                    className="inline-flex items-center gap-1.5 rounded-[9px] border border-white/[0.1] bg-white/[0.05] px-3.5 py-2 text-xs font-medium text-[#E5E5EA] transition hover:bg-white/[0.09]"
                  >
                    Inspect Full Record
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                  <Button
                    variant="danger"
                    size="md"
                    onClick={() => rejectMut.mutate(pending.id)}
                    disabled={approveMut.isPending || rejectMut.isPending}
                  >
                    <XCircle className="h-3.5 w-3.5" />
                    Reject
                  </Button>
                  <Button
                    variant="primary"
                    size="md"
                    onClick={() => approveMut.mutate(pending.id)}
                    disabled={approveMut.isPending || rejectMut.isPending}
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {approveMut.isPending ? "Executing…" : "Approve & Execute"}
                  </Button>
                </div>
              </div>
            </div>
          )}

          {liveQ.isLoading || !data ? (
            <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-12 text-center text-sm text-[#8E8E93]">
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
                <SegmentedControl
                  value={activeTab}
                  onChange={setActiveTab}
                  options={[
                    { id: "all", label: "All Pillars" },
                    { id: "metrics", label: "Prometheus" },
                    { id: "tempo", label: "Tempo Traces" },
                    { id: "agent", label: "LangGraph Brain" },
                    { id: "logs", label: "Loki Logs" },
                  ]}
                />

                {selectedService && (
                  <button
                    type="button"
                    onClick={() => setSelectedService(null)}
                    className="inline-flex items-center gap-2 rounded-full border border-white/[0.12] bg-[#111114] px-3 py-1.5 text-xs text-[#D1D1D6] transition hover:border-white/[0.2]"
                  >
                    <span className="text-[#8E8E93]">Filtered to</span>
                    <span className="font-mono-code font-semibold text-[#F5F5F7]">
                      {selectedService}
                    </span>
                    <span className="text-[#63636A]">×</span>
                  </button>
                )}
              </div>

              {(activeTab === "all" || activeTab === "metrics") && (
                <section className="space-y-3">
                  <div className="flex items-center justify-between px-0.5">
                    <div className="flex items-center gap-2">
                      <Activity className="h-4 w-4 text-[#98989F]" />
                      <h2 className="text-[15px] font-semibold tracking-tight text-[#F5F5F7]">
                        Prometheus &amp; Grafana — Live Golden Signals
                      </h2>
                    </div>
                    <span className="text-[12px] text-[#63636A]">
                      {selectedService ? selectedService : "All 7 services"}
                    </span>
                  </div>
                  <MetricsCharts data={data} selectedService={selectedService} />
                </section>
              )}

              {(activeTab === "all" || activeTab === "tempo") && (
                <section className="space-y-3">
                  <div className="flex items-center justify-between px-0.5">
                    <div className="flex items-center gap-2">
                      <GitBranch className="h-4 w-4 text-[#98989F]" />
                      <h2 className="text-[15px] font-semibold tracking-tight text-[#F5F5F7]">
                        Tempo — Live Distributed Trace Waterfalls
                      </h2>
                    </div>
                    <span className="text-[12px] text-[#63636A]">
                      {selectedService ? selectedService : "End-to-end spans"}
                    </span>
                  </div>
                  <TraceWaterfall data={data} selectedService={selectedService} />
                </section>
              )}

              {(activeTab === "all" || activeTab === "agent") && (
                <section className="space-y-3">
                  <div className="flex items-center justify-between px-0.5">
                    <div className="flex items-center gap-2">
                      <Brain className="h-4 w-4 text-[#98989F]" />
                      <h2 className="text-[15px] font-semibold tracking-tight text-[#F5F5F7]">
                        Agentic AI — Live LangGraph Steps &amp; RAG Reasoning
                      </h2>
                    </div>
                    <span className="text-[12px] text-[#63636A]">
                      {data.stack.agent_ai.active_model}
                    </span>
                  </div>
                  <AgentBrainView
                    data={data}
                    onApprove={(proposalId) => approveMut.mutate(proposalId)}
                    onReject={(proposalId) => rejectMut.mutate(proposalId)}
                    isDeciding={approveMut.isPending || rejectMut.isPending}
                  />
                </section>
              )}

              {(activeTab === "all" || activeTab === "logs") && (
                <section className="space-y-3">
                  <div className="flex items-center justify-between px-0.5">
                    <div className="flex items-center gap-2">
                      <Terminal className="h-4 w-4 text-[#98989F]" />
                      <h2 className="text-[15px] font-semibold tracking-tight text-[#F5F5F7]">
                        Loki Logs &amp; Immutable Audit Timeline
                      </h2>
                    </div>
                    <span className="text-[12px] text-[#63636A]">
                      {selectedService ? selectedService : "All streams"}
                    </span>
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
