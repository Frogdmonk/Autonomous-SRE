"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  Eye,
  KeyRound,
  Layers,
  Lock,
  Menu,
  Plug,
  Search,
  ShieldAlert,
  ShieldCheck,
  ShoppingBag,
  X,
} from "lucide-react";
import { useOperator, useToast } from "./providers";
import { api } from "@/lib/api";
import { Kbd } from "./ui";
import { CommandPalette } from "./command-palette";

const ROUTE_TITLES: Array<{ match: (p: string) => boolean; group: string; title: string }> = [
  { match: (p) => p === "/", group: "Operations", title: "Overview" },
  { match: (p) => p.startsWith("/observability"), group: "Operations", title: "Glass Box" },
  { match: (p) => p.startsWith("/incidents"), group: "Operations", title: "Incidents" },
  { match: (p) => p.startsWith("/store"), group: "Commerce & Apps", title: "Storefront" },
  { match: (p) => p.startsWith("/connect"), group: "Commerce & Apps", title: "Connect App" },
  { match: (p) => p.startsWith("/enterprise"), group: "Security & Evals", title: "Security & Ops" },
  { match: (p) => p.startsWith("/benchmarks"), group: "Security & Evals", title: "Benchmarks" },
];

export function NavShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { operator, role, isAuthenticated, switchOperator } = useOperator();
  const { pushToast } = useToast();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  const summaryQ = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: api.getDashboardSummary,
    refetchInterval: 4000,
  });

  const usersQ = useQuery({
    queryKey: ["enterprise-users"],
    queryFn: api.listEnterpriseUsers,
  });

  const enterpriseQ = useQuery({
    queryKey: ["enterprise-status"],
    queryFn: api.getEnterpriseStatus,
    refetchInterval: 10000,
  });

  const pendingApprovals = summaryQ.data?.counts.awaiting_approval ?? 0;
  const pageMeta = ROUTE_TITLES.find((r) => r.match(pathname)) ?? ROUTE_TITLES[0];

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  const navGroups = [
    {
      label: "Operations",
      items: [
        {
          href: "/",
          label: "Overview",
          active: pathname === "/",
          icon: Activity,
        },
        {
          href: "/observability",
          label: "Glass Box",
          active: pathname.startsWith("/observability"),
          icon: Eye,
          right: <span className="h-1.5 w-1.5 rounded-full bg-[#30D158]" />,
        },
        {
          href: "/incidents",
          label: "Incidents",
          active: pathname.startsWith("/incidents"),
          icon: Layers,
          right:
            pendingApprovals > 0 ? (
              <span className="inline-flex h-4 min-w-[18px] items-center justify-center rounded-full bg-[#FF9F0A] px-1 text-[10px] font-bold text-[#09090B] tabular-nums">
                {pendingApprovals}
              </span>
            ) : undefined,
        },
      ],
    },
    {
      label: "Commerce & Apps",
      items: [
        {
          href: "/store",
          label: "Storefront",
          active: pathname.startsWith("/store"),
          icon: ShoppingBag,
          right: (
            <span className="font-mono-code text-[10px] text-[#63636A]">7 svcs</span>
          ),
        },
        {
          href: "/connect",
          label: "Connect App",
          active: pathname.startsWith("/connect"),
          icon: Plug,
        },
      ],
    },
    {
      label: "Security & Evals",
      items: [
        {
          href: "/enterprise",
          label: "Security & Ops",
          active: pathname.startsWith("/enterprise"),
          icon: Lock,
        },
        {
          href: "/benchmarks",
          label: "Benchmarks",
          active: pathname.startsWith("/benchmarks"),
          icon: BarChart3,
        },
      ],
    },
  ];

  const renderSidebarBody = () => (
    <div className="flex h-full flex-col justify-between px-3 py-4">
      <div>
        {/* Monochrome Apple Brand Mark */}
        <Link href="/" className="flex items-center gap-2.5 px-2 py-1">
          <div className="flex h-7 w-7 items-center justify-center rounded-[8px] bg-[#F5F5F7] text-[#09090B]">
            <ShieldCheck className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <div className="text-[13.5px] font-semibold tracking-tight text-[#F5F5F7]">
              Autonomous SRE
            </div>
            <div className="font-mono-code text-[10px] text-[#63636A]">Control Plane · v2.0</div>
          </div>
        </Link>

        {/* Grouped Navigation (Calm monochrome icons) */}
        <nav className="mt-6 space-y-5">
          {navGroups.map((group) => (
            <div key={group.label}>
              <div className="mb-1 px-2.5 text-[10.5px] font-medium text-[#63636A]">
                {group.label}
              </div>
              <div className="space-y-0.5">
                {group.items.map((item) => {
                  const Icon = item.icon;
                  return (
                    <Link
                      key={item.href}
                      href={item.href}
                      className={`group flex items-center justify-between rounded-[8px] px-2.5 py-1.5 text-[13px] font-medium transition-colors ${
                        item.active
                          ? "bg-white/[0.08] text-[#F5F5F7]"
                          : "text-[#8E8E93] hover:bg-white/[0.04] hover:text-[#E5E5EA]"
                      }`}
                    >
                      <span className="flex items-center gap-2.5">
                        <Icon
                          className={`h-[15px] w-[15px] transition-colors ${
                            item.active
                              ? "text-[#F5F5F7]"
                              : "text-[#63636A] group-hover:text-[#98989F]"
                          }`}
                        />
                        {item.label}
                      </span>
                      {item.right}
                    </Link>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>
      </div>

      {/* Bottom: Quiet System Footer & Signed RBAC Selector */}
      <div className="space-y-2.5 border-t border-white/[0.07] pt-3">
        <div className="flex items-center justify-between px-1.5 text-[10.5px] text-[#63636A]">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-1.5 w-1.5 rounded-full bg-[#30D158]" />
            PII Shield
          </span>
          <span>
            {enterpriseQ.data?.durable_jobs.worker_active ? "Worker Active" : "Standby"}
          </span>
        </div>

        <div className="rounded-[10px] border border-white/[0.08] bg-[#08080A] p-2.5">
          <div className="mb-1.5 flex items-center justify-between text-[10px]">
            <span className="inline-flex items-center gap-1 font-medium text-[#8E8E93]">
              <KeyRound className="h-3 w-3 text-[#63636A]" />
              {isAuthenticated ? "Signed JWT" : "Operator"}
            </span>
            <span className="font-mono-code text-[10px] uppercase text-[#98989F]">{role}</span>
          </div>
          <select
            aria-label="Operator RBAC session"
            value={operator}
            onChange={(e) => {
              const nextUser = e.target.value;
              void switchOperator(nextUser).then(() => {
                const picked = (usersQ.data?.users ?? []).find((u) => u.username === nextUser);
                pushToast({
                  tone: picked?.role === "viewer" ? "warning" : "success",
                  title: `Signed in as ${nextUser}`,
                  description:
                    picked?.role === "viewer"
                      ? "Read-only RBAC token active (approvals return 403)."
                      : "Signed HS256 JWT attached to platform requests.",
                });
              });
            }}
            className="w-full rounded-[7px] border border-white/[0.08] bg-[#111114] px-2 py-1 font-mono-code text-[11.5px] text-[#F5F5F7] focus:border-white/25 focus:outline-none"
          >
            {(usersQ.data?.users ?? [
              { username: "alice.sre", role: "admin" },
              { username: "bob.oncall", role: "approver" },
              { username: "carol.viewer", role: "viewer" },
            ]).map((u) => (
              <option key={u.username} value={u.username}>
                {u.username} ({u.role})
              </option>
            ))}
          </select>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-[#08080A] text-[#F5F5F7] lg:grid lg:grid-cols-[240px_1fr]">
      {/* Desktop Fixed Sidebar */}
      <aside className="hidden border-r border-white/[0.07] bg-[#0C0C0E] lg:sticky lg:top-0 lg:block lg:h-screen">
        {renderSidebarBody()}
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm lg:hidden"
          onClick={() => setMobileOpen(false)}
        >
          <aside
            className="h-full w-60 border-r border-white/[0.08] bg-[#0C0C0E]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex justify-end p-2">
              <button
                type="button"
                onClick={() => setMobileOpen(false)}
                className="rounded-lg p-1.5 text-[#8E8E93] hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {renderSidebarBody()}
          </aside>
        </div>
      )}

      {/* Right Workspace Column */}
      <div className="flex min-w-0 flex-col bg-[#08080A]">
        {/* Slim Sticky Command Header */}
        <header className="sticky top-0 z-30 flex h-[52px] items-center justify-between gap-3 border-b border-white/[0.07] bg-[#08080A]/85 px-4 backdrop-blur-xl lg:px-8">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="rounded-[8px] border border-white/[0.1] bg-white/[0.04] p-1.5 text-[#D1D1D6] lg:hidden"
              aria-label="Open navigation"
            >
              <Menu className="h-4 w-4" />
            </button>
            <div className="hidden items-center gap-2 text-xs sm:flex">
              <span className="text-[#63636A]">{pageMeta.group}</span>
              <span className="text-[#48484A]">/</span>
              <span className="font-medium text-[#E5E5EA]">{pageMeta.title}</span>
            </div>
          </div>

          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            className="flex w-full max-w-xs items-center justify-between gap-2 rounded-[9px] border border-white/[0.08] bg-[#111114] px-3 py-1.5 text-xs text-[#8E8E93] transition-colors hover:border-white/[0.15] hover:text-[#E5E5EA]"
          >
            <span className="flex items-center gap-2 truncate">
              <Search className="h-3.5 w-3.5 shrink-0 text-[#63636A]" />
              <span className="truncate">Search or run command…</span>
            </span>
            <span className="hidden items-center gap-0.5 sm:inline-flex">
              <Kbd>⌘K</Kbd>
            </span>
          </button>

          <div className="flex items-center gap-2.5 shrink-0">
            {pendingApprovals > 0 && (
              <Link
                href="/incidents"
                className="inline-flex items-center gap-1.5 rounded-full border border-[#FF9F0A]/40 bg-[#FF9F0A]/12 px-2.5 py-1 text-[11px] font-medium text-[#FFB340] transition hover:bg-[#FF9F0A]/20"
              >
                <ShieldAlert className="h-3 w-3" />
                <span>{pendingApprovals} pending</span>
              </Link>
            )}
            <div className="hidden items-center gap-1.5 text-[11px] font-medium text-[#8E8E93] sm:inline-flex">
              <span className="h-1.5 w-1.5 rounded-full bg-[#30D158]" />
              Healthy
            </div>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 lg:px-8 lg:py-7">
          {children}
        </main>
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  );
}
