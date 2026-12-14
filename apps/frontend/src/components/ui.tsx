"use client";

import React from "react";
import { Check, AlertTriangle, Info, CheckCircle2, XCircle, ShieldAlert, X } from "lucide-react";

export function parseUtcMs(iso: string): number {
  const normalized = /([zZ]|[+-]\d{2}:\d{2})$/.test(iso) ? iso : `${iso}Z`;
  return new Date(normalized).getTime();
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const diffSec = Math.max(0, Math.floor((Date.now() - parseUtcMs(iso)) / 1000));
  if (diffSec < 60) return `${diffSec}s ago`;
  const min = Math.floor(diffSec / 60);
  if (min < 60) return `${min}m ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h ago`;
  return `${Math.floor(hr / 24)}d ago`;
}

export function formatCountdown(iso: string | null | undefined, nowMs: number): string {
  if (!iso) return "";
  const remSec = Math.floor((parseUtcMs(iso) - nowMs) / 1000);
  if (remSec <= 0) return "Expired";
  const m = Math.floor(remSec / 60);
  const s = remSec % 60;
  return `${m}m ${s.toString().padStart(2, "0")}s remaining`;
}

export function Surface({
  className = "",
  highlight = "none",
  children,
}: {
  className?: string;
  highlight?: "none" | "amber" | "blue" | "green" | "red";
  children: React.ReactNode;
}) {
  const ring: Record<string, string> = {
    none: "border-white/[0.08] bg-[#111114] shadow-[inset_0_1px_0_rgba(255,255,255,0.04)]",
    amber:
      "border-[#FF9F0A]/35 bg-[#111114] bg-gradient-to-b from-[#FF9F0A]/[0.05] to-transparent shadow-[inset_0_1px_0_rgba(255,159,10,0.12)]",
    blue: "border-[#0A84FF]/30 bg-[#111114] bg-gradient-to-b from-[#0A84FF]/[0.04] to-transparent",
    green: "border-[#30D158]/30 bg-[#111114] bg-gradient-to-b from-[#30D158]/[0.04] to-transparent",
    red: "border-[#FF453A]/40 bg-[#111114] bg-gradient-to-b from-[#FF453A]/[0.06] to-transparent",
  };
  return (
    <div
      className={`rounded-[14px] border transition-colors duration-150 ${ring[highlight]} ${className}`}
    >
      {children}
    </div>
  );
}

const STATUS_META: Record<string, { dot: string; pill: string; label?: string }> = {
  critical: { dot: "bg-[#FF453A]", pill: "bg-[#FF453A]/15 text-[#FF6961] border-[#FF453A]/30" },
  high: { dot: "bg-[#FF453A]", pill: "bg-[#FF453A]/15 text-[#FF6961] border-[#FF453A]/30" },
  failed: { dot: "bg-[#FF453A]", pill: "bg-[#FF453A]/15 text-[#FF6961] border-[#FF453A]/30" },
  rejected: { dot: "bg-[#FF453A]", pill: "bg-[#FF453A]/15 text-[#FF6961] border-[#FF453A]/30" },
  policy_rejected: {
    dot: "bg-[#FF453A]",
    pill: "bg-[#FF453A]/15 text-[#FF6961] border-[#FF453A]/30",
    label: "Policy Rejected",
  },
  warning: { dot: "bg-[#FF9F0A]", pill: "bg-[#FF9F0A]/15 text-[#FFB340] border-[#FF9F0A]/30" },
  medium: { dot: "bg-[#FF9F0A]", pill: "bg-[#FF9F0A]/15 text-[#FFB340] border-[#FF9F0A]/30" },
  awaiting_approval: {
    dot: "bg-[#FF9F0A] animate-beacon",
    pill: "bg-[#FF9F0A]/18 text-[#FFD060] border-[#FF9F0A]/45",
    label: "Awaiting Approval",
  },
  escalated: { dot: "bg-[#FF9F0A]", pill: "bg-[#FF9F0A]/15 text-[#FFB340] border-[#FF9F0A]/30" },
  open: { dot: "bg-[#0A84FF]", pill: "bg-[#0A84FF]/15 text-[#64B5FF] border-[#0A84FF]/30" },
  investigating: {
    dot: "bg-[#5E5CE6] animate-beacon",
    pill: "bg-[#5E5CE6]/18 text-[#A5A4FF] border-[#5E5CE6]/35",
  },
  running: {
    dot: "bg-[#5E5CE6] animate-beacon",
    pill: "bg-[#5E5CE6]/18 text-[#A5A4FF] border-[#5E5CE6]/35",
  },
  queued: { dot: "bg-[#5E5CE6]", pill: "bg-[#5E5CE6]/15 text-[#A5A4FF] border-[#5E5CE6]/30" },
  remediating: {
    dot: "bg-[#BF5AF2] animate-beacon",
    pill: "bg-[#BF5AF2]/18 text-[#DA8FFF] border-[#BF5AF2]/35",
  },
  resolved: { dot: "bg-[#30D158]", pill: "bg-[#30D158]/15 text-[#5CE17E] border-[#30D158]/30" },
  completed: { dot: "bg-[#30D158]", pill: "bg-[#30D158]/15 text-[#5CE17E] border-[#30D158]/30" },
  succeeded: { dot: "bg-[#30D158]", pill: "bg-[#30D158]/15 text-[#5CE17E] border-[#30D158]/30" },
  approved: { dot: "bg-[#30D158]", pill: "bg-[#30D158]/15 text-[#5CE17E] border-[#30D158]/30" },
  executed: { dot: "bg-[#30D158]", pill: "bg-[#30D158]/15 text-[#5CE17E] border-[#30D158]/30" },
  ok: { dot: "bg-[#30D158]", pill: "bg-[#30D158]/15 text-[#5CE17E] border-[#30D158]/30" },
  low: { dot: "bg-zinc-400", pill: "bg-white/[0.06] text-zinc-300 border-white/[0.12]" },
  info: { dot: "bg-zinc-400", pill: "bg-white/[0.06] text-zinc-300 border-white/[0.12]" },
  expired: { dot: "bg-zinc-500", pill: "bg-white/[0.05] text-zinc-400 border-white/[0.1]" },
};

export function StatusPill({
  value,
  showDot = true,
  className = "",
}: {
  value: string;
  showDot?: boolean;
  className?: string;
}) {
  const key = value.toLowerCase();
  const meta = STATUS_META[key] || {
    dot: "bg-zinc-400",
    pill: "bg-white/[0.06] text-zinc-200 border-white/[0.12]",
  };
  const label = meta.label || value.replace(/_/g, " ");
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium capitalize tracking-tight ${meta.pill} ${className}`}
    >
      {showDot && <span className={`h-1.5 w-1.5 rounded-full ${meta.dot}`} />}
      {label}
    </span>
  );
}

export function Button({
  variant = "primary",
  size = "md",
  className = "",
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "success" | "ghost";
  size?: "sm" | "md" | "lg";
}) {
  const variants: Record<string, string> = {
    primary:
      "bg-[#F5F5F7] hover:bg-white active:bg-[#E5E5EA] text-[#09090B] font-semibold border-transparent shadow-[0_1px_2px_rgba(0,0,0,0.35)]",
    secondary:
      "bg-white/[0.05] hover:bg-white/[0.09] active:bg-white/[0.04] text-[#E5E5EA] border-white/[0.1]",
    success:
      "bg-[#248A3D] hover:bg-[#2CA048] active:bg-[#1E7533] text-white font-semibold border-transparent",
    danger:
      "bg-[#FF453A]/10 hover:bg-[#FF453A]/18 active:bg-[#FF453A]/25 text-[#FF6961] border-[#FF453A]/30",
    ghost: "bg-transparent hover:bg-white/[0.06] text-[#98989F] hover:text-white border-transparent",
  };
  const sizes: Record<string, string> = {
    sm: "px-3 py-1.5 text-xs rounded-[8px]",
    md: "px-3.5 py-2 text-[13px] rounded-[9px]",
    lg: "px-4.5 py-2.5 text-sm rounded-[10px]",
  };
  return (
    <button
      {...props}
      className={`inline-flex items-center justify-center gap-1.5 border font-medium transition-all duration-150 active:scale-[0.985] disabled:cursor-not-allowed disabled:opacity-40 disabled:active:scale-100 ${variants[variant]} ${sizes[size]} ${className}`}
    />
  );
}

export function Kbd({ children }: { children: React.ReactNode }) {
  return (
    <kbd className="inline-flex h-5 min-w-[20px] items-center justify-center rounded-[5px] border border-white/[0.12] bg-white/[0.05] px-1.5 font-mono-code text-[10px] font-medium text-[#98989F]">
      {children}
    </kbd>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  badge?: React.ReactNode;
  title: string;
  description?: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4 border-b border-white/[0.07] pb-5">
      <div className="min-w-0">
        <h1 className="text-[24px] font-semibold tracking-[-0.025em] text-[#F5F5F7]">
          {title}
        </h1>
        {description && (
          <p className="mt-1 max-w-3xl text-[13px] leading-relaxed text-[#8E8E93]">
            {description}
          </p>
        )}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function MetricStrip({
  items,
}: {
  items: Array<{
    label: string;
    value: string | number;
    detail?: string;
    accent?: "default" | "green" | "amber" | "red";
  }>;
}) {
  const colsClass =
    items.length >= 6
      ? "grid-cols-2 sm:grid-cols-3 lg:grid-cols-6"
      : items.length === 5
        ? "grid-cols-2 sm:grid-cols-3 lg:grid-cols-5"
        : "grid-cols-1 sm:grid-cols-2 lg:grid-cols-4";
  return (
    <div
      className={`grid ${colsClass} divide-y divide-white/[0.07] overflow-hidden rounded-[14px] border border-white/[0.08] bg-[#111114] shadow-[inset_0_1px_0_rgba(255,255,255,0.04)] sm:divide-x sm:divide-y-0`}
    >
      {items.map((item) => {
        const valColor =
          item.accent === "green"
            ? "text-[#30D158]"
            : item.accent === "amber"
              ? "text-[#FF9F0A]"
              : item.accent === "red"
                ? "text-[#FF453A]"
                : "text-[#F5F5F7]";
        return (
          <div key={item.label} className="px-4 py-3.5 sm:px-5 sm:py-4">
            <div className="text-[11px] font-medium text-[#8E8E93]">{item.label}</div>
            <div
              className={`mt-1.5 font-mono-code text-[22px] font-semibold tracking-tight tabular-nums ${valColor}`}
            >
              {item.value}
            </div>
            {item.detail && (
              <div className="mt-0.5 truncate text-[11px] text-[#63636A]">{item.detail}</div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
}: {
  options: Array<{ id: T; label: string; badge?: number }>;
  value: T;
  onChange: (next: T) => void;
}) {
  return (
    <div className="inline-flex flex-wrap items-center gap-0.5 rounded-[10px] border border-white/[0.08] bg-[#0A0A0C] p-0.5">
      {options.map((opt) => {
        const active = opt.id === value;
        return (
          <button
            key={opt.id}
            type="button"
            onClick={() => onChange(opt.id)}
            className={`inline-flex items-center gap-1.5 rounded-[8px] px-3 py-1.5 text-xs font-medium transition-all duration-150 ${
              active
                ? "bg-white/[0.12] text-[#F5F5F7] shadow-[0_1px_2px_rgba(0,0,0,0.45)]"
                : "text-[#8E8E93] hover:text-[#D1D1D6]"
            }`}
          >
            <span>{opt.label}</span>
            {opt.badge !== undefined && opt.badge > 0 && (
              <span
                className={`rounded-full px-1.5 py-0.2 text-[10px] font-semibold tabular-nums ${
                  active ? "bg-white/20 text-white" : "bg-white/[0.08] text-zinc-300"
                }`}
              >
                {opt.badge}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}

export function Callout({
  tone = "info",
  title,
  message,
  onDismiss,
}: {
  tone?: "error" | "warning" | "info" | "success";
  title: string;
  message: string;
  onDismiss?: () => void;
}) {
  const styles: Record<string, { box: string; icon: React.ReactNode }> = {
    error: {
      box: "border-[#FF453A]/30 bg-[#FF453A]/[0.09] text-[#FFB4AF]",
      icon: <XCircle className="h-4 w-4 shrink-0 text-[#FF453A]" />,
    },
    warning: {
      box: "border-[#FF9F0A]/30 bg-[#FF9F0A]/[0.09] text-[#FFD899]",
      icon: <AlertTriangle className="h-4 w-4 shrink-0 text-[#FF9F0A]" />,
    },
    info: {
      box: "border-[#0A84FF]/30 bg-[#0A84FF]/[0.09] text-[#B3DBFF]",
      icon: <Info className="h-4 w-4 shrink-0 text-[#0A84FF]" />,
    },
    success: {
      box: "border-[#30D158]/30 bg-[#30D158]/[0.09] text-[#A8F2BC]",
      icon: <CheckCircle2 className="h-4 w-4 shrink-0 text-[#30D158]" />,
    },
  };
  const cfg = styles[tone];
  return (
    <div
      className={`flex items-start justify-between gap-3 rounded-xl border px-4 py-3 text-sm ${cfg.box}`}
      role="alert"
    >
      <div className="flex items-start gap-2.5">
        <div className="mt-0.5">{cfg.icon}</div>
        <div>
          <div className="font-medium text-white/95">{title}</div>
          <div className="mt-0.5 text-xs opacity-90">{message}</div>
        </div>
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          className="rounded-lg p-1 text-white/60 hover:bg-white/10 hover:text-white"
          aria-label="Dismiss"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  );
}

export function Skeleton({ className = "h-10 w-full" }: { className?: string }) {
  return <div className={`animate-pulse rounded-xl bg-white/[0.06] ${className}`} />;
}

export function ConfidenceBar({ score, level }: { score: number; level: string }) {
  const pct = Math.round(Math.min(100, Math.max(0, score * 100)));
  const color =
    level === "high" ? "bg-[#30D158]" : level === "medium" ? "bg-[#FF9F0A]" : "bg-zinc-500";
  return (
    <div className="flex items-center gap-2.5">
      <div className="h-1.5 w-24 overflow-hidden rounded-full bg-white/[0.08]">
        <div className={`h-full rounded-full transition-all ${color}`} style={{ width: `${pct}%` }} />
      </div>
      <span className="font-mono-code text-xs font-medium text-zinc-200 tabular-nums">{pct}%</span>
    </div>
  );
}

export interface LifecycleStage {
  key: string;
  label: string;
  state: "done" | "active" | "paused" | "failed" | "pending";
}

export function LifecycleStepper({ stages }: { stages: LifecycleStage[] }) {
  return (
    <div className="overflow-x-auto pb-1">
      <div className="flex min-w-[680px] items-center justify-between gap-2">
        {stages.map((st, idx) => {
          const isLast = idx === stages.length - 1;
          const circleStyle: Record<LifecycleStage["state"], string> = {
            done: "bg-[#30D158]/20 text-[#30D158] border-[#30D158]/50",
            active: "bg-[#0A84FF]/20 text-[#64B5FF] border-[#0A84FF] shadow-[0_0_16px_rgba(10,132,255,0.45)]",
            paused: "bg-[#FF9F0A]/25 text-[#FFD060] border-[#FF9F0A] shadow-[0_0_18px_rgba(255,159,10,0.5)]",
            failed: "bg-[#FF453A]/20 text-[#FF6961] border-[#FF453A]/60",
            pending: "bg-white/[0.04] text-zinc-500 border-white/[0.1]",
          };
          const lineDone = st.state === "done";
          return (
            <React.Fragment key={st.key}>
              <div className="flex flex-col items-center gap-1.5">
                <div
                  className={`flex h-7 w-7 items-center justify-center rounded-full border text-xs font-semibold transition-all ${circleStyle[st.state]}`}
                >
                  {st.state === "done" ? (
                    <Check className="h-3.5 w-3.5" />
                  ) : st.state === "paused" ? (
                    <ShieldAlert className="h-3.5 w-3.5 animate-beacon" />
                  ) : (
                    <span className="tabular-nums">{idx + 1}</span>
                  )}
                </div>
                <span
                  className={`whitespace-nowrap text-[11px] font-medium ${
                    st.state === "paused"
                      ? "text-[#FFD060]"
                      : st.state === "active"
                        ? "text-[#64B5FF]"
                        : st.state === "done"
                          ? "text-zinc-200"
                          : "text-zinc-500"
                  }`}
                >
                  {st.label}
                </span>
              </div>
              {!isLast && (
                <div
                  className={`mb-5 h-[1.5px] flex-1 rounded-full ${
                    lineDone ? "bg-[#30D158]/50" : "bg-white/[0.08]"
                  }`}
                />
              )}
            </React.Fragment>
          );
        })}
      </div>
    </div>
  );
}

export function SheetDialog({
  open,
  title,
  subtitle,
  onClose,
  children,
}: {
  open: boolean;
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-md"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-[14px] border border-white/[0.12] bg-[#141417] p-6 shadow-[0_24px_80px_rgba(0,0,0,0.85)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-start justify-between gap-4">
          <div>
            <h3 className="text-base font-semibold tracking-tight text-white">{title}</h3>
            {subtitle && <p className="mt-0.5 text-xs text-zinc-400">{subtitle}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-zinc-400 transition hover:bg-white/[0.08] hover:text-white"
            aria-label="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function MarkdownReport({ content }: { content: string }) {
  const lines = content.split("\n");
  return (
    <div className="space-y-2.5 text-[13.5px] leading-relaxed text-zinc-300">
      {lines.map((line, i) => {
        if (line.startsWith("# ")) {
          return (
            <h2 key={i} className="pb-2 text-lg font-semibold tracking-tight text-white border-b border-white/[0.08]">
              {line.slice(2)}
            </h2>
          );
        }
        if (line.startsWith("## ")) {
          return (
            <h3 key={i} className="pt-4 text-xs font-semibold uppercase tracking-wider text-zinc-400">
              {line.slice(3)}
            </h3>
          );
        }
        if (line.startsWith("- ")) {
          const text = line.slice(2);
          return (
            <div key={i} className="flex items-start gap-2 pl-1">
              <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-zinc-500" />
              <span
                dangerouslySetInnerHTML={{
                  __html: text
                    .replace(/&/g, "&amp;")
                    .replace(/</g, "&lt;")
                    .replace(/\*\*(.+?)\*\*/g, '<strong class="text-white font-medium">$1</strong>')
                    .replace(
                      /`([^`]+)`/g,
                      '<code class="rounded bg-white/[0.07] px-1.5 py-0.5 font-mono-code text-[12px] text-[#7CC4FF]">$1</code>',
                    ),
                }}
              />
            </div>
          );
        }
        if (!line.trim()) return <div key={i} className="h-1" />;
        return (
          <p
            key={i}
            className="text-zinc-200"
            dangerouslySetInnerHTML={{
              __html: line
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/\*\*(.+?)\*\*/g, '<strong class="text-white font-medium">$1</strong>')
                .replace(
                  /`([^`]+)`/g,
                  '<code class="rounded bg-white/[0.07] px-1.5 py-0.5 font-mono-code text-[12px] text-[#7CC4FF]">$1</code>',
                ),
            }}
          />
        );
      })}
    </div>
  );
}
