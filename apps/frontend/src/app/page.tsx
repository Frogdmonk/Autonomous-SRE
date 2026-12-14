"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  ChevronRight,
  Cpu,
  Flame,
  RefreshCw,
  RotateCcw,
  Server,
  ShieldAlert,
  Sliders,
  Sparkles,
  Zap,
} from "lucide-react";
import {
  Button,
  Callout,
  SheetDialog,
  Skeleton,
  StatusPill,
  Surface,
  formatRelativeTime,
} from "@/components/ui";
import { api, ApiClientError } from "@/lib/api";

const FAULT_KIND_OPTIONS = [
  { id: "latency", label: "Slow Query / Latency Regression (+1.6s p95)" },
  { id: "error_rate", label: "Bad Deployment v1.4.2 (HTTP 5xx Crash)" },
  { id: "db_down", label: "Database Connection Refused (sim-db outage)" },
  { id: "cpu_burn", label: "CPU Pressure (Bounded Busy-Loop Thread)" },
  { id: "hang", label: "Dependency Hang (504 Gateway Timeouts)" },
] as const;

export default function OverviewPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [banner, setBanner] = useState<{
    tone: "success" | "error" | "info";
    title: string;
    message: string;
  } | null>(null);
  const [customOpen, setCustomOpen] = useState(false);
  const [customService, setCustomService] = useState("inventory-service");
  const [customKind, setCustomKind] = useState("latency");

  const summaryQ = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: api.getDashboardSummary,
    refetchInterval: 4000,
  });

  const simStateQ = useQuery({
    queryKey: ["sim-state"],
    queryFn: api.getSimState,
    refetchInterval: 3000,
  });

  const scenariosQ = useQuery({
    queryKey: ["sim-scenarios"],
    queryFn: api.listScenarios,
  });

  const launchMut = useMutation({
    mutationFn: api.launchFaultAndInvestigate,
    onSuccess: (res) => {
      setCustomOpen(false);
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      queryClient.invalidateQueries({ queryKey: ["sim-state"] });
      router.push(`/incidents/${res.incident_id}`);
    },
    onError: (err) => {
      const msg = err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err);
      setBanner({ tone: "error", title: "Could not inject fault", message: msg });
    },
  });

  const resetMut = useMutation({
    mutationFn: api.resetSimulation,
    onSuccess: () => {
      setBanner({
        tone: "info",
        title: "Simulation restored to baseline",
        message:
          "All injected faults cleared across checkout-api, payments-service, inventory-service, and sim-db.",
      });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      queryClient.invalidateQueries({ queryKey: ["sim-state"] });
    },
    onError: (err) => {
      const msg = err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err);
      setBanner({ tone: "error", title: "Reset failed", message: msg });
    },
  });

  const awaitingIncidents = (summaryQ.data?.recent_incidents || []).filter(
    (inc) => inc.status === "awaiting_approval" || inc.latest_run_status === "awaiting_approval",
  );

  const liveServices = simStateQ.data?.services || {};

  return (
    <div className="space-y-8">
      {/* Header + 1-Click Live Fault Injection CTA */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[28px] font-semibold tracking-[-0.025em] text-white">
            Operations Overview
          </h1>
          <p className="mt-1 text-sm text-zinc-400">
            Inject real faults into the live microservices, watch the agent diagnose root cause, and approve its fix at the Human Gate.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="primary"
            size="md"
            disabled={launchMut.isPending}
            onClick={() => launchMut.mutate({ mode: "random", auto_investigate: true })}
          >
            <Zap className="h-4 w-4" />
            {launchMut.isPending ? "Injecting & Launching…" : "Inject New Fault & Test Agent"}
          </Button>
          <Button
            variant="secondary"
            size="md"
            disabled={launchMut.isPending}
            onClick={() => setCustomOpen(true)}
          >
            <Sliders className="h-3.5 w-3.5" />
            Custom Fault…
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              summaryQ.refetch();
              simStateQ.refetch();
            }}
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {launchMut.isPending && (
        <Callout
          tone="info"
          title="Injecting live fault into microservice & collecting telemetry…"
          message="Sending fault to sim-controller, letting live loadgen traffic emit metrics/logs/traces (~4s), and starting the LangGraph investigation agent."
        />
      )}

      {banner && (
        <Callout
          tone={banner.tone}
          title={banner.title}
          message={banner.message}
          onDismiss={() => setBanner(null)}
        />
      )}

      {summaryQ.isError && (
        <Callout
          tone="error"
          title="Platform API unreachable"
          message={
            summaryQ.error instanceof ApiClientError
              ? `${summaryQ.error.code}: ${summaryQ.error.message}`
              : String(summaryQ.error)
          }
        />
      )}

      {/* Priority Human-in-the-Loop Queue Spotlight */}
      {awaitingIncidents.length > 0 && (
        <Surface highlight="amber" className="p-5">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <div className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#FF9F0A]/20 text-[#FFD060]">
                <ShieldAlert className="h-4 w-4 animate-beacon" />
              </div>
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Human-in-the-Loop Action Required
                </h2>
                <p className="text-xs text-[#FFD899]/90">
                  {awaitingIncidents.length} remediation{" "}
                  {awaitingIncidents.length === 1 ? "proposal is" : "proposals are"} paused at the
                  Human Gate. Nothing executes until you explicitly approve.
                </p>
              </div>
            </div>
          </div>
          <div className="divide-y divide-white/[0.08] rounded-xl border border-white/[0.08] bg-black/25">
            {awaitingIncidents.map((inc) => (
              <Link
                key={inc.id}
                href={`/incidents/${inc.id}`}
                className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 transition hover:bg-white/[0.04]"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-sm font-medium text-white">{inc.title}</span>
                    <StatusPill value={inc.severity} />
                  </div>
                  <div className="mt-0.5 flex items-center gap-2 text-xs text-zinc-400">
                    <span className="font-mono-code text-zinc-300">{inc.primary_service}</span>
                    <span>·</span>
                    <span>{formatRelativeTime(inc.opened_at)}</span>
                  </div>
                </div>
                <span className="inline-flex items-center gap-1 rounded-xl bg-[#FF9F0A] px-3.5 py-1.5 text-xs font-semibold text-black">
                  Review &amp; Decide
                  <ArrowRight className="h-3.5 w-3.5" />
                </span>
              </Link>
            ))}
          </div>
        </Surface>
      )}

      {/* LIVE MICROSERVICES HEALTH STRIP */}
      <div>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-zinc-400">
            <Server className="h-3.5 w-3.5 text-[#0A84FF]" />
            Live Simulated Microservices
          </div>
          <Link
            href="/observability"
            className="inline-flex items-center gap-1.5 rounded-full border border-[#0A84FF]/35 bg-[#0A84FF]/10 px-3 py-1 text-[11.5px] font-medium text-[#64D2FF] transition hover:bg-[#0A84FF]/20"
          >
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#30D158]" />
            Open Live Glass Box (Grafana · Tempo · Loki · AI Brain)
            <ArrowRight className="h-3 w-3" />
          </Link>
        </div>
        <div className="grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
          {(["checkout-api", "payments-service", "inventory-service", "sim-db"] as const).map(
            (svcName) => {
              const st = liveServices[svcName];
              const faults = Object.keys(st?.active_faults || {});
              const hasFault = faults.length > 0;
              return (
                <Surface
                  key={svcName}
                  highlight={hasFault ? "red" : "none"}
                  className="p-4"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono-code text-xs font-semibold text-white">
                      {svcName}
                    </span>
                    <span
                      className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                        hasFault
                          ? "border-[#FF453A]/40 bg-[#FF453A]/15 text-[#FF6961]"
                          : "border-[#30D158]/30 bg-[#30D158]/15 text-[#5CE17E]"
                      }`}
                    >
                      <span
                        className={`h-1.5 w-1.5 rounded-full ${
                          hasFault ? "bg-[#FF453A] animate-beacon" : "bg-[#30D158]"
                        }`}
                      />
                      {hasFault ? "Fault Active" : "Healthy"}
                    </span>
                  </div>
                  <div className="mt-2.5 flex items-center gap-3 font-mono-code text-[11px] text-zinc-400 tabular-nums">
                    <span>{st?.version || "—"}</span>
                    <span>·</span>
                    <span>{st?.replicas ?? "—"}x</span>
                    <span>·</span>
                    <span>restarts {st?.restart_count ?? 0}</span>
                  </div>
                  {hasFault ? (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {faults.map((fk) => (
                        <span
                          key={fk}
                          className="rounded-md border border-[#FF453A]/35 bg-[#FF453A]/15 px-1.5 py-0.5 font-mono-code text-[10px] text-[#FFB4AF]"
                        >
                          fault: {fk}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <div className="mt-2 text-[11px] text-zinc-500">0 active faults</div>
                  )}
                </Surface>
              );
            },
          )}
        </div>
      </div>

      {/* Metric Tiles */}
      {summaryQ.isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
        </div>
      ) : summaryQ.data ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Surface className="p-5">
            <div className="text-xs font-medium text-zinc-400">Active Incidents</div>
            <div className="mt-2 text-4xl font-semibold tracking-tight text-white tabular-nums">
              {summaryQ.data.counts.active}
            </div>
            <div className="mt-1.5 text-[11px] text-zinc-500">Currently open or investigating</div>
          </Surface>

          <Surface
            highlight={summaryQ.data.counts.awaiting_approval > 0 ? "amber" : "none"}
            className="p-5"
          >
            <div className="text-xs font-medium text-zinc-400">Awaiting Approval</div>
            <div
              className={`mt-2 text-4xl font-semibold tracking-tight tabular-nums ${
                summaryQ.data.counts.awaiting_approval > 0 ? "text-[#FFD060]" : "text-white"
              }`}
            >
              {summaryQ.data.counts.awaiting_approval}
            </div>
            <div className="mt-1.5 text-[11px] text-zinc-500">Paused at human safety gate</div>
          </Surface>

          <Surface className="p-5">
            <div className="text-xs font-medium text-zinc-400">Resolved Today</div>
            <div className="mt-2 text-4xl font-semibold tracking-tight text-[#5CE17E] tabular-nums">
              {summaryQ.data.counts.resolved_today}
            </div>
            <div className="mt-1.5 text-[11px] text-zinc-500">Verified or cleared incidents</div>
          </Surface>

          <Surface className="p-5">
            <div className="text-xs font-medium text-zinc-400">Platform Health</div>
            <div className="mt-3 flex flex-wrap gap-2">
              <StatusPill value={summaryQ.data.health.api} />
              <StatusPill value={summaryQ.data.health.database} />
            </div>
            <div className="mt-2.5 text-[11px] text-zinc-500">API · Database · Detector</div>
          </Surface>
        </div>
      ) : null}

      {/* Main Workspace: Recent Incidents + 1-Click Scenario Launcher */}
      <div className="grid gap-6 lg:grid-cols-5">
        <Surface className="overflow-hidden lg:col-span-3">
          <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-4">
            <div>
              <h2 className="text-sm font-semibold text-white">Recent Incidents</h2>
              <p className="text-xs text-zinc-500">
                Inspect telemetry, historical RAG matches, and approve remediation
              </p>
            </div>
            <Link
              href="/incidents"
              className="inline-flex items-center gap-1 text-xs font-medium text-[#0A84FF] hover:text-[#409CFF]"
            >
              View all
              <ChevronRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          {summaryQ.isLoading ? (
            <div className="space-y-3 p-5">
              <Skeleton className="h-12" />
              <Skeleton className="h-12" />
              <Skeleton className="h-12" />
            </div>
          ) : !summaryQ.data || summaryQ.data.recent_incidents.length === 0 ? (
            <div className="flex flex-col items-center justify-center px-6 py-16 text-center">
              <div className="flex h-11 w-11 items-center justify-center rounded-2xl border border-white/[0.08] bg-white/[0.04] text-zinc-400">
                <Sparkles className="h-5 w-5" />
              </div>
              <p className="mt-3 text-sm font-medium text-zinc-200">All systems nominal</p>
              <p className="mt-1 max-w-xs text-xs text-zinc-500">
                Click &ldquo;Inject New Fault &amp; Test Agent&rdquo; above or pick a scenario on the right.
              </p>
            </div>
          ) : (
            <div className="divide-y divide-white/[0.06]">
              {summaryQ.data.recent_incidents.map((inc) => (
                <Link
                  key={inc.id}
                  href={`/incidents/${inc.id}`}
                  className="group flex items-center justify-between gap-4 px-5 py-3.5 transition hover:bg-white/[0.035]"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-[13.5px] font-medium text-white group-hover:text-[#64B5FF]">
                        {inc.title}
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                      <span className="font-mono-code text-zinc-400">{inc.primary_service}</span>
                      <span>·</span>
                      <span className="tabular-nums">{formatRelativeTime(inc.opened_at)}</span>
                      {inc.latest_run_status && (
                        <>
                          <span>·</span>
                          <span>Run: {inc.latest_run_status.replace(/_/g, " ")}</span>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <StatusPill value={inc.severity} showDot={false} />
                    <StatusPill value={inc.status} />
                    <ChevronRight className="h-4 w-4 text-zinc-600 transition group-hover:translate-x-0.5 group-hover:text-zinc-300" />
                  </div>
                </Link>
              ))}
            </div>
          )}
        </Surface>

        <Surface className="overflow-hidden lg:col-span-2">
          <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-4">
            <div className="flex items-center gap-2">
              <Flame className="h-4 w-4 text-[#FF9F0A]" />
              <div>
                <h2 className="text-sm font-semibold text-white">Fault Scenarios</h2>
                <p className="text-[11px] text-zinc-500">
                  Injects real fault + launches agent automatically
                </p>
              </div>
            </div>
            <Button
              variant="secondary"
              size="sm"
              disabled={resetMut.isPending}
              onClick={() => resetMut.mutate()}
            >
              <RotateCcw className="h-3 w-3" />
              Reset
            </Button>
          </div>

          <div className="divide-y divide-white/[0.06] p-2">
            {scenariosQ.isLoading ? (
              <div className="space-y-2 p-3">
                <Skeleton className="h-14" />
                <Skeleton className="h-14" />
                <Skeleton className="h-14" />
              </div>
            ) : scenariosQ.isError ? (
              <div className="p-3">
                <Callout
                  tone="warning"
                  title="Simulator unavailable"
                  message="Unable to load scenario catalogue from API."
                />
              </div>
            ) : (
              (scenariosQ.data?.scenarios || [])
                .filter((s) => !["ambiguous_overlap", "benign_anomaly"].includes(s.name))
                .map((s) => (
                  <div
                    key={s.name}
                    className="flex items-start justify-between gap-3 rounded-xl p-3 transition hover:bg-white/[0.03]"
                  >
                    <div className="min-w-0">
                      <div className="font-mono-code text-xs font-semibold text-white">
                        {s.name}
                      </div>
                      <p className="mt-0.5 text-xs leading-relaxed text-zinc-400">
                        {s.description}
                      </p>
                    </div>
                    <Button
                      variant="secondary"
                      size="sm"
                      className="shrink-0"
                      disabled={launchMut.isPending}
                      onClick={() =>
                        launchMut.mutate({
                          mode: "scenario",
                          scenario: s.name,
                          auto_investigate: true,
                        })
                      }
                    >
                      <Zap className="h-3 w-3 text-[#FF9F0A]" />
                      Inject &amp; Test
                    </Button>
                  </div>
                ))
            )}
          </div>
        </Surface>
      </div>

      {/* Custom Fault Injection Sheet */}
      <SheetDialog
        open={customOpen}
        title="Inject Custom Microservice Fault"
        subtitle="Creates a live, auto-expiring fault on your chosen service and launches the SRE agent to diagnose and solve it."
        onClose={() => setCustomOpen(false)}
      >
        <div className="space-y-4 text-sm">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">
              Target Microservice
            </label>
            <select
              value={customService}
              onChange={(e) => setCustomService(e.target.value)}
              className="w-full rounded-xl border border-white/[0.1] bg-[#0c1018] px-3.5 py-2.5 text-sm text-white focus:border-[#0A84FF] focus:outline-none"
            >
              <option value="inventory-service">inventory-service (:8103)</option>
              <option value="payments-service">payments-service (:8102)</option>
              <option value="checkout-api">checkout-api (:8101)</option>
              <option value="sim-db">sim-db (simulated PostgreSQL)</option>
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">Fault Kind</label>
            <div className="space-y-1.5">
              {FAULT_KIND_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setCustomKind(opt.id)}
                  className={`flex w-full items-center justify-between rounded-xl border px-3.5 py-2.5 text-left text-xs transition ${
                    customKind === opt.id
                      ? "border-[#0A84FF] bg-[#0A84FF]/15 text-white"
                      : "border-white/[0.08] bg-white/[0.02] text-zinc-300 hover:bg-white/[0.05]"
                  }`}
                >
                  <span className="font-medium">{opt.label}</span>
                  <Cpu className="h-3.5 w-3.5 shrink-0 opacity-60" />
                </button>
              ))}
            </div>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" onClick={() => setCustomOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={launchMut.isPending}
              onClick={() =>
                launchMut.mutate({
                  mode: "custom",
                  service: customService,
                  kind: customKind,
                  auto_investigate: true,
                })
              }
            >
              <Zap className="h-3.5 w-3.5" />
              {launchMut.isPending ? "Injecting…" : "Inject Fault & Launch Agent"}
            </Button>
          </div>
        </div>
      </SheetDialog>
    </div>
  );
}
