"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Bookmark,
  Brain,
  Check,
  ChevronDown,
  ChevronUp,
  Chrome,
  Code2,
  Copy,
  Globe,
  Loader2,
  Plug,
  RefreshCw,
  Send,
  Settings2,
  Sparkles,
  Terminal,
  Trash2,
} from "lucide-react";
import { api } from "@/lib/api";
import type { ConnectedTarget } from "@/lib/types";

const PRESETS = [
  {
    label: "example.com (Healthy Site)",
    url: "https://example.com",
    name: "example-com",
    kind: "website" as const,
  },
  {
    label: "httpbin 503 (Real Outage Test)",
    url: "https://httpbin.org/status/503",
    name: "httpbin-503-test",
    kind: "api" as const,
  },
  {
    label: "httpbin 3s Delay (Slow API Test)",
    url: "https://httpbin.org/delay/3",
    name: "httpbin-slow-api",
    kind: "api" as const,
  },
];

function StatusBadge({ status }: { status: ConnectedTarget["last_status"] }) {
  if (status === "healthy") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-[#30D158]/35 bg-[#30D158]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#5CE17E]">
        <span className="h-1.5 w-1.5 rounded-full bg-[#30D158]" />
        Healthy
      </span>
    );
  }
  if (status === "degraded") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-[#FF9F0A]/40 bg-[#FF9F0A]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#FFD60A]">
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#FF9F0A]" />
        Degraded
      </span>
    );
  }
  if (status === "down") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-[#FF453A]/45 bg-[#FF453A]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#FF6961]">
        <span className="h-1.5 w-1.5 animate-ping rounded-full bg-[#FF453A]" />
        Down / Failing
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-white/[0.06] px-2.5 py-0.5 text-[11px] font-medium text-zinc-400">
      Probing…
    </span>
  );
}

export default function ConnectAppPage() {
  const router = useRouter();
  const queryClient = useQueryClient();

  const [urlInput, setUrlInput] = useState("");
  const [nameInput, setNameInput] = useState("");
  const [kindInput, setKindInput] = useState<"website" | "api" | "webapp">("website");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [intervalSec, setIntervalSec] = useState(15);
  const [latencyThresh, setLatencyThresh] = useState(1500);
  const [expectedStatus, setExpectedStatus] = useState(200);
  const [webhookUrl, setWebhookUrl] = useState("");

  const [pluginTargetId, setPluginTargetId] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [diagnosingId, setDiagnosingId] = useState<string | null>(null);

  const targetsQ = useQuery({
    queryKey: ["connected-targets"],
    queryFn: api.listTargets,
    refetchInterval: 4000,
  });

  const targets = targetsQ.data?.targets ?? [];
  const activePluginTarget =
    targets.find((t) => t.id === pluginTargetId) ?? targets[0] ?? null;

  const eventsQ = useQuery({
    queryKey: ["target-events", activePluginTarget?.id],
    queryFn: () => api.getTargetEvents(activePluginTarget!.id),
    enabled: Boolean(activePluginTarget?.id),
    refetchInterval: 4000,
  });

  const connectMut = useMutation({
    mutationFn: (payload: {
      name?: string;
      url: string;
      kind: "website" | "api" | "webapp";
      interval_seconds: number;
      latency_threshold_ms: number;
      expected_status: number;
      webhook_url?: string;
    }) => api.connectTarget(payload),
    onSuccess: (res) => {
      setUrlInput("");
      setNameInput("");
      setWebhookUrl("");
      setPluginTargetId(res.target.id);
      setFeedback({
        kind: "ok",
        text: `Connected "${res.target.name}" and ran first live probe -> ${res.target.last_status.toUpperCase()} (HTTP ${res.target.last_http_status ?? "err"}, ${res.target.last_latency_ms ?? 0}ms).`,
      });
      void queryClient.invalidateQueries({ queryKey: ["connected-targets"] });
    },
    onError: (err: Error) => {
      setFeedback({ kind: "err", text: err.message });
    },
  });

  const probeMut = useMutation({
    mutationFn: api.probeTarget,
    onSuccess: (res) => {
      setFeedback({
        kind: "ok",
        text: `Live probe of ${res.target.name}: HTTP ${res.target.last_http_status ?? "err"} in ${res.target.last_latency_ms ?? 0}ms.`,
      });
      void queryClient.invalidateQueries({ queryKey: ["connected-targets"] });
      void queryClient.invalidateQueries({ queryKey: ["target-events", res.target.id] });
    },
    onError: (err: Error) => setFeedback({ kind: "err", text: err.message }),
  });

  const diagnoseMut = useMutation({
    mutationFn: async (id: string) => {
      setDiagnosingId(id);
      return api.diagnoseTarget(id);
    },
    onSuccess: (res) => {
      setDiagnosingId(null);
      router.push(`/incidents/${res.incident_id}`);
    },
    onError: (err: Error) => {
      setDiagnosingId(null);
      setFeedback({ kind: "err", text: err.message });
    },
  });

  const deleteMut = useMutation({
    mutationFn: api.deleteTarget,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["connected-targets"] });
    },
  });

  const testEventMut = useMutation({
    mutationFn: (ingestKey: string) =>
      api.sendTestTargetEvent(ingestKey, {
        event_type: "fetch_error",
        level: "error",
        message: "502 Bad Gateway calling POST /api/checkout from browser client (1842ms)",
        url: activePluginTarget?.url,
      }),
    onSuccess: () => {
      setFeedback({
        kind: "ok",
        text: "Simulated browser error ingested! Click 'Run AI Diagnosis' to see the AI correlate HTTP probes + browser error.",
      });
      void queryClient.invalidateQueries({ queryKey: ["connected-targets"] });
      void queryClient.invalidateQueries({ queryKey: ["target-events", activePluginTarget?.id] });
    },
  });

  const copyText = async (label: string, value: string) => {
    await navigator.clipboard.writeText(value);
    setCopiedKey(label);
    window.setTimeout(() => setCopiedKey(null), 1800);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!urlInput.trim()) return;
    connectMut.mutate({
      name: nameInput.trim() || undefined,
      url: urlInput.trim(),
      kind: kindInput,
      interval_seconds: intervalSec,
      latency_threshold_ms: latencyThresh,
      expected_status: expectedStatus,
      webhook_url: webhookUrl.trim() || undefined,
    });
  };

  return (
    <div className="space-y-7">
      {/* Apple-HIG Hero */}
      <div>
        <div className="inline-flex items-center gap-2 rounded-full border border-[#30D158]/30 bg-[#30D158]/10 px-3 py-1 text-[11px] font-medium text-[#5CE17E]">
          <Plug className="h-3.5 w-3.5" />
          Plug-and-Play SRE Plugin · Zero Config
        </div>
        <h1 className="mt-2.5 text-[28px] font-semibold tracking-tight text-white">
          Connect Any Live Website or WebApp
        </h1>
        <p className="mt-1 max-w-2xl text-[13.5px] text-zinc-400">
          Paste any live URL to start real-time health &amp; latency monitoring immediately, or drop our 1-line{" "}
          <span className="font-mono-code text-zinc-200">&lt;script&gt;</span> tag into any web app so the Autonomous SRE Agent diagnoses real user errors &amp; outages automatically.
        </p>
      </div>

      {/* 1-Step Spotlight Quick Connect Card */}
      <form
        onSubmit={handleSubmit}
        className="rounded-3xl border border-white/[0.1] bg-[#0e121a]/90 p-6 shadow-[0_16px_48px_rgba(0,0,0,0.45)] backdrop-blur-2xl"
      >
        <div className="grid grid-cols-1 gap-3 md:grid-cols-[1fr_200px_140px_auto]">
          <div className="relative">
            <Globe className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-zinc-400" />
            <input
              type="text"
              required
              value={urlInput}
              onChange={(e) => setUrlInput(e.target.value)}
              placeholder="Paste any URL (e.g. https://your-site.com or http://localhost:3001)"
              className="w-full rounded-2xl border border-white/[0.12] bg-black/45 py-3 pr-4 pl-10 text-sm text-white placeholder-zinc-500 focus:border-[#0A84FF] focus:outline-none"
            />
          </div>

          <input
            type="text"
            value={nameInput}
            onChange={(e) => setNameInput(e.target.value)}
            placeholder="Friendly name (optional)"
            className="rounded-2xl border border-white/[0.12] bg-black/45 px-4 py-3 text-sm text-white placeholder-zinc-500 focus:border-[#0A84FF] focus:outline-none"
          />

          <select
            value={kindInput}
            onChange={(e) => setKindInput(e.target.value as "website" | "api" | "webapp")}
            className="rounded-2xl border border-white/[0.12] bg-black/60 px-3 py-3 text-sm text-white focus:border-[#0A84FF] focus:outline-none"
          >
            <option value="website">Website</option>
            <option value="webapp">WebApp (+SDK)</option>
            <option value="api">REST / API</option>
          </select>

          <button
            type="submit"
            disabled={connectMut.isPending}
            className="inline-flex items-center justify-center gap-2 rounded-2xl bg-[#0A84FF] px-5 py-3 text-sm font-semibold text-white shadow-[0_6px_22px_rgba(10,132,255,0.4)] transition hover:bg-[#3395ff] disabled:opacity-60"
          >
            {connectMut.isPending ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Plug className="h-4 w-4" />
            )}
            {connectMut.isPending ? "Probing…" : "Connect & Monitor"}
          </button>
        </div>

        {/* 1-Click Live Try-It Presets + Advanced Toggle */}
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-medium text-zinc-500">1-Click Try Live:</span>
            {PRESETS.map((p) => (
              <button
                key={p.url}
                type="button"
                disabled={connectMut.isPending}
                onClick={() =>
                  connectMut.mutate({
                    name: p.name,
                    url: p.url,
                    kind: p.kind,
                    interval_seconds: 15,
                    latency_threshold_ms: 1500,
                    expected_status: 200,
                  })
                }
                className="rounded-full border border-white/[0.1] bg-white/[0.04] px-3 py-1 text-[11.5px] font-medium text-zinc-300 transition hover:border-[#0A84FF]/50 hover:bg-[#0A84FF]/10 hover:text-white"
              >
                + {p.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setShowAdvanced((s) => !s)}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-400 hover:text-white"
          >
            <Settings2 className="h-3.5 w-3.5" />
            Thresholds &amp; Webhook
            {showAdvanced ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
          </button>
        </div>

        {showAdvanced && (
          <div className="mt-4 grid grid-cols-1 gap-3 border-t border-white/[0.08] pt-4 sm:grid-cols-4">
            <label className="text-xs text-zinc-400">
              Probe Interval (sec)
              <input
                type="number"
                min={5}
                max={300}
                value={intervalSec}
                onChange={(e) => setIntervalSec(Number(e.target.value) || 15)}
                className="mt-1 w-full rounded-xl border border-white/[0.1] bg-black/45 px-3 py-2 font-mono-code text-xs text-white"
              />
            </label>
            <label className="text-xs text-zinc-400">
              Latency SLO (ms)
              <input
                type="number"
                min={100}
                max={30000}
                value={latencyThresh}
                onChange={(e) => setLatencyThresh(Number(e.target.value) || 1500)}
                className="mt-1 w-full rounded-xl border border-white/[0.1] bg-black/45 px-3 py-2 font-mono-code text-xs text-white"
              />
            </label>
            <label className="text-xs text-zinc-400">
              Expected HTTP Status
              <input
                type="number"
                min={100}
                max={599}
                value={expectedStatus}
                onChange={(e) => setExpectedStatus(Number(e.target.value) || 200)}
                className="mt-1 w-full rounded-xl border border-white/[0.1] bg-black/45 px-3 py-2 font-mono-code text-xs text-white"
              />
            </label>
            <label className="text-xs text-zinc-400">
              Remediation Webhook (optional)
              <input
                type="text"
                value={webhookUrl}
                onChange={(e) => setWebhookUrl(e.target.value)}
                placeholder="https://api.vercel.com/v1/..."
                className="mt-1 w-full rounded-xl border border-white/[0.1] bg-black/45 px-3 py-2 text-xs text-white placeholder-zinc-600"
              />
            </label>
          </div>
        )}
      </form>

      {feedback && (
        <div
          className={`flex items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-xs ${
            feedback.kind === "err"
              ? "border-[#FF453A]/40 bg-[#FF453A]/10 text-[#FF6961]"
              : "border-[#30D158]/40 bg-[#30D158]/10 text-[#5CE17E]"
          }`}
        >
          <span>{feedback.text}</span>
          <button type="button" onClick={() => setFeedback(null)} className="text-zinc-400 hover:text-white">
            Dismiss
          </button>
        </div>
      )}

      {/* Connected Targets Grid */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-[15px] font-semibold text-white">
            Connected Websites &amp; WebApps ({targets.length})
          </h2>
          <span className="text-xs text-zinc-500">Auto-probes continuously every 15s</span>
        </div>

        {targets.length === 0 ? (
          <div className="rounded-3xl border border-dashed border-white/[0.1] bg-[#0e121a]/60 p-10 text-center">
            <Globe className="mx-auto h-7 w-7 text-zinc-500" />
            <p className="mt-2 text-sm font-medium text-zinc-300">No live websites connected yet</p>
            <p className="mt-1 text-xs text-zinc-500">
              Paste your website URL above or click any 1-Click Try Live preset to watch the AI probe and diagnose a real site.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {targets.map((tgt) => {
              const isSelected = activePluginTarget?.id === tgt.id;
              const maxLat = Math.max(
                200,
                ...tgt.sparkline.map((s) => s.latency_ms),
              );
              return (
                <div
                  key={tgt.id}
                  className={`rounded-3xl border p-5 transition ${
                    tgt.last_status === "down"
                      ? "border-[#FF453A]/45 bg-[#FF453A]/[0.06]"
                      : isSelected
                        ? "border-[#0A84FF]/55 bg-[#0e121a]/95"
                        : "border-white/[0.08] bg-[#0e121a]/80"
                  }`}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="truncate text-[15px] font-semibold text-white">{tgt.name}</h3>
                        <StatusBadge status={tgt.last_status} />
                        <span className="rounded-md bg-white/[0.06] px-1.5 py-0.5 font-mono-code text-[10px] uppercase text-zinc-400">
                          {tgt.kind}
                        </span>
                      </div>
                      <p className="mt-1 truncate font-mono-code text-xs text-zinc-400">{tgt.url}</p>
                    </div>

                    <button
                      type="button"
                      onClick={() => deleteMut.mutate(tgt.id)}
                      aria-label={`Remove ${tgt.name}`}
                      className="rounded-xl p-1.5 text-zinc-500 transition hover:bg-white/[0.08] hover:text-[#FF6961]"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>

                  {/* Live Metrics Row */}
                  <div className="mt-4 grid grid-cols-4 gap-2 rounded-2xl bg-black/35 p-3 font-mono-code text-xs tabular-nums">
                    <div>
                      <div className="text-[10px] uppercase text-zinc-500">HTTP</div>
                      <div
                        className={`mt-0.5 font-semibold ${
                          tgt.last_http_status && tgt.last_http_status >= 400
                            ? "text-[#FF6961]"
                            : "text-white"
                        }`}
                      >
                        {tgt.last_http_status ?? "ERR"}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase text-zinc-500">Latency</div>
                      <div className="mt-0.5 font-semibold text-white">
                        {tgt.last_latency_ms !== null ? `${Math.round(tgt.last_latency_ms)}ms` : "—"}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase text-zinc-500">Uptime</div>
                      <div className="mt-0.5 font-semibold text-[#5CE17E]">
                        {tgt.uptime_pct !== null ? `${tgt.uptime_pct}%` : "—"}
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] uppercase text-zinc-500">SDK Events</div>
                      <div className="mt-0.5 font-semibold text-[#64D2FF]">{tgt.event_count}</div>
                    </div>
                  </div>

                  {/* Mini Probe Sparkline Bars */}
                  {tgt.sparkline.length > 0 && (
                    <div className="mt-3 flex h-8 items-end gap-1 rounded-xl bg-black/25 px-2.5 py-1.5">
                      {tgt.sparkline.map((pt, i) => {
                        const hPct = Math.max(18, Math.round((pt.latency_ms / maxLat) * 100));
                        return (
                          <div
                            key={i}
                            title={`HTTP ${pt.http_status ?? "ERR"} · ${pt.latency_ms}ms`}
                            className={`flex-1 rounded-sm ${
                              !pt.ok
                                ? "bg-[#FF453A]"
                                : pt.latency_ms > tgt.latency_threshold_ms
                                  ? "bg-[#FF9F0A]"
                                  : "bg-[#30D158]/80"
                            }`}
                            style={{ height: `${hPct}%` }}
                          />
                        );
                      })}
                    </div>
                  )}

                  {tgt.last_error && (
                    <p className="mt-2.5 truncate rounded-xl bg-[#FF453A]/10 px-3 py-1.5 font-mono-code text-[11px] text-[#FF6961]">
                      {tgt.last_error}
                    </p>
                  )}

                  {/* Card Actions */}
                  <div className="mt-4 flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => probeMut.mutate(tgt.id)}
                      disabled={probeMut.isPending}
                      className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-white/[0.06] px-3.5 py-1.5 text-xs font-medium text-white transition hover:bg-white/[0.12]"
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      Probe Now
                    </button>

                    <button
                      type="button"
                      onClick={() => diagnoseMut.mutate(tgt.id)}
                      disabled={diagnosingId === tgt.id}
                      className="inline-flex items-center gap-1.5 rounded-full bg-[#0A84FF] px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-[#3395ff] disabled:opacity-60"
                    >
                      {diagnosingId === tgt.id ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Brain className="h-3.5 w-3.5" />
                      )}
                      {diagnosingId === tgt.id ? "AI Analyzing…" : "Run AI Diagnosis"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setPluginTargetId(tgt.id)}
                      className={`inline-flex items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-xs font-medium transition ${
                        isSelected
                          ? "border-[#64D2FF]/50 bg-[#64D2FF]/15 text-[#64D2FF]"
                          : "border-white/[0.1] bg-white/[0.04] text-zinc-300 hover:bg-white/[0.08]"
                      }`}
                    >
                      <Code2 className="h-3.5 w-3.5" />
                      1-Line Plugin
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Chrome Extension · Live Tab Picker */}
      <section className="rounded-3xl border border-[#0A84FF]/35 bg-gradient-to-r from-[#0A84FF]/[0.12] via-[#5E5CE6]/[0.08] to-transparent p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-2xl">
            <div className="flex items-center gap-2">
              <Chrome className="h-4 w-4 text-[#64D2FF]" />
              <h2 className="text-[15px] font-semibold text-white">
                Chrome Extension · Live Tab Picker (Bypass CSP)
              </h2>
              <span className="rounded-full bg-[#30D158]/20 px-2 py-0.5 text-[10px] font-semibold text-[#5CE17E]">
                Shows All Open Tabs
              </span>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-zinc-300">
              Click the extension icon in Chrome to see every live open tab, click{" "}
              <strong className="text-white">Latch &amp; Monitor</strong> to inject directly into that tab&apos;s main world (even on CSP-protected sites), or trigger <strong className="text-white">AI Diagnose</strong>.
            </p>
            <div className="mt-2.5 flex flex-wrap items-center gap-3 text-[11.5px] text-zinc-400">
              <span>1. Open <span className="font-mono-code text-zinc-200">chrome://extensions</span></span>
              <span>·</span>
              <span>2. Enable <strong className="text-zinc-200">Developer mode</strong></span>
              <span>·</span>
              <span>3. Click <strong className="text-zinc-200">Load unpacked</strong> and select:</span>
            </div>
          </div>
          <div className="flex items-center gap-2 rounded-2xl border border-white/[0.1] bg-black/45 px-3 py-2">
            <code className="font-mono-code text-[11px] text-[#64D2FF]">
              c:\Projects\Autonomous-SRE\extensions\chrome-sre-plugin
            </code>
            <button
              type="button"
              onClick={() =>
                copyText("extpath", "c:\\Projects\\Autonomous-SRE\\extensions\\chrome-sre-plugin")
              }
              className="inline-flex items-center gap-1 rounded-lg bg-white/[0.1] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-white/[0.2]"
            >
              {copiedKey === "extpath" ? (
                <Check className="h-3 w-3 text-[#30D158]" />
              ) : (
                <Copy className="h-3 w-3" />
              )}
              {copiedKey === "extpath" ? "Copied" : "Copy Path"}
            </button>
          </div>
        </div>
      </section>

      {/* 1-Line Drop-In WebApp Plugin Panel */}
      {activePluginTarget && (
        <section className="rounded-3xl border border-white/[0.1] bg-[#0e121a]/85 p-6 backdrop-blur-xl">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-[#64D2FF]" />
                <h2 className="text-[16px] font-semibold text-white">
                  Drop-In Plugin for{" "}
                  <span className="font-mono-code text-[#64D2FF]">{activePluginTarget.name}</span>
                </h2>
              </div>
              <p className="mt-1 text-xs text-zinc-400">
                Paste this 1 line inside{" "}
                <span className="font-mono-code text-zinc-300">&lt;head&gt;</span> of any website or web app (Next.js, React, Vue, plain HTML). It automatically captures runtime JS errors, unhandled rejections, and failing/slow API fetches.
              </p>
            </div>

            <button
              type="button"
              onClick={() => testEventMut.mutate(activePluginTarget.ingest_key)}
              disabled={testEventMut.isPending}
              className="inline-flex items-center gap-1.5 rounded-full border border-[#BF5AF2]/40 bg-[#BF5AF2]/15 px-3.5 py-1.5 text-xs font-semibold text-[#DA8FFF] transition hover:bg-[#BF5AF2]/25"
            >
              <Send className="h-3.5 w-3.5" />
              Send Test Browser Error
            </button>
          </div>

          {/* 1-Click Chrome Bookmarklet for ANY live website */}
          {(() => {
            const sdkUrl = `http://127.0.0.1:8000/connect/sdk.js?key=${activePluginTarget.ingest_key}`;
            const bookmarkletCode = `javascript:(()=>{const s=document.createElement('script');s.src='${sdkUrl}';document.head.appendChild(s);})();`;
            return (
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#30D158]/30 bg-[#30D158]/[0.07] px-4 py-3">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 text-xs font-semibold text-white">
                    <Bookmark className="h-3.5 w-3.5 text-[#5CE17E]" />
                    Zero-DevTools Workaround · Drag to Bookmarks Bar
                  </div>
                  <p className="mt-0.5 text-[11.5px] text-zinc-300">
                    Drag the green pill onto Chrome&apos;s bookmarks bar (`Ctrl+Shift+B`), visit any live website online (e.g. `example.com`), and click it once to attach.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <a
                    ref={(el) => {
                      if (el) el.setAttribute("href", bookmarkletCode);
                    }}
                    onClick={(e) => {
                      e.preventDefault();
                      setFeedback({
                        kind: "ok",
                        text: "Drag this green pill up to your Chrome bookmarks bar (Ctrl+Shift+B), then click it on any live website!",
                      });
                    }}
                    draggable
                    title="Drag me to your Chrome bookmarks bar"
                    className="cursor-grab rounded-full bg-[#30D158] px-3.5 py-1.5 text-xs font-semibold text-black shadow-[0_4px_14px_rgba(48,209,88,0.35)] transition hover:bg-[#3ee066]"
                  >
                    ⚡ Attach Autonomous SRE
                  </a>
                  <button
                    type="button"
                    onClick={() => copyText("bookmarklet", bookmarkletCode)}
                    className="inline-flex items-center gap-1 rounded-full border border-white/[0.12] bg-black/35 px-3 py-1.5 text-[11.5px] font-medium text-white hover:bg-black/55"
                  >
                    {copiedKey === "bookmarklet" ? (
                      <Check className="h-3 w-3 text-[#30D158]" />
                    ) : (
                      <Copy className="h-3 w-3" />
                    )}
                    {copiedKey === "bookmarklet" ? "Copied!" : "Copy Bookmarklet URL"}
                  </button>
                </div>
              </div>
            );
          })()}

          <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* HTML Script Tag */}
            <div className="rounded-2xl border border-white/[0.08] bg-black/45 p-4">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-zinc-200">
                  <Code2 className="h-3.5 w-3.5 text-[#64D2FF]" />
                  1-Line Browser Plugin (&lt;script&gt;)
                </span>
                <button
                  type="button"
                  onClick={() => copyText("script", activePluginTarget.script_snippet)}
                  className="inline-flex items-center gap-1 rounded-lg bg-white/[0.08] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-white/[0.15]"
                >
                  {copiedKey === "script" ? (
                    <Check className="h-3 w-3 text-[#30D158]" />
                  ) : (
                    <Copy className="h-3 w-3" />
                  )}
                  {copiedKey === "script" ? "Copied" : "Copy"}
                </button>
              </div>
              <pre className="mt-2.5 overflow-x-auto font-mono-code text-[11.5px] leading-relaxed text-[#64D2FF]">
                {activePluginTarget.script_snippet}
              </pre>
            </div>

            {/* Backend Webhook Ingest Snippet */}
            <div className="rounded-2xl border border-white/[0.08] bg-black/45 p-4">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-zinc-200">
                  <Terminal className="h-3.5 w-3.5 text-[#BF5AF2]" />
                  Backend / Server Error Webhook
                </span>
                <button
                  type="button"
                  onClick={() =>
                    copyText(
                      "curl",
                      `curl -X POST "${activePluginTarget.ingest_url}" -H "Content-Type: application/json" -d '{"source":"webhook","level":"error","event_type":"server_exception","message":"DB timeout in /checkout"}'`,
                    )
                  }
                  className="inline-flex items-center gap-1 rounded-lg bg-white/[0.08] px-2.5 py-1 text-[11px] font-medium text-white hover:bg-white/[0.15]"
                >
                  {copiedKey === "curl" ? (
                    <Check className="h-3 w-3 text-[#30D158]" />
                  ) : (
                    <Copy className="h-3 w-3" />
                  )}
                  {copiedKey === "curl" ? "Copied" : "Copy curl"}
                </button>
              </div>
              <pre className="mt-2.5 overflow-x-auto font-mono-code text-[11px] leading-relaxed text-zinc-300">
                {`POST ${activePluginTarget.ingest_url}\n{"source":"webhook","level":"error","event_type":"server_exception","message":"..."}`}
              </pre>
            </div>
          </div>

          {/* Live Ingested SDK Events */}
          <div className="mt-4 rounded-2xl border border-white/[0.08] bg-black/40 p-4">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-white">
                <Activity className="h-3.5 w-3.5 text-[#30D158]" />
                Live SDK &amp; Webhook Events Captured ({eventsQ.data?.events.length ?? 0})
              </span>
            </div>
            <div className="mt-2.5 max-h-44 space-y-1.5 overflow-y-auto font-mono-code text-[11px]">
              {!eventsQ.data || eventsQ.data.events.length === 0 ? (
                <div className="py-4 text-center text-zinc-500">
                  No browser/app events received yet. Drop the &lt;script&gt; tag into your app or click &quot;Send Test Browser Error&quot;.
                </div>
              ) : (
                eventsQ.data.events.map((ev) => (
                  <div
                    key={ev.id}
                    className="flex items-start gap-2 rounded-lg bg-white/[0.03] px-2.5 py-1.5"
                  >
                    <span className="rounded bg-[#FF453A]/20 px-1.5 py-0.5 text-[10px] font-bold text-[#FF6961]">
                      {ev.event_type}
                    </span>
                    <span className="min-w-0 flex-1 break-words text-zinc-200">{ev.message}</span>
                    <span className="shrink-0 text-zinc-500">
                      {ev.created_at ? ev.created_at.slice(11, 19) : ""}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
