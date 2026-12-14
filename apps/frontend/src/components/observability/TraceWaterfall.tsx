"use client";

import { useMemo, useState } from "react";
import type { LiveObservabilitySnapshot, LiveTraceRecord } from "@/lib/types";
import { AlertCircle, CheckCircle2, Clock, GitBranch } from "lucide-react";

const SVC_BAR_COLOR: Record<string, string> = {
  "checkout-api": "#0A84FF",
  "payments-service": "#BF5AF2",
  "inventory-service": "#30D158",
  "catalog-search-service": "#64D2FF",
  "cart-service": "#FF9F0A",
  "shipping-service": "#FFD60A",
  "notifications-service": "#FF375F",
};

export function TraceWaterfall({
  data,
  selectedService,
}: {
  data: LiveObservabilitySnapshot;
  selectedService: string | null;
}) {
  const [filter, setFilter] = useState<"all" | "errors" | "slow">("all");
  const [pinnedTraceId, setPinnedTraceId] = useState<string | null>(null);

  const filteredTraces = useMemo(() => {
    let list = data.telemetry.traces ?? [];
    if (selectedService && selectedService !== "sim-db") {
      list = list.filter((t) =>
        t.spans.some((s) => s.service === selectedService),
      );
    }
    if (filter === "errors") {
      list = list.filter((t) => t.has_error || t.status >= 500);
    } else if (filter === "slow") {
      list = list.filter((t) => t.total_ms >= 200);
    }
    return list;
  }, [data.telemetry.traces, selectedService, filter]);

  const activeTrace: LiveTraceRecord | null = useMemo(() => {
    if (pinnedTraceId) {
      const found = (data.telemetry.traces ?? []).find(
        (t) => t.trace_id === pinnedTraceId,
      );
      if (found) return found;
    }
    return (
      filteredTraces.find((t) => t.has_error || t.total_ms >= 200) ??
      filteredTraces[0] ??
      null
    );
  }, [pinnedTraceId, data.telemetry.traces, filteredTraces]);

  const correlatedLogs = useMemo(() => {
    if (!activeTrace) return [];
    return (data.telemetry.logs ?? []).filter(
      (l) => l.trace_id === activeTrace.trace_id,
    );
  }, [activeTrace, data.telemetry.logs]);

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[340px_1fr]">
      {/* Left: Live incoming traces */}
      <div className="flex flex-col rounded-[14px] border border-white/[0.08] bg-[#111114] p-4">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <GitBranch className="h-4 w-4 text-[#64D2FF]" />
            <h3 className="text-[13.5px] font-semibold text-white">Tempo Traces</h3>
          </div>
          <span className="font-mono-code text-[11px] text-zinc-500 tabular-nums">
            {filteredTraces.length} shown
          </span>
        </div>

        <div className="mt-3 flex gap-1 rounded-xl bg-black/35 p-1">
          {(
            [
              ["all", "All"],
              ["errors", "Errors"],
              ["slow", "Slow >200ms"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setFilter(key)}
              className={`flex-1 rounded-lg px-2 py-1 text-[11.5px] font-medium transition ${
                filter === key
                  ? "bg-white/[0.12] text-white"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="mt-3 max-h-[430px] space-y-1.5 overflow-y-auto pr-1">
          {filteredTraces.length === 0 ? (
            <div className="rounded-xl border border-dashed border-white/[0.08] px-3 py-8 text-center text-xs text-zinc-500">
              No matching traces in the current buffer yet.
            </div>
          ) : (
            filteredTraces.map((tr) => {
              const selected = activeTrace?.trace_id === tr.trace_id;
              const isErr = tr.has_error || tr.status >= 500;
              const isSlow = tr.total_ms >= 500;
              return (
                <button
                  key={tr.trace_id}
                  type="button"
                  onClick={() => setPinnedTraceId(tr.trace_id)}
                  className={`w-full rounded-xl border px-3 py-2.5 text-left transition ${
                    selected
                      ? "border-[#0A84FF]/60 bg-[#0A84FF]/[0.12]"
                      : isErr
                        ? "border-[#FF453A]/25 bg-[#FF453A]/[0.05] hover:border-[#FF453A]/45"
                        : "border-white/[0.06] bg-white/[0.02] hover:border-white/[0.14]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-1.5 truncate font-mono-code text-[12px] font-medium text-white">
                      {isErr ? (
                        <AlertCircle className="h-3.5 w-3.5 shrink-0 text-[#FF453A]" />
                      ) : (
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-[#30D158]" />
                      )}
                      {tr.root_route}
                    </span>
                    <span
                      className={`rounded-md px-1.5 py-0.5 font-mono-code text-[10.5px] font-semibold tabular-nums ${
                        isErr
                          ? "bg-[#FF453A]/20 text-[#FF6961]"
                          : isSlow
                            ? "bg-[#FF9F0A]/20 text-[#FFD60A]"
                            : "bg-white/[0.07] text-zinc-200"
                      }`}
                    >
                      {tr.total_ms >= 1000
                        ? `${(tr.total_ms / 1000).toFixed(2)}s`
                        : `${Math.round(tr.total_ms)}ms`}
                    </span>
                  </div>
                  <div className="mt-1 flex items-center justify-between text-[10.5px] text-zinc-400">
                    <span className="font-mono-code">
                      {tr.trace_id.slice(0, 12)}… · {tr.span_count} spans
                    </span>
                    <span
                      className={`font-mono-code ${
                        tr.status >= 500 ? "text-[#FF6961]" : "text-[#30D158]"
                      }`}
                    >
                      HTTP {tr.status}
                    </span>
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>

      {/* Right: Span Waterfall + Correlated Logs */}
      <div className="flex flex-col gap-4 rounded-[14px] border border-white/[0.08] bg-[#111114] p-5">
        {!activeTrace ? (
          <div className="flex h-full min-h-[260px] items-center justify-center text-sm text-zinc-500">
            Waiting for live distributed traces from checkout-api…
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-white/[0.07] pb-3.5">
              <div>
                <div className="flex items-center gap-2">
                  <span
                    className={`rounded-full px-2 py-0.5 font-mono-code text-[11px] font-semibold ${
                      activeTrace.has_error || activeTrace.status >= 500
                        ? "bg-[#FF453A]/20 text-[#FF6961]"
                        : "bg-[#30D158]/20 text-[#30D158]"
                    }`}
                  >
                    HTTP {activeTrace.status}
                  </span>
                  <h3 className="font-mono-code text-[14px] font-semibold text-white">
                    {activeTrace.root_service} · {activeTrace.root_route}
                  </h3>
                </div>
                <p className="mt-1 font-mono-code text-[11px] text-zinc-500">
                  Trace ID: {activeTrace.trace_id}
                </p>
              </div>
              <div className="flex items-center gap-3 text-right">
                <div className="rounded-xl border border-white/[0.08] bg-black/30 px-3 py-1.5">
                  <div className="text-[10px] uppercase text-zinc-500">Total Duration</div>
                  <div className="flex items-center gap-1 font-mono-code text-sm font-semibold text-white tabular-nums">
                    <Clock className="h-3.5 w-3.5 text-[#64D2FF]" />
                    {activeTrace.total_ms.toFixed(1)} ms
                  </div>
                </div>
              </div>
            </div>

            {/* Gantt Waterfall */}
            <div>
              <div className="mb-2 flex items-center justify-between text-[10.5px] font-mono-code text-zinc-500">
                <span>Service &amp; Operation</span>
                <div className="flex gap-8">
                  <span>0 ms</span>
                  <span>{(activeTrace.total_ms * 0.5).toFixed(0)} ms</span>
                  <span>{activeTrace.total_ms.toFixed(0)} ms</span>
                </div>
              </div>

              <div className="space-y-2">
                {activeTrace.spans.map((sp, i) => {
                  const total = Math.max(activeTrace.total_ms, 1);
                  const leftPct = Math.min(92, (sp.offset_ms / total) * 100);
                  const widthPct = Math.max(
                    3.5,
                    Math.min(100 - leftPct, (Math.max(sp.duration_ms, 0.5) / total) * 100),
                  );
                  const isSpanErr =
                    sp.level === "ERROR" ||
                    (sp.status !== null && sp.status >= 500) ||
                    Boolean(sp.error_type);
                  const barColor = isSpanErr
                    ? "#FF453A"
                    : SVC_BAR_COLOR[sp.service] ?? "#64D2FF";

                  return (
                    <div
                      key={`${sp.span_id}-${i}`}
                      className="grid grid-cols-1 items-center gap-2 rounded-xl border border-white/[0.05] bg-black/25 px-3 py-2 sm:grid-cols-[220px_1fr]"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span
                            className="h-2 w-2 shrink-0 rounded-full"
                            style={{ backgroundColor: barColor }}
                          />
                          <span className="truncate font-mono-code text-[11.5px] font-semibold text-zinc-100">
                            {sp.service}
                          </span>
                        </div>
                        <div className="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-zinc-400">
                          <span className="truncate font-mono-code">{sp.route}</span>
                          {sp.error_type && (
                            <span className="rounded bg-[#FF453A]/20 px-1 py-0.2 text-[9.5px] font-semibold text-[#FF6961]">
                              {sp.error_type}
                            </span>
                          )}
                        </div>
                      </div>

                      <div className="relative h-6 rounded-lg bg-white/[0.04]">
                        <div
                          className="absolute top-1 bottom-1 rounded-md transition-all"
                          style={{
                            left: `${leftPct}%`,
                            width: `${widthPct}%`,
                            backgroundColor: barColor,
                            opacity: 0.9,
                          }}
                        />
                        <span className="absolute right-2 top-1/2 -translate-y-1/2 font-mono-code text-[10.5px] font-semibold text-white drop-shadow tabular-nums">
                          {sp.duration_ms.toFixed(1)} ms
                          {sp.status ? ` · ${sp.status}` : ""}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Correlated Loki Logs for this exact Trace */}
            <div className="border-t border-white/[0.07] pt-3.5">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                  Correlated Loki Logs for Trace {activeTrace.trace_id.slice(0, 10)}…
                </span>
                <span className="font-mono-code text-[10.5px] text-zinc-500">
                  {correlatedLogs.length} entries
                </span>
              </div>
              <div className="max-h-36 space-y-1 overflow-y-auto rounded-xl bg-black/40 p-2.5 font-mono-code text-[11px]">
                {correlatedLogs.length === 0 ? (
                  <div className="text-zinc-500">No log entries buffered for this trace.</div>
                ) : (
                  correlatedLogs.map((lg, idx) => (
                    <div key={idx} className="flex items-start gap-2 leading-relaxed">
                      <span
                        className={`shrink-0 rounded px-1 text-[10px] font-bold ${
                          lg.level === "ERROR"
                            ? "bg-[#FF453A]/20 text-[#FF6961]"
                            : lg.level === "WARNING"
                              ? "bg-[#FF9F0A]/20 text-[#FFD60A]"
                              : "bg-white/[0.07] text-zinc-400"
                        }`}
                      >
                        {lg.level}
                      </span>
                      <span className="shrink-0 text-[#64D2FF]">{lg.service}</span>
                      <span className="text-zinc-200">{lg.msg}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
