"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Plus, Search } from "lucide-react";
import {
  Button,
  Callout,
  SegmentedControl,
  SheetDialog,
  Skeleton,
  StatusPill,
  Surface,
  formatRelativeTime,
} from "@/components/ui";
import { api, ApiClientError } from "@/lib/api";

type FilterMode = "all" | "active" | "awaiting_approval" | "resolved";

export default function IncidentsPage() {
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<FilterMode>("all");
  const [search, setSearch] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [title, setTitle] = useState("HighLatencyP95 on inventory-service");
  const [service, setService] = useState("inventory-service");
  const [severity, setSeverity] = useState("warning");

  const incidentsQ = useQuery({
    queryKey: ["incidents", "all"],
    queryFn: () => api.listIncidents("all"),
    refetchInterval: 4000,
  });

  const createMut = useMutation({
    mutationFn: () => api.createIncident({ title, primary_service: service, severity }),
    onSuccess: () => {
      setCreateOpen(false);
      queryClient.invalidateQueries({ queryKey: ["incidents"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
    },
  });

  const allIncidents = incidentsQ.data?.incidents || [];

  const counts = useMemo(() => {
    const active = allIncidents.filter((i) =>
      ["open", "investigating", "awaiting_approval", "remediating", "escalated"].includes(i.status),
    ).length;
    const awaiting = allIncidents.filter(
      (i) => i.status === "awaiting_approval" || i.latest_run_status === "awaiting_approval",
    ).length;
    const resolved = allIncidents.filter((i) => ["resolved", "closed"].includes(i.status)).length;
    return { all: allIncidents.length, active, awaiting, resolved };
  }, [allIncidents]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return allIncidents.filter((inc) => {
      if (
        filter === "active" &&
        !["open", "investigating", "awaiting_approval", "remediating", "escalated"].includes(
          inc.status,
        )
      ) {
        return false;
      }
      if (
        filter === "awaiting_approval" &&
        inc.status !== "awaiting_approval" &&
        inc.latest_run_status !== "awaiting_approval"
      ) {
        return false;
      }
      if (filter === "resolved" && !["resolved", "closed"].includes(inc.status)) {
        return false;
      }
      if (
        q &&
        !inc.title.toLowerCase().includes(q) &&
        !inc.primary_service.toLowerCase().includes(q) &&
        !inc.id.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [allIncidents, filter, search]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[28px] font-semibold tracking-[-0.025em] text-white">Incidents</h1>
          <p className="mt-1 text-sm text-zinc-400">
            Detected alerts, active investigations, pending human approvals, and resolved postmortems.
          </p>
        </div>
        <Button variant="primary" onClick={() => setCreateOpen(true)}>
          <Plus className="h-4 w-4" />
          Open Incident
        </Button>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <SegmentedControl<FilterMode>
          value={filter}
          onChange={setFilter}
          options={[
            { id: "all", label: "All", badge: counts.all },
            { id: "active", label: "Active", badge: counts.active },
            { id: "awaiting_approval", label: "Awaiting Approval", badge: counts.awaiting },
            { id: "resolved", label: "Resolved", badge: counts.resolved },
          ]}
        />

        <div className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-zinc-500" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter by title, service, ID…"
            className="w-full rounded-xl border border-white/[0.08] bg-white/[0.04] py-2 pl-9 pr-3 text-xs text-white placeholder:text-zinc-500 focus:border-[#0A84FF] focus:outline-none"
          />
        </div>
      </div>

      {incidentsQ.isError && (
        <Callout
          tone="error"
          title="Could not load incidents"
          message={
            incidentsQ.error instanceof ApiClientError
              ? `${incidentsQ.error.code}: ${incidentsQ.error.message}`
              : String(incidentsQ.error)
          }
        />
      )}

      <Surface className="overflow-hidden">
        {incidentsQ.isLoading ? (
          <div className="space-y-3 p-5">
            <Skeleton className="h-12" />
            <Skeleton className="h-12" />
            <Skeleton className="h-12" />
          </div>
        ) : filtered.length === 0 ? (
          <div className="px-6 py-16 text-center text-sm text-zinc-400">
            No incidents match your current filter.
          </div>
        ) : (
          <div className="divide-y divide-white/[0.06]">
            {filtered.map((inc) => (
              <Link
                key={inc.id}
                href={`/incidents/${inc.id}`}
                className="group flex flex-wrap items-center justify-between gap-4 px-5 py-4 transition hover:bg-white/[0.035]"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2.5">
                    <span className="truncate text-[14px] font-medium text-white group-hover:text-[#64B5FF]">
                      {inc.title}
                    </span>
                    {inc.latest_run_status === "awaiting_approval" && (
                      <StatusPill value="awaiting_approval" />
                    )}
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                    <span className="font-mono-code text-zinc-400">{inc.primary_service}</span>
                    <span>·</span>
                    <span className="font-mono-code text-zinc-500">{inc.id.slice(0, 8)}</span>
                    <span>·</span>
                    <span className="tabular-nums">Opened {formatRelativeTime(inc.opened_at)}</span>
                  </div>
                </div>
                <div className="flex items-center gap-2.5">
                  <StatusPill value={inc.severity} showDot={false} />
                  <StatusPill value={inc.status} />
                  <ChevronRight className="h-4 w-4 text-zinc-600 transition group-hover:translate-x-0.5 group-hover:text-zinc-300" />
                </div>
              </Link>
            ))}
          </div>
        )}
      </Surface>

      <SheetDialog
        open={createOpen}
        title="Open Manual Incident"
        subtitle="Create an incident to run a live LangGraph investigation immediately."
        onClose={() => setCreateOpen(false)}
      >
        <div className="space-y-4 text-sm">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-zinc-400">Title</label>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full rounded-xl border border-white/[0.1] bg-black/30 px-3.5 py-2 text-sm text-white focus:border-[#0A84FF] focus:outline-none"
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-zinc-400">
                Primary Service
              </label>
              <select
                value={service}
                onChange={(e) => setService(e.target.value)}
                className="w-full rounded-xl border border-white/[0.1] bg-[#0c1018] px-3 py-2 text-sm text-white focus:border-[#0A84FF] focus:outline-none"
              >
                <option value="checkout-api">checkout-api</option>
                <option value="payments-service">payments-service</option>
                <option value="inventory-service">inventory-service</option>
                <option value="catalog-search-service">catalog-search-service</option>
                <option value="cart-service">cart-service</option>
                <option value="shipping-service">shipping-service</option>
                <option value="notifications-service">notifications-service</option>
                <option value="sim-db">sim-db</option>
              </select>
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-zinc-400">Severity</label>
              <select
                value={severity}
                onChange={(e) => setSeverity(e.target.value)}
                className="w-full rounded-xl border border-white/[0.1] bg-[#0c1018] px-3 py-2 text-sm text-white focus:border-[#0A84FF] focus:outline-none"
              >
                <option value="warning">warning</option>
                <option value="critical">critical</option>
                <option value="info">info</option>
              </select>
            </div>
          </div>
          {createMut.isError && (
            <Callout tone="error" title="Create failed" message={String(createMut.error)} />
          )}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={createMut.isPending || !title.trim()}
              onClick={() => createMut.mutate()}
            >
              {createMut.isPending ? "Opening…" : "Open Incident"}
            </Button>
          </div>
        </div>
      </SheetDialog>
    </div>
  );
}
