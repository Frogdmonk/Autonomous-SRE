"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  BookOpen,
  Brain,
  CheckCircle2,
  Chrome,
  Clock,
  Globe,
  Loader2,
  Plug,
  RefreshCw,
  Send,
  Server,
  Sparkles,
  Terminal,
  AlertTriangle,
} from "lucide-react";
import { api } from "@/lib/api";
import type { LiveTargetsObservabilitySnapshot } from "@/lib/types";

export function LiveTargetGlassBox({
  data,
  selectedTargetId,
  onSelectTargetId,
}: {
  data: LiveTargetsObservabilitySnapshot;
  selectedTargetId: string | null;
  onSelectTargetId: (id: string) => void;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [waterfallFilter, setWaterfallFilter] = useState<"all" | "errors" | "slow">("all");
  const [selectedHost, setSelectedHost] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const probeMut = useMutation({
    mutationFn: (id: string) => api.probeTarget(id),
    onSuccess: (res) => {
      setFeedback({
        kind: "ok",
        text: `Live HTTP probe completed: ${res.target.name} -> HTTP ${res.target.last_http_status ?? "ERR"} (${res.target.last_latency_ms ?? 0}ms)`,
      });
      void queryClient.invalidateQueries({ queryKey: ["live-targets-observability"] });
    },
    onError: (err: Error) => setFeedback({ kind: "err", text: err.message }),
  });

  const diagMut = useMutation({
    mutationFn: (id: string) => api.diagnoseTarget(id),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ["live-targets-observability"] });
      setFeedback({
        kind: "ok",
        text: `AI root-cause analysis finished (${res.top_hypothesis.category ?? "diagnosed"}). Updated below!`,
      });
    },
    onError: (err: Error) => setFeedback({ kind: "err", text: err.message }),
  });

  const testTrafficMut = useMutation({
    mutationFn: async (target: NonNullable<LiveTargetsObservabilitySnapshot["selected_target"]>) => {
      await api.sendTestTargetEvent(target.ingest_key, {
        event_type: "net_call",
        level: "info",
        message: `GET ${target.url} -> 200 (118ms)`,
        url: target.url,
      });
      await api.sendTestTargetEvent(target.ingest_key, {
        event_type: "fetch_error",
        level: "error",
        message: `POST api.${new URL(target.url).hostname}/v1/checkout -> 502 Bad Gateway (1640ms)`,
        url: `https://api.${new URL(target.url).hostname}/v1/checkout`,
      });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["live-targets-observability"] });
      setFeedback({
        kind: "ok",
        text: "Simulated browser network calls (200 OK + 502 Bad Gateway) streamed into Topology, Waterfall & Logs!",
      });
    },
  });

  const filteredWaterfall = useMemo(() => {
    let items = data.waterfall ?? [];
    if (selectedHost) {
      items = items.filter((w) => w.host === selectedHost);
    }
    if (waterfallFilter === "errors") {
      items = items.filter((w) => w.level === "error" || (w.status !== null && w.status >= 400) || w.status === null);
    } else if (waterfallFilter === "slow") {
      items = items.filter((w) => w.duration_ms >= 500);
    }
    return items;
  }, [data.waterfall, selectedHost, waterfallFilter]);

  if (!data.selected_target || !data.topology) {
    return (
      <div className="rounded-3xl border border-dashed border-white/[0.12] bg-[#0e121a]/80 p-12 text-center">
        <Chrome className="mx-auto h-8 w-8 text-[#64D2FF]" />
        <h2 className="mt-3 text-lg font-semibold text-white">No Live Website Latched Yet</h2>
        <p className="mx-auto mt-1.5 max-w-md text-xs leading-relaxed text-zinc-400">
          Connect any live website URL or click the Autonomous SRE Chrome Extension on any open tab so its real traffic, network calls, latency charts, and AI diagnosis appear here.
        </p>
        <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
          <Link
            href="/connect"
            className="inline-flex items-center gap-2 rounded-full bg-[#0A84FF] px-5 py-2.5 text-xs font-semibold text-white shadow-[0_6px_20px_rgba(10,132,255,0.4)] hover:bg-[#3395ff]"
          >
            <Plug className="h-3.5 w-3.5" />
            Connect a Live Website or Install Chrome Extension
          </Link>
        </div>
      </div>
    );
  }

  const sel = data.selected_target;
  const origin = data.topology.origin;
  const downstreams = data.topology.downstreams;
  const series = data.series ?? [];
  const bd = data.status_breakdown;

  // Latency chart geometry
  const width = 560;
  const height = 170;
  const padL = 44;
  const padR = 14;
  const padT = 16;
  const padB = 24;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  const thresh = sel.latency_threshold_ms || 1500;
  const maxY = Math.max(
    thresh * 1.15,
    250,
    ...series.map((s) => s.latency_ms * 1.15),
  );
  const xAt = (i: number) =>
    series.length <= 1 ? padL + plotW : padL + (i / (series.length - 1)) * plotW;
  const yAt = (v: number) => padT + plotH - (Math.min(v, maxY) / maxY) * plotH;

  const linePath = series
    .map((pt, i) => `${i === 0 ? "M" : "L"} ${xAt(i).toFixed(1)} ${yAt(pt.latency_ms).toFixed(1)}`)
    .join(" ");
  const areaPath =
    series.length > 0
      ? `${linePath} L ${xAt(series.length - 1).toFixed(1)} ${(padT + plotH).toFixed(1)} L ${xAt(0).toFixed(1)} ${(padT + plotH).toFixed(1)} Z`
      : "";

  const agent = data.agent;

  return (
    <div className="space-y-6">
      {/* Live Latched Site Switcher + Quick Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/[0.09] bg-[#0e121a]/85 p-3.5 backdrop-blur-xl">
        <div className="flex flex-wrap items-center gap-2">
          <span className="px-2 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
            Latched Sites
          </span>
          {data.targets.map((t) => {
            const active = (selectedTargetId ?? sel.id) === t.id;
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => {
                  setSelectedHost(null);
                  onSelectTargetId(t.id);
                }}
                className={`inline-flex items-center gap-2 rounded-full border px-3.5 py-1.5 text-xs font-medium transition ${
                  active
                    ? "border-[#0A84FF]/60 bg-[#0A84FF]/20 text-white"
                    : "border-white/[0.08] bg-white/[0.03] text-zinc-300 hover:bg-white/[0.08]"
                }`}
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    t.last_status === "down"
                      ? "bg-[#FF453A]"
                      : t.last_status === "degraded"
                        ? "bg-[#FF9F0A]"
                        : "bg-[#30D158]"
                  }`}
                />
                <span className="font-mono-code">{t.name}</span>
                {t.last_latency_ms !== null && (
                  <span className="font-mono-code text-[10.5px] text-zinc-400 tabular-nums">
                    {Math.round(t.last_latency_ms)}ms
                  </span>
                )}
              </button>
            );
          })}
          <Link
            href="/connect"
            className="inline-flex items-center gap-1 rounded-full border border-dashed border-white/[0.15] px-3 py-1.5 text-[11.5px] text-zinc-400 hover:border-[#0A84FF] hover:text-white"
          >
            + Add Website
          </Link>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => probeMut.mutate(sel.id)}
            disabled={probeMut.isPending}
            className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-white/[0.05] px-3.5 py-1.5 text-xs font-medium text-white hover:bg-white/[0.1]"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${probeMut.isPending ? "animate-spin" : ""}`} />
            Probe Now
          </button>

          <button
            type="button"
            onClick={() => testTrafficMut.mutate(sel)}
            disabled={testTrafficMut.isPending}
            className="inline-flex items-center gap-1.5 rounded-full border border-[#BF5AF2]/40 bg-[#BF5AF2]/15 px-3.5 py-1.5 text-xs font-medium text-[#DA8FFF] hover:bg-[#BF5AF2]/25"
          >
            <Send className="h-3.5 w-3.5" />
            Test Live Call Event
          </button>

          <button
            type="button"
            onClick={() => diagMut.mutate(sel.id)}
            disabled={diagMut.isPending}
            className="inline-flex items-center gap-1.5 rounded-full bg-[#0A84FF] px-4 py-1.5 text-xs font-semibold text-white shadow-[0_4px_16px_rgba(10,132,255,0.35)] hover:bg-[#3395ff] disabled:opacity-60"
          >
            {diagMut.isPending ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Brain className="h-3.5 w-3.5" />
            )}
            {diagMut.isPending ? "Analyzing Site…" : "Run AI Diagnosis"}
          </button>
        </div>
      </div>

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

      {/* 1. LIVE WEBSITE CALL TOPOLOGY */}
      <section className="rounded-3xl border border-white/[0.09] bg-[#0e121a]/85 p-5 backdrop-blur-xl">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-[15px] font-semibold text-white">
              Live Call Topology — {origin.name}
            </h2>
            <p className="mt-0.5 font-mono-code text-[11px] text-zinc-400">
              {origin.url} · Click any downstream host to filter network waterfall
            </p>
          </div>
          {selectedHost && (
            <button
              type="button"
              onClick={() => setSelectedHost(null)}
              className="text-xs font-medium text-[#0A84FF] hover:underline"
            >
              Clear host filter ({selectedHost})
            </button>
          )}
        </div>

        <div className="mt-4 grid grid-cols-1 items-center gap-4 lg:grid-cols-[260px_48px_1fr]">
          {/* Origin Browser / Website Node */}
          <div
            className={`rounded-2xl border p-4 ${
              origin.status === "down"
                ? "border-[#FF453A]/55 bg-[#FF453A]/[0.1]"
                : origin.status === "degraded"
                  ? "border-[#FF9F0A]/50 bg-[#FF9F0A]/[0.08]"
                  : "border-[#30D158]/35 bg-[#30D158]/[0.06]"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-white">
                <Globe className="h-4 w-4 text-[#64D2FF]" />
                Latched Website Tab
              </span>
              <span className="rounded-full bg-black/35 px-2 py-0.5 font-mono-code text-[10px] text-zinc-200">
                HTTP {origin.http_status ?? "ERR"}
              </span>
            </div>
            <div className="mt-1 truncate font-mono-code text-[13px] font-semibold text-white">
              {origin.host}
            </div>
            <div className="mt-3 grid grid-cols-3 gap-1.5 rounded-xl bg-black/35 p-2 font-mono-code text-[11px] tabular-nums">
              <div>
                <div className="text-[9px] uppercase text-zinc-500">Uptime</div>
                <div className="font-semibold text-[#5CE17E]">
                  {origin.uptime_pct !== null ? `${origin.uptime_pct}%` : "—"}
                </div>
              </div>
              <div>
                <div className="text-[9px] uppercase text-zinc-500">Calls</div>
                <div className="font-semibold text-white">{origin.total_calls}</div>
              </div>
              <div>
                <div className="text-[9px] uppercase text-zinc-500">Errors</div>
                <div
                  className={`font-semibold ${
                    origin.error_calls > 0 ? "text-[#FF6961]" : "text-zinc-300"
                  }`}
                >
                  {origin.error_calls}
                </div>
              </div>
            </div>
          </div>

          {/* Animated Flow Arrow */}
          <div className="hidden items-center justify-center lg:flex">
            <svg width="48" height="24" viewBox="0 0 48 24">
              <line
                x1="0"
                y1="12"
                x2="40"
                y2="12"
                stroke={origin.error_calls > 0 ? "#FF9F0A" : "#30D158"}
                strokeWidth="2"
                strokeDasharray="4 4"
              >
                <animate attributeName="stroke-dashoffset" from="16" to="0" dur="1s" repeatCount="indefinite" />
              </line>
              <polygon
                points="38,7 48,12 38,17"
                fill={origin.error_calls > 0 ? "#FF9F0A" : "#30D158"}
              />
            </svg>
          </div>

          {/* Downstream Hosts Called by This Website */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {downstreams.map((ds) => {
              const hasErr = ds.errors > 0 || ds.error_rate_pct > 0;
              const selected = selectedHost === ds.host;
              return (
                <button
                  key={ds.host}
                  type="button"
                  onClick={() => setSelectedHost(selected ? null : ds.host)}
                  className={`rounded-2xl border p-3.5 text-left transition ${
                    hasErr
                      ? "border-[#FF453A]/45 bg-[#FF453A]/[0.08] hover:border-[#FF453A]"
                      : "border-white/[0.09] bg-black/30 hover:border-[#0A84FF]/50"
                  } ${selected ? "ring-2 ring-[#0A84FF]" : ""}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-mono-code text-xs font-semibold text-white">
                      {ds.host}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 font-mono-code text-[10px] font-semibold ${
                        hasErr
                          ? "bg-[#FF453A]/20 text-[#FF6961]"
                          : "bg-[#30D158]/20 text-[#5CE17E]"
                      }`}
                    >
                      {ds.errors} err
                    </span>
                  </div>
                  <div className="mt-1 truncate font-mono-code text-[10.5px] text-zinc-400">
                    {ds.sample_paths.join(" · ") || "/"}
                  </div>
                  <div className="mt-2.5 flex items-center justify-between font-mono-code text-[11px] text-zinc-300 tabular-nums">
                    <span>{ds.calls} calls</span>
                    <span>avg {ds.avg_ms}ms</span>
                    <span>p95 {ds.p95_ms}ms</span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      </section>

      {/* 2. LIVE LATENCY CHART + HTTP STATUS BREAKDOWN */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.5fr_1fr]">
        <div className="rounded-2xl border border-white/[0.08] bg-[#0e121a]/80 p-5">
          <div className="flex items-center justify-between">
            <div>
              <h3 className="text-[14px] font-semibold text-white">
                Real Response Latency — {sel.name}
              </h3>
              <p className="text-[11px] text-zinc-400">
                Measured live across HTTP probes &amp; browser fetch/XHR calls (SLO &lt; {thresh}ms)
              </p>
            </div>
            <span className="font-mono-code text-sm font-bold text-[#64D2FF] tabular-nums">
              {sel.last_latency_ms !== null ? `${Math.round(sel.last_latency_ms)} ms` : "—"}
            </span>
          </div>

          <div className="mt-3">
            {series.length === 0 ? (
              <div className="flex h-[170px] items-center justify-center text-xs text-zinc-500">
                Waiting for first probe or browser network call…
              </div>
            ) : (
              <svg viewBox={`0 0 ${width} ${height}`} className="h-[170px] w-full">
                {[0, maxY * 0.5, maxY].map((t, i) => (
                  <g key={i}>
                    <line
                      x1={padL}
                      y1={yAt(t)}
                      x2={width - padR}
                      y2={yAt(t)}
                      stroke="rgba(255,255,255,0.06)"
                    />
                    <text x={padL - 6} y={yAt(t) + 3} textAnchor="end" className="fill-zinc-500 text-[9.5px] font-mono-code">
                      {Math.round(t)}
                    </text>
                  </g>
                ))}
                <line
                  x1={padL}
                  y1={yAt(thresh)}
                  x2={width - padR}
                  y2={yAt(thresh)}
                  stroke="#FF453A"
                  strokeOpacity="0.6"
                  strokeDasharray="4 4"
                />
                <path d={areaPath} fill="rgba(10, 132, 255, 0.16)" />
                <path d={linePath} fill="none" stroke="#0A84FF" strokeWidth="2.2" />
                {series.map((pt, i) => (
                  <circle
                    key={i}
                    cx={xAt(i)}
                    cy={yAt(pt.latency_ms)}
                    r={pt.ok ? 2.6 : 4}
                    fill={pt.ok ? "#30D158" : "#FF453A"}
                  />
                ))}
              </svg>
            )}
          </div>
        </div>

        <div className="rounded-2xl border border-white/[0.08] bg-[#0e121a]/80 p-5">
          <div className="flex items-center gap-2">
            <Activity className="h-4 w-4 text-[#FF9F0A]" />
            <h3 className="text-[14px] font-semibold text-white">Live Call Health Breakdown</h3>
          </div>
          <p className="mt-0.5 text-[11px] text-zinc-400">
            Status distribution captured from {sel.name}
          </p>

          <div className="mt-4 grid grid-cols-2 gap-3 font-mono-code tabular-nums">
            <div className="rounded-2xl border border-[#30D158]/25 bg-[#30D158]/[0.06] p-3">
              <div className="text-[10px] uppercase text-zinc-400">2xx / 3xx OK</div>
              <div className="mt-1 text-2xl font-bold text-[#5CE17E]">{bd.ok_2xx}</div>
            </div>
            <div className="rounded-2xl border border-[#FF9F0A]/25 bg-[#FF9F0A]/[0.06] p-3">
              <div className="text-[10px] uppercase text-zinc-400">4xx Client Err</div>
              <div className="mt-1 text-2xl font-bold text-[#FFD60A]">{bd.err_4xx}</div>
            </div>
            <div className="rounded-2xl border border-[#FF453A]/30 bg-[#FF453A]/[0.08] p-3">
              <div className="text-[10px] uppercase text-zinc-400">5xx / Net Fail</div>
              <div className="mt-1 text-2xl font-bold text-[#FF6961]">{bd.err_5xx}</div>
            </div>
            <div className="rounded-2xl border border-[#BF5AF2]/30 bg-[#BF5AF2]/[0.08] p-3">
              <div className="text-[10px] uppercase text-zinc-400">JS Exceptions</div>
              <div className="mt-1 text-2xl font-bold text-[#DA8FFF]">{bd.js_errors}</div>
            </div>
          </div>
        </div>
      </div>

      {/* 3. LIVE WATERFALL + LOKI LOGS */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Live Network Call Waterfall */}
        <div className="rounded-2xl border border-white/[0.08] bg-[#0e121a]/80 p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-[14px] font-semibold text-white">Live Network Call Waterfall</h3>
              <p className="text-[11px] text-zinc-400">Every HTTP probe, fetch(), and XHR call made by {sel.name}</p>
            </div>
            <div className="flex gap-1 rounded-xl bg-black/35 p-0.5 text-[11px]">
              {(["all", "errors", "slow"] as const).map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() => setWaterfallFilter(f)}
                  className={`rounded-lg px-2.5 py-1 font-medium capitalize ${
                    waterfallFilter === f ? "bg-white/[0.14] text-white" : "text-zinc-400"
                  }`}
                >
                  {f}
                </button>
              ))}
            </div>
          </div>

          <div className="mt-3 max-h-[320px] space-y-2 overflow-y-auto pr-1">
            {filteredWaterfall.length === 0 ? (
              <div className="rounded-xl border border-dashed border-white/[0.08] p-6 text-center text-xs text-zinc-500">
                No network calls matching this filter yet.
              </div>
            ) : (
              filteredWaterfall.map((w) => {
                const maxBar = Math.max(1000, ...filteredWaterfall.map((x) => x.duration_ms));
                const pct = Math.max(6, Math.min(100, (w.duration_ms / maxBar) * 100));
                const isErr = w.level === "error" || !w.status || w.status >= 400;
                return (
                  <div
                    key={w.id}
                    className="rounded-xl border border-white/[0.06] bg-black/30 px-3 py-2"
                  >
                    <div className="flex items-center justify-between gap-2 font-mono-code text-[11.5px]">
                      <span className="truncate text-white">
                        <span className="text-[#64D2FF]">{w.method}</span> {w.host}
                        <span className="text-zinc-400">{w.path}</span>
                      </span>
                      <span
                        className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold tabular-nums ${
                          isErr ? "bg-[#FF453A]/20 text-[#FF6961]" : "bg-[#30D158]/20 text-[#5CE17E]"
                        }`}
                      >
                        {w.status ?? "ERR"} · {w.duration_ms}ms
                      </span>
                    </div>
                    <div className="mt-1.5 h-1.5 w-full rounded-full bg-white/[0.05]">
                      <div
                        className="h-full rounded-full"
                        style={{
                          width: `${pct}%`,
                          backgroundColor: isErr ? "#FF453A" : w.duration_ms > 500 ? "#FF9F0A" : "#30D158",
                        }}
                      />
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* Live Browser & Origin Logs */}
        <div className="rounded-2xl border border-white/[0.08] bg-[#0e121a]/80 p-5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Terminal className="h-4 w-4 text-[#BF5AF2]" />
              <h3 className="text-[14px] font-semibold text-white">
                Live Website Event &amp; Error Stream
              </h3>
            </div>
            <span className="font-mono-code text-[11px] text-zinc-500">{data.logs.length} lines</span>
          </div>

          <div className="mt-3 max-h-[320px] space-y-1.5 overflow-y-auto rounded-xl bg-black/45 p-3 font-mono-code text-[11px]">
            {data.logs.length === 0 ? (
              <div className="py-8 text-center text-zinc-500">No browser errors or probe warnings captured yet.</div>
            ) : (
              data.logs.map((lg) => (
                <div key={lg.id} className="flex items-start gap-2 border-b border-white/[0.04] pb-1.5 last:border-0">
                  <span
                    className={`shrink-0 rounded px-1 text-[9.5px] font-bold ${
                      lg.level === "ERROR" || lg.level === "CRITICAL"
                        ? "bg-[#FF453A]/20 text-[#FF6961]"
                        : lg.level === "WARNING"
                          ? "bg-[#FF9F0A]/20 text-[#FFD60A]"
                          : "bg-white/[0.08] text-zinc-300"
                    }`}
                  >
                    {lg.event_type}
                  </span>
                  <span className="min-w-0 flex-1 break-words text-zinc-200">{lg.message}</span>
                  <span className="shrink-0 text-zinc-600 tabular-nums">
                    {lg.ts ? lg.ts.slice(11, 19) : ""}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      </div>

      {/* 4. AGENTIC AI DIAGNOSIS FOR THIS LATCHED WEBSITE */}
      <section className="rounded-3xl border border-white/[0.08] bg-[#0e121a]/85 p-5 backdrop-blur-xl">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <Brain className="h-4 w-4 text-[#0A84FF]" />
              <h3 className="text-[15px] font-semibold text-white">
                Agentic AI Root-Cause Brain — {sel.name}
              </h3>
              {agent.llm_telemetry && agent.llm_telemetry.total_tokens > 0 && (
                <span className="rounded-full border border-white/[0.1] bg-black/35 px-2.5 py-0.5 font-mono-code text-[10.5px] text-[#64D2FF] tabular-nums">
                  {agent.llm_telemetry.total_tokens.toLocaleString()} tok ·{" "}
                  {agent.llm_telemetry.models_used.join(", ")}
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-zinc-400">
              {agent.active_run
                ? `Latest AI analysis run (${agent.active_run.run_status}) from live probe metrics & browser events.`
                : "No AI diagnosis run yet for this website. Click 'Run AI Diagnosis' above to analyze its live telemetry."}
            </p>
          </div>
          {agent.active_run && (
            <button
              type="button"
              onClick={() => router.push(`/incidents/${agent.active_run!.incident_id}`)}
              className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.12] bg-white/[0.06] px-3.5 py-1.5 text-xs font-medium text-white hover:bg-white/[0.12]"
            >
              Open Full Postmortem &amp; Incident
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {agent.active_run && (
          <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-3">
            {/* Evidence Collected */}
            <div className="rounded-2xl border border-white/[0.07] bg-black/30 p-3.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
                <Server className="h-3.5 w-3.5 text-[#FF9F0A]" />
                Real Evidence Collected ({agent.evidence.length})
              </div>
              <div className="mt-2.5 max-h-56 space-y-2 overflow-y-auto pr-1">
                {agent.evidence.map((ev) => (
                  <div key={ev.code} className="rounded-xl bg-white/[0.03] p-2.5 text-[11px]">
                    <div className="flex items-center justify-between font-mono-code text-[10px] text-[#64D2FF]">
                      <span>{ev.code}</span>
                      <span>{ev.source}</span>
                    </div>
                    <p className="mt-1 leading-snug text-zinc-300">{ev.summary}</p>
                  </div>
                ))}
              </div>
            </div>

            {/* RAG Memory */}
            <div className="rounded-2xl border border-white/[0.07] bg-black/30 p-3.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
                <BookOpen className="h-3.5 w-3.5 text-[#BF5AF2]" />
                Hybrid RAG Past Records ({agent.historical_matches.length})
              </div>
              <div className="mt-2.5 max-h-56 space-y-2 overflow-y-auto pr-1">
                {agent.historical_matches.length === 0 ? (
                  <div className="py-6 text-center text-xs text-zinc-500">
                    No prior case crossed the 0.69 cosine relevance gate (0% hallucinated match).
                  </div>
                ) : (
                  agent.historical_matches.map((m) => (
                    <div key={m.slug} className="rounded-xl border border-[#BF5AF2]/20 bg-[#BF5AF2]/[0.05] p-2.5 text-[11px]">
                      <div className="flex justify-between font-mono-code text-[10px] text-[#DA8FFF]">
                        <span>{m.slug}</span>
                        <span>{m.score.toFixed(3)}</span>
                      </div>
                      <div className="mt-1 font-semibold text-white">{m.title}</div>
                      <p className="mt-1 text-zinc-400">{m.resolution}</p>
                    </div>
                  ))
                )}
              </div>
            </div>

            {/* Ranked Hypotheses */}
            <div className="rounded-2xl border border-white/[0.07] bg-black/30 p-3.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-white">
                <Sparkles className="h-3.5 w-3.5 text-[#0A84FF]" />
                LLM Diagnosis ({agent.hypotheses.length})
              </div>
              <div className="mt-2.5 max-h-56 space-y-2 overflow-y-auto pr-1">
                {agent.hypotheses.map((h) => (
                  <div key={h.rank} className="rounded-xl border border-[#0A84FF]/30 bg-[#0A84FF]/[0.07] p-2.5 text-[11.5px]">
                    <div className="flex items-center justify-between font-mono-code text-[10.5px]">
                      <span className="text-[#64D2FF]">
                        #{h.rank} · {h.category}
                      </span>
                      <span className="font-bold text-white">{Math.round(h.confidence * 100)}%</span>
                    </div>
                    <p className="mt-1.5 leading-snug text-zinc-200">{h.statement}</p>
                    <div className="mt-1.5 flex flex-wrap gap-1 font-mono-code text-[9.5px]">
                      {h.supporting_evidence_ids.map((id) => (
                        <span key={id} className="rounded bg-[#30D158]/20 px-1.5 py-0.5 text-[#5CE17E]">
                          {id}
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
