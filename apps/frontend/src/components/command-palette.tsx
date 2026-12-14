"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  BellRing,
  CornerDownLeft,
  Eye,
  Flame,
  Layers,
  Lock,
  Plug,
  RotateCcw,
  Search,
  ShoppingBag,
  UserCheck,
  Zap,
} from "lucide-react";
import { api } from "@/lib/api";
import { useOperator, useToast } from "./providers";
import { Kbd, StatusPill } from "./ui";

interface PaletteItem {
  id: string;
  section: string;
  title: string;
  subtitle: string;
  icon: React.ReactNode;
  badge?: React.ReactNode;
  keywords: string;
  onSelect: () => void;
}

export function CommandPalette({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { switchOperator } = useOperator();
  const { pushToast } = useToast();
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const summaryQ = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: api.getDashboardSummary,
    enabled: open,
  });

  const launchMut = useMutation({
    mutationFn: () =>
      api.launchFaultAndInvestigate({
        mode: "random",
        duration_seconds: 240,
        auto_investigate: true,
      }),
    onSuccess: (res) => {
      pushToast({
        tone: "info",
        title: "Random fault injected & agent launched",
        description: `${res.fault} -> opening incident ${res.incident_id.slice(0, 8)}`,
      });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      router.push(`/incidents/${res.incident_id}`);
    },
    onError: (err: Error) => {
      pushToast({ tone: "error", title: "Fault injection failed", description: err.message });
    },
  });

  const resetMut = useMutation({
    mutationFn: api.resetSimulation,
    onSuccess: () => {
      pushToast({
        tone: "success",
        title: "Simulation restored to healthy baseline",
        description: "Cleared active faults across all 7 microservices & sim-db.",
      });
      void queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      void queryClient.invalidateQueries({ queryKey: ["sim-state"] });
    },
  });

  const pagerdutyMut = useMutation({
    mutationFn: () =>
      api.sendPagerDutyWebhook({
        summary: "Critical checkout 5xx alert triggered from Command Palette",
        service: "payments-service",
        severity: "critical",
      }),
    onSuccess: (res) => {
      pushToast({
        tone: "warning",
        title: "PagerDuty alert queued",
        description: `Incident ${res.incident_id.slice(0, 8)} enqueued in durable worker queue.`,
      });
      router.push(`/incidents/${res.incident_id}`);
    },
  });

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIndex(0);
      window.setTimeout(() => inputRef.current?.focus(), 20);
    }
  }, [open]);

  const items = useMemo<PaletteItem[]>(() => {
    const navItems: PaletteItem[] = [
      {
        id: "nav-overview",
        section: "Navigation",
        title: "Operations Overview",
        subtitle: "Service health strip, KPI tiles & fault scenarios",
        icon: <Activity className="h-4 w-4 text-[#98989F]" />,
        keywords: "home overview dashboard main",
        onSelect: () => {
          onClose();
          router.push("/");
        },
      },
      {
        id: "nav-obs",
        section: "Navigation",
        title: "Live Glass Box",
        subtitle: "7-service topology mesh, Grafana metrics, Tempo traces & Loki logs",
        icon: <Eye className="h-4 w-4 text-[#98989F]" />,
        keywords: "observability grafana tempo loki topology mesh traces metrics",
        onSelect: () => {
          onClose();
          router.push("/observability");
        },
      },
      {
        id: "nav-incidents",
        section: "Navigation",
        title: "Incidents & Human Gate",
        subtitle: "Investigations, grounded hypotheses, approvals & postmortems",
        icon: <Layers className="h-4 w-4 text-[#98989F]" />,
        keywords: "incidents approval human gate postmortem",
        onSelect: () => {
          onClose();
          router.push("/incidents");
        },
      },
      {
        id: "nav-store",
        section: "Navigation",
        title: "Live E-Commerce Store",
        subtitle: "60 SKUs, carrier quotes, saga checkout, shipments & notifications",
        icon: <ShoppingBag className="h-4 w-4 text-[#98989F]" />,
        keywords: "store ecommerce shop catalog cart shipping orders",
        onSelect: () => {
          onClose();
          router.push("/store");
        },
      },
      {
        id: "nav-connect",
        section: "Navigation",
        title: "Connect Live App",
        subtitle: "Attach external websites, JS SDK & Chrome MV3 tab plugin",
        icon: <Plug className="h-4 w-4 text-[#98989F]" />,
        keywords: "connect live app website extension chrome sdk",
        onSelect: () => {
          onClose();
          router.push("/connect");
        },
      },
      {
        id: "nav-enterprise",
        section: "Navigation",
        title: "Security & Production Ops",
        subtitle: "PII shield, HS256 JWT RBAC, K8s dry-run, durable queue & chaos",
        icon: <Lock className="h-4 w-4 text-[#98989F]" />,
        keywords: "enterprise prod ops rbac jwt pii kubernetes k8s jobs chaos slack pagerduty",
        onSelect: () => {
          onClose();
          router.push("/enterprise");
        },
      },
      {
        id: "nav-benchmarks",
        section: "Navigation",
        title: "Benchmarks & Evals",
        subtitle: "Hybrid RAG Recall@5/MRR/nDCG & live LLM evaluation metrics",
        icon: <BarChart3 className="h-4 w-4 text-[#98989F]" />,
        keywords: "benchmarks evals recall mrr accuracy tokens",
        onSelect: () => {
          onClose();
          router.push("/benchmarks");
        },
      },
    ];

    const actionItems: PaletteItem[] = [
      {
        id: "act-fault",
        section: "SRE Quick Actions",
        title: "Inject Random Fault & Launch Agent",
        subtitle: "Triggers a live fault and starts autonomous LangGraph diagnosis",
        icon: <Zap className="h-4 w-4 text-[#D1D1D6]" />,
        keywords: "inject fault trigger agent test",
        onSelect: () => {
          onClose();
          launchMut.mutate();
        },
      },
      {
        id: "act-reset",
        section: "SRE Quick Actions",
        title: "Reset All Microservices to Baseline",
        subtitle: "Clears active faults & rolls all 7 services back to v1.4.0",
        icon: <RotateCcw className="h-4 w-4 text-[#D1D1D6]" />,
        keywords: "reset baseline clear faults heal",
        onSelect: () => {
          onClose();
          resetMut.mutate();
        },
      },
      {
        id: "act-pd",
        section: "SRE Quick Actions",
        title: "Simulate Inbound PagerDuty Alert",
        subtitle: "Opens a critical incident via webhook & enqueues a durable job",
        icon: <BellRing className="h-4 w-4 text-[#D1D1D6]" />,
        keywords: "pagerduty alert webhook simulate",
        onSelect: () => {
          onClose();
          pagerdutyMut.mutate();
        },
      },
      {
        id: "act-role-admin",
        section: "Operator RBAC Session",
        title: "Switch to alice.sre (Admin · JWT)",
        subtitle: "Full admin + Human Gate approval permissions",
        icon: <UserCheck className="h-4 w-4 text-[#D1D1D6]" />,
        keywords: "switch user alice admin jwt role",
        onSelect: () => {
          onClose();
          void switchOperator("alice.sre").then(() =>
            pushToast({
              tone: "info",
              title: "Signed in as alice.sre (ADMIN)",
              description: "HS256 JWT minted and attached to API requests.",
            }),
          );
        },
      },
      {
        id: "act-role-viewer",
        section: "Operator RBAC Session",
        title: "Switch to carol.viewer (Read-Only · JWT)",
        subtitle: "Verify RBAC blocks Human Gate approvals with HTTP 403",
        icon: <Flame className="h-4 w-4 text-zinc-400" />,
        keywords: "switch user carol viewer readonly 403 rbac",
        onSelect: () => {
          onClose();
          void switchOperator("carol.viewer").then(() =>
            pushToast({
              tone: "warning",
              title: "Signed in as carol.viewer (VIEWER)",
              description: "Read-only RBAC mode active; approvals are blocked (403).",
            }),
          );
        },
      },
    ];

    const incItems: PaletteItem[] = (summaryQ.data?.recent_incidents ?? []).slice(0, 6).map((inc) => ({
      id: `inc-${inc.id}`,
      section: "Recent Incidents",
      title: inc.title,
      subtitle: `${inc.primary_service} · ${inc.severity}`,
      icon: <Layers className="h-4 w-4 text-[#64D2FF]" />,
      badge: <StatusPill value={inc.status} />,
      keywords: `incident ${inc.title} ${inc.primary_service} ${inc.status}`,
      onSelect: () => {
        onClose();
        router.push(`/incidents/${inc.id}`);
      },
    }));

    return [...actionItems, ...navItems, ...incItems];
  }, [launchMut, onClose, pagerdutyMut, pushToast, resetMut, router, summaryQ.data, switchOperator]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (it) =>
        it.title.toLowerCase().includes(q) ||
        it.subtitle.toLowerCase().includes(q) ||
        it.keywords.toLowerCase().includes(q) ||
        it.section.toLowerCase().includes(q),
    );
  }, [items, query]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[90] flex items-start justify-center bg-black/75 px-4 pt-[12vh] backdrop-blur-md"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xl animate-fade-in-up overflow-hidden rounded-[14px] border border-white/[0.12] bg-[#141417] shadow-[0_28px_90px_rgba(0,0,0,0.85),inset_0_1px_0_rgba(255,255,255,0.06)]"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActiveIndex((i) => Math.min(filtered.length - 1, i + 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActiveIndex((i) => Math.max(0, i - 1));
          } else if (e.key === "Enter" && filtered[activeIndex]) {
            e.preventDefault();
            filtered[activeIndex].onSelect();
          } else if (e.key === "Escape") {
            e.preventDefault();
            onClose();
          }
        }}
      >
        <div className="flex items-center gap-3 border-b border-white/[0.08] px-4 py-3.5">
          <Search className="h-4 w-4 shrink-0 text-zinc-400" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Jump to view, incident, RBAC session, or run SRE action…"
            className="flex-1 bg-transparent text-sm text-white placeholder-zinc-500 focus:outline-none"
          />
          <Kbd>Esc</Kbd>
        </div>

        <div className="max-h-[380px] overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <div className="py-10 text-center text-xs text-zinc-500">
              No matching views, actions, or incidents for &ldquo;{query}&rdquo;.
            </div>
          ) : (
            filtered.map((item, idx) => {
              const prev = filtered[idx - 1];
              const showSection = !prev || prev.section !== item.section;
              const active = idx === activeIndex;
              return (
                <div key={item.id}>
                  {showSection && (
                    <div className="px-2.5 pt-2.5 pb-1 text-[10px] font-semibold uppercase tracking-[0.12em] text-zinc-500">
                      {item.section}
                    </div>
                  )}
                  <button
                    type="button"
                    onMouseEnter={() => setActiveIndex(idx)}
                    onClick={item.onSelect}
                    className={`flex w-full items-center justify-between gap-3 rounded-[9px] px-3 py-2 text-left transition ${
                      active ? "bg-white/[0.1] text-white" : "text-[#98989F] hover:bg-white/[0.04]"
                    }`}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04]">
                        {item.icon}
                      </span>
                      <div className="min-w-0">
                        <div className="truncate text-xs font-semibold text-white">{item.title}</div>
                        <div className="truncate text-[11px] text-zinc-400">{item.subtitle}</div>
                      </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      {item.badge}
                      {active && <CornerDownLeft className="h-3.5 w-3.5 text-[#64D2FF]" />}
                    </div>
                  </button>
                </div>
              );
            })
          )}
        </div>

        <div className="flex items-center justify-between border-t border-white/[0.08] bg-black/35 px-4 py-2 text-[10.5px] text-zinc-500">
          <div className="flex items-center gap-3">
            <span className="inline-flex items-center gap-1">
              <Kbd>↑</Kbd>
              <Kbd>↓</Kbd> navigate
            </span>
            <span className="inline-flex items-center gap-1">
              <Kbd>↵</Kbd> execute
            </span>
          </div>
          <span className="font-mono-code">Autonomous SRE Control Plane</span>
        </div>
      </div>
    </div>
  );
}
