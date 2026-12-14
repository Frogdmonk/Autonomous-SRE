"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { ShieldCheck, Activity, Layers, User, Eye, BarChart3, Plug } from "lucide-react";
import { useOperator } from "./providers";
import { api } from "@/lib/api";

export function NavShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { operator, setOperator } = useOperator();

  const summaryQ = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: api.getDashboardSummary,
    refetchInterval: 4000,
  });
  const pendingApprovals = summaryQ.data?.counts.awaiting_approval ?? 0;

  return (
    <div className="min-h-screen bg-[#07090e] text-[#f5f5f7]">
      {/* Subtle Apple-style ambient backdrop */}
      <div
        className="pointer-events-none fixed inset-x-0 top-0 h-[420px] opacity-60"
        style={{
          background:
            "radial-gradient(ellipse 70% 50% at 50% -10%, rgba(10, 132, 255, 0.14), transparent 70%)",
        }}
      />

      <header className="sticky top-0 z-40 border-b border-white/[0.08] bg-[#0b0e14]/75 backdrop-blur-2xl">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-4 px-5">
          <div className="flex items-center gap-7">
            <Link href="/" className="group flex items-center gap-2.5">
              <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-[#0A84FF] to-[#5E5CE6] shadow-[0_2px_10px_rgba(10,132,255,0.4)]">
                <ShieldCheck className="h-4 w-4 text-white" />
              </div>
              <span className="text-[15px] font-semibold tracking-tight text-white">
                Autonomous SRE
              </span>
              <span className="rounded-full border border-white/[0.1] bg-white/[0.05] px-2 py-0.5 text-[10px] font-medium tracking-wide text-zinc-400">
                Simulated
              </span>
            </Link>

            <nav className="flex items-center gap-1">
              <Link
                href="/"
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] font-medium transition ${
                  pathname === "/"
                    ? "bg-white/[0.1] text-white"
                    : "text-zinc-400 hover:bg-white/[0.05] hover:text-zinc-200"
                }`}
              >
                <Activity className="h-3.5 w-3.5" />
                Overview
              </Link>
              <Link
                href="/connect"
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] font-medium transition ${
                  pathname.startsWith("/connect")
                    ? "bg-white/[0.1] text-white"
                    : "text-zinc-400 hover:bg-white/[0.05] hover:text-zinc-200"
                }`}
              >
                <Plug className="h-3.5 w-3.5 text-[#30D158]" />
                Connect App
              </Link>
              <Link
                href="/observability"
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] font-medium transition ${
                  pathname.startsWith("/observability")
                    ? "bg-white/[0.1] text-white"
                    : "text-zinc-400 hover:bg-white/[0.05] hover:text-zinc-200"
                }`}
              >
                <Eye className="h-3.5 w-3.5 text-[#64D2FF]" />
                Live Glass Box
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#30D158]" />
              </Link>
              <Link
                href="/benchmarks"
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] font-medium transition ${
                  pathname.startsWith("/benchmarks")
                    ? "bg-white/[0.1] text-white"
                    : "text-zinc-400 hover:bg-white/[0.05] hover:text-zinc-200"
                }`}
              >
                <BarChart3 className="h-3.5 w-3.5 text-[#30D158]" />
                Benchmarks
              </Link>
              <Link
                href="/incidents"
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] font-medium transition ${
                  pathname.startsWith("/incidents")
                    ? "bg-white/[0.1] text-white"
                    : "text-zinc-400 hover:bg-white/[0.05] hover:text-zinc-200"
                }`}
              >
                <Layers className="h-3.5 w-3.5" />
                Incidents
                {pendingApprovals > 0 && (
                  <span className="ml-0.5 inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-[#FF9F0A] px-1 text-[10px] font-bold text-black tabular-nums">
                    {pendingApprovals}
                  </span>
                )}
              </Link>
            </nav>
          </div>

          <div className="flex items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.04] px-3 py-1">
            <User className="h-3.5 w-3.5 text-zinc-400" />
            <span className="hidden text-[11px] text-zinc-400 sm:inline">Operator</span>
            <input
              aria-label="Operator identity"
              value={operator}
              onChange={(e) => setOperator(e.target.value)}
              placeholder="your-name"
              className="w-28 bg-transparent font-mono-code text-xs text-white focus:outline-none sm:w-36"
            />
          </div>
        </div>
      </header>

      <main className="relative mx-auto max-w-6xl px-5 py-8">{children}</main>
    </div>
  );
}
