"use client";

import type { LiveObservabilitySnapshot, TelemetryPoint } from "@/lib/types";
import { AlertTriangle, CheckCircle2, Activity } from "lucide-react";

const SERVICE_COLORS: Record<string, { stroke: string; fill: string; label: string }> = {
  "checkout-api": {
    stroke: "#0A84FF",
    fill: "rgba(10, 132, 255, 0.14)",
    label: "checkout-api",
  },
  "payments-service": {
    stroke: "#BF5AF2",
    fill: "rgba(191, 90, 242, 0.14)",
    label: "payments-service",
  },
  "inventory-service": {
    stroke: "#30D158",
    fill: "rgba(48, 209, 88, 0.14)",
    label: "inventory-service",
  },
  "catalog-search-service": {
    stroke: "#64D2FF",
    fill: "rgba(100, 210, 255, 0.12)",
    label: "catalog-search",
  },
  "cart-service": {
    stroke: "#FF9F0A",
    fill: "rgba(255, 159, 10, 0.12)",
    label: "cart-service",
  },
  "shipping-service": {
    stroke: "#FFD60A",
    fill: "rgba(255, 214, 10, 0.12)",
    label: "shipping-service",
  },
  "notifications-service": {
    stroke: "#FF375F",
    fill: "rgba(255, 55, 95, 0.12)",
    label: "notifications",
  },
};

const ALL_SERVICES = [
  "checkout-api",
  "payments-service",
  "inventory-service",
  "catalog-search-service",
  "cart-service",
  "shipping-service",
  "notifications-service",
] as const;

interface ChartProps {
  title: string;
  subtitle: string;
  unit: string;
  metricKey: keyof Pick<TelemetryPoint, "p95_ms" | "error_rate_pct" | "rps" | "cpu_pct">;
  series: Record<string, TelemetryPoint[]>;
  selectedService: string | null;
  threshold?: number;
  thresholdLabel?: string;
  minMaxY?: number;
}

function MultiSeriesChart({
  title,
  subtitle,
  unit,
  metricKey,
  series,
  selectedService,
  threshold,
  thresholdLabel,
  minMaxY = 10,
}: ChartProps) {
  const visibleServices = selectedService && selectedService !== "sim-db"
    ? ALL_SERVICES.filter((s) => s === selectedService)
    : ALL_SERVICES;

  const width = 520;
  const height = 165;
  const padL = 42;
  const padR = 12;
  const padT = 14;
  const padB = 22;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  let maxVal = Math.max(minMaxY, threshold ? threshold * 1.15 : minMaxY);
  let maxLen = 2;
  for (const svc of visibleServices) {
    const pts = series[svc] ?? [];
    if (pts.length > maxLen) maxLen = pts.length;
    for (const p of pts) {
      const v = Number(p[metricKey] ?? 0);
      if (v > maxVal) maxVal = v * 1.15;
    }
  }

  const yPos = (val: number) => padT + plotH - (Math.min(val, maxVal) / maxVal) * plotH;
  const xPos = (idx: number, total: number) =>
    total <= 1 ? padL + plotW : padL + (idx / (total - 1)) * plotW;

  const yTicks = [0, maxVal * 0.5, maxVal];

  return (
    <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.04)]">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-[13.5px] font-semibold tracking-tight text-white">{title}</h3>
          <p className="text-[11px] text-zinc-400">{subtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          {visibleServices.map((svc) => {
            const pts = series[svc] ?? [];
            const latest = pts.length > 0 ? Number(pts[pts.length - 1][metricKey] ?? 0) : 0;
            const cfg = SERVICE_COLORS[svc];
            const overThreshold = threshold !== undefined && latest >= threshold;
            return (
              <div
                key={svc}
                className="flex items-center gap-1.5 rounded-lg border border-white/[0.06] bg-white/[0.03] px-2 py-1 text-[11px]"
              >
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: cfg.stroke }}
                />
                <span className="text-zinc-400">{svc.replace("-service", "").replace("-api", "")}</span>
                <span
                  className={`font-mono-code font-semibold tabular-nums ${
                    overThreshold ? "text-[#FF453A]" : "text-white"
                  }`}
                >
                  {unit === "ms" ? Math.round(latest) : latest.toFixed(1)}
                  {unit}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      <div className="mt-3">
        <svg viewBox={`0 0 ${width} ${height}`} className="h-[165px] w-full">
          {/* Horizontal grid lines */}
          {yTicks.map((t, i) => {
            const y = yPos(t);
            return (
              <g key={i}>
                <line
                  x1={padL}
                  y1={y}
                  x2={width - padR}
                  y2={y}
                  stroke="rgba(255,255,255,0.06)"
                  strokeWidth="1"
                />
                <text
                  x={padL - 6}
                  y={y + 3.5}
                  textAnchor="end"
                  className="fill-zinc-500 text-[9.5px] font-mono-code"
                >
                  {unit === "ms" ? Math.round(t) : t.toFixed(0)}
                </text>
              </g>
            );
          })}

          {/* Alert threshold dashed line */}
          {threshold !== undefined && threshold <= maxVal && (
            <g>
              <line
                x1={padL}
                y1={yPos(threshold)}
                x2={width - padR}
                y2={yPos(threshold)}
                stroke="#FF453A"
                strokeOpacity="0.65"
                strokeWidth="1.2"
                strokeDasharray="4 4"
              />
              {thresholdLabel && (
                <text
                  x={width - padR - 4}
                  y={yPos(threshold) - 4}
                  textAnchor="end"
                  className="fill-[#FF6961] text-[9px] font-medium"
                >
                  {thresholdLabel}
                </text>
              )}
            </g>
          )}

          {/* Series paths */}
          {visibleServices.map((svc) => {
            const pts = series[svc] ?? [];
            if (pts.length === 0) return null;
            const cfg = SERVICE_COLORS[svc];
            const coords = pts.map((p, idx) => ({
              x: xPos(idx, pts.length),
              y: yPos(Number(p[metricKey] ?? 0)),
            }));
            const linePath = coords
              .map((c, idx) => `${idx === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`)
              .join(" ");
            const areaPath = `${linePath} L ${coords[coords.length - 1].x.toFixed(1)} ${(
              padT + plotH
            ).toFixed(1)} L ${coords[0].x.toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;
            const last = coords[coords.length - 1];

            return (
              <g key={svc}>
                <path d={areaPath} fill={cfg.fill} />
                <path
                  d={linePath}
                  fill="none"
                  stroke={cfg.stroke}
                  strokeWidth="2"
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
                <circle
                  cx={last.x}
                  cy={last.y}
                  r="3.2"
                  fill={cfg.stroke}
                  stroke="#0e121a"
                  strokeWidth="1.5"
                />
              </g>
            );
          })}

          {/* X-axis labels */}
          <text
            x={padL}
            y={height - 5}
            className="fill-zinc-500 text-[9px] font-mono-code"
          >
            -{Math.min(120, maxLen * 2)}s
          </text>
          <text
            x={width - padR}
            y={height - 5}
            textAnchor="end"
            className="fill-zinc-400 text-[9px] font-mono-code"
          >
            now (2s scrape)
          </text>
        </svg>
      </div>
    </div>
  );
}

export function MetricsCharts({
  data,
  selectedService,
}: {
  data: LiveObservabilitySnapshot;
  selectedService: string | null;
}) {
  const alerts = data.telemetry.alerts ?? [];

  return (
    <div className="space-y-4">
      {/* Prometheus Alert Rules Live Bar */}
      <div
        className={`flex flex-wrap items-center justify-between gap-3 rounded-[12px] border px-4 py-3 ${
          alerts.length > 0
            ? "border-[#FF453A]/35 bg-[#FF453A]/[0.06]"
            : "border-white/[0.08] bg-[#111114]"
        }`}
      >
        <div className="flex items-center gap-2.5">
          {alerts.length > 0 ? (
            <AlertTriangle className="h-4 w-4 text-[#FF6961]" />
          ) : (
            <CheckCircle2 className="h-4 w-4 text-[#30D158]" />
          )}
          <div>
            <div className="text-[13px] font-semibold text-white">
              {alerts.length > 0
                ? `${alerts.length} Prometheus Alert Rule${alerts.length > 1 ? "s" : ""} Firing`
                : "All Prometheus Alert Rules Normal"}
            </div>
            <div className="text-[11px] text-zinc-400">
              {alerts.length > 0
                ? "Prometheus evaluator detected SLO breach — feeding directly into Incident Detector."
                : "Evaluating HighLatencyP95 (>1000ms), HighErrorRate (>5%), DatabaseConnectionErrors, HighCPU (>70%), DependencyTimeouts."}
            </div>
          </div>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {alerts.map((a, idx) => (
            <span
              key={idx}
              className="inline-flex items-center gap-1.5 rounded-full border border-[#FF453A]/40 bg-[#FF453A]/20 px-2.5 py-1 text-[11px] font-semibold text-[#FF6961]"
            >
              <Activity className="h-3 w-3" />
              {a.labels.alertname} · {a.labels.service}
            </span>
          ))}
        </div>
      </div>

      {/* 2x2 Grafana-grade Live Time-Series Grid */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <MultiSeriesChart
          title="P95 Request Latency"
          subtitle="Histogram 95th percentile response time across services"
          unit="ms"
          metricKey="p95_ms"
          series={data.telemetry.series}
          selectedService={selectedService}
          threshold={1000}
          thresholdLabel="Alert > 1000ms"
          minMaxY={150}
        />
        <MultiSeriesChart
          title="HTTP 5xx Error Rate"
          subtitle="Percentage of server errors over rolling 10s window"
          unit="%"
          metricKey="error_rate_pct"
          series={data.telemetry.series}
          selectedService={selectedService}
          threshold={5}
          thresholdLabel="Alert > 5%"
          minMaxY={10}
        />
        <MultiSeriesChart
          title="Request Throughput"
          subtitle="Live requests per second from loadgen"
          unit=" rps"
          metricKey="rps"
          series={data.telemetry.series}
          selectedService={selectedService}
          minMaxY={5}
        />
        <MultiSeriesChart
          title="Process CPU Utilization"
          subtitle="Measured from process_cpu_seconds_total"
          unit="%"
          metricKey="cpu_pct"
          series={data.telemetry.series}
          selectedService={selectedService}
          threshold={70}
          thresholdLabel="Alert > 70%"
          minMaxY={40}
        />
      </div>
    </div>
  );
}
