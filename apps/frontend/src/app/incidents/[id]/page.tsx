"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  ChevronLeft,
  Clock,
  ExternalLink,
  FileText,
  Lock,
  PhoneCall,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import {
  Button,
  Callout,
  ConfidenceBar,
  LifecycleStage,
  LifecycleStepper,
  MarkdownReport,
  SegmentedControl,
  SheetDialog,
  Skeleton,
  StatusPill,
  Surface,
  formatCountdown,
  formatRelativeTime,
  parseUtcMs,
} from "@/components/ui";
import { useOperator } from "@/components/providers";
import { api, ApiClientError } from "@/lib/api";
import type { RemediationProposalRecord } from "@/lib/types";

type DetailTab =
  | "summary"
  | "decisions"
  | "evidence"
  | "hypotheses"
  | "similar"
  | "remediation"
  | "execution"
  | "audit"
  | "postmortem";

export default function IncidentDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const queryClient = useQueryClient();
  const { operator, setOperator } = useOperator();
  const [activeTab, setActiveTab] = useState<DetailTab>("summary");
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [highlightedEv, setHighlightedEv] = useState<string | null>(null);
  const [toast, setToast] = useState<{
    tone: "success" | "error" | "info";
    title: string;
    message: string;
  } | null>(null);
  const [dialogState, setDialogState] = useState<{
    mode: "approve" | "reject";
    proposal: RemediationProposalRecord;
  } | null>(null);
  const [decisionReason, setDecisionReason] = useState("");
  const [dialogOperator, setDialogOperator] = useState(operator);

  // Live 1s clock for approval TTL countdown
  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const incidentQ = useQuery({
    queryKey: ["incident", id],
    queryFn: () => api.getIncident(id),
    refetchInterval: (q) => {
      const incStatus = q.state.data?.status;
      const runStatus = q.state.data?.latest_run_status;
      const active =
        (incStatus && ["open", "investigating", "awaiting_approval", "remediating"].includes(incStatus)) ||
        (runStatus && ["queued", "running", "awaiting_approval"].includes(runStatus));
      return active ? 1500 : false;
    },
  });

  const latestRunId = incidentQ.data?.latest_run_id || null;
  const runActive = Boolean(
    (incidentQ.data?.status &&
      ["investigating", "awaiting_approval", "remediating"].includes(incidentQ.data.status)) ||
      (incidentQ.data?.latest_run_status &&
        ["queued", "running", "awaiting_approval"].includes(incidentQ.data.latest_run_status)),
  );

  // Auto-refresh final artifacts when the incident settles into resolved/escalated
  const settledStatus = incidentQ.data?.status;
  useEffect(() => {
    if (settledStatus === "resolved" || settledStatus === "escalated") {
      queryClient.invalidateQueries({ queryKey: ["postmortem", id] });
      queryClient.invalidateQueries({ queryKey: ["executions", id] });
      queryClient.invalidateQueries({ queryKey: ["audit", id] });
      queryClient.invalidateQueries({ queryKey: ["remediation", id] });
      queryClient.invalidateQueries({ queryKey: ["run-steps", latestRunId] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
    }
  }, [settledStatus, id, latestRunId, queryClient]);

  const stepsQ = useQuery({
    queryKey: ["run-steps", latestRunId],
    queryFn: () => api.getRunSteps(latestRunId!),
    enabled: Boolean(latestRunId),
    refetchInterval: runActive ? 1500 : false,
  });

  const evidenceQ = useQuery({
    queryKey: ["evidence", id],
    queryFn: () => api.getEvidence(id),
    refetchInterval: runActive ? 2000 : false,
  });

  const hypothesesQ = useQuery({
    queryKey: ["hypotheses", id],
    queryFn: () => api.getHypotheses(id),
    refetchInterval: runActive ? 2000 : false,
  });

  const similarQ = useQuery({
    queryKey: ["similar", id],
    queryFn: () => api.getSimilar(id),
    refetchInterval: runActive ? 2500 : false,
  });

  const remediationQ = useQuery({
    queryKey: ["remediation", id],
    queryFn: () => api.getRemediation(id),
    refetchInterval: runActive ? 1500 : false,
  });

  const executionsQ = useQuery({
    queryKey: ["executions", id],
    queryFn: () => api.getExecutions(id),
    refetchInterval: runActive ? 1500 : false,
  });

  const auditQ = useQuery({
    queryKey: ["audit", id],
    queryFn: () => api.getAudit(id),
    refetchInterval: runActive ? 1500 : false,
  });

  const decisionsQ = useQuery({
    queryKey: ["decisions", id],
    queryFn: () => api.getDecisions(id),
    refetchInterval: runActive ? 2000 : false,
  });

  const callsQ = useQuery({
    queryKey: ["calls", id],
    queryFn: () => api.getIncidentCalls(id),
    refetchInterval: runActive ? 3000 : false,
  });

  const postmortemQ = useQuery({
    queryKey: ["postmortem", id],
    queryFn: () => api.getPostmortem(id),
    retry: false,
    refetchInterval: (q) =>
      !q.state.data && (runActive || settledStatus === "resolved" || settledStatus === "escalated")
        ? 2000
        : false,
  });

  const simStateQ = useQuery({
    queryKey: ["sim-state"],
    queryFn: api.getSimState,
    refetchInterval: 2500,
  });

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["incident", id] });
    queryClient.invalidateQueries({ queryKey: ["run-steps", latestRunId] });
    queryClient.invalidateQueries({ queryKey: ["evidence", id] });
    queryClient.invalidateQueries({ queryKey: ["hypotheses", id] });
    queryClient.invalidateQueries({ queryKey: ["similar", id] });
    queryClient.invalidateQueries({ queryKey: ["remediation", id] });
    queryClient.invalidateQueries({ queryKey: ["executions", id] });
    queryClient.invalidateQueries({ queryKey: ["decisions", id] });
    queryClient.invalidateQueries({ queryKey: ["calls", id] });
    queryClient.invalidateQueries({ queryKey: ["audit", id] });
    queryClient.invalidateQueries({ queryKey: ["postmortem", id] });
    queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
  };

  const investigateMut = useMutation({
    mutationFn: () => api.startInvestigation(id),
    onSuccess: (res) => {
      setToast({
        tone: "info",
        title: "Investigation started",
        message: `Agent run ${res.run_id.slice(0, 8)} is collecting live telemetry and correlating signals. It will pause at the Human Approval Gate before any remediation executes.`,
      });
      refreshAll();
    },
    onError: (err) => {
      const msg = err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err);
      setToast({ tone: "error", title: "Could not start investigation", message: msg });
    },
  });

  const rollbackMut = useMutation({
    mutationFn: (executionId: string) =>
      api.rollbackExecution(
        executionId,
        operator.trim() || "sre-operator",
        "Manual rollback requested from Incident Detail UI",
      ),
    onSuccess: (res) => {
      setToast({
        tone: res.rollback_status === "succeeded" ? "success" : "error",
        title:
          res.rollback_status === "succeeded"
            ? "Rollback succeeded"
            : "Rollback failed",
        message:
          res.rollback_status === "succeeded"
            ? "Pre-remediation working state has been restored."
            : "Rollback failed — inspect execution details and on-call alerts.",
      });
      refreshAll();
    },
    onError: (err) => {
      const msg = err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err);
      setToast({ tone: "error", title: "Rollback error", message: msg });
    },
  });

  const decisionMut = useMutation({
    mutationFn: async () => {
      if (!dialogState) return;
      const op = dialogOperator.trim();
      setOperator(op);
      if (dialogState.mode === "approve") {
        return api.approveProposal(dialogState.proposal.id, op, decisionReason);
      }
      return api.rejectProposal(dialogState.proposal.id, op, decisionReason);
    },
    onSuccess: () => {
      const approved = dialogState?.mode === "approve";
      setToast({
        tone: approved ? "info" : "info",
        title: approved ? "Approval recorded — executing remediation live" : "Proposal rejected",
        message: approved
          ? `Approved by ${dialogOperator.trim()}. Executing action on sim-controller, polling Prometheus for 3 healthy checks, and generating the postmortem automatically…`
          : `Rejected by ${dialogOperator.trim()}. Zero actions executed; generating postmortem…`,
      });
      setDialogState(null);
      setDecisionReason("");
      refreshAll();
    },
    onError: (err) => {
      const msg = err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err);
      setToast({ tone: "error", title: "Approval decision failed", message: msg });
    },
  });

  const regenPmMut = useMutation({
    mutationFn: () => api.regeneratePostmortem(id),
    onSuccess: () => {
      setToast({
        tone: "success",
        title: "Postmortem regenerated",
        message: "Updated Markdown assembled strictly from persisted database rows.",
      });
      queryClient.invalidateQueries({ queryKey: ["postmortem", id] });
    },
    onError: (err) => {
      const msg = err instanceof ApiClientError ? `${err.code}: ${err.message}` : String(err);
      setToast({ tone: "error", title: "Regeneration failed", message: msg });
    },
  });

  const jumpToEvidence = (evCode: string) => {
    setActiveTab("evidence");
    setHighlightedEv(evCode);
    window.setTimeout(() => {
      document.getElementById(`ev-${evCode}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 60);
    window.setTimeout(() => setHighlightedEv(null), 2600);
  };

  if (incidentQ.isLoading) {
    return (
      <div className="space-y-5">
        <Skeleton className="h-20" />
        <Skeleton className="h-24" />
        <Skeleton className="h-64" />
      </div>
    );
  }

  if (incidentQ.isError || !incidentQ.data) {
    return (
      <Callout
        tone="error"
        title="Incident could not be loaded"
        message={
          incidentQ.error instanceof ApiClientError
            ? `${incidentQ.error.code}: ${incidentQ.error.message}`
            : String(incidentQ.error)
        }
      />
    );
  }

  const inc = incidentQ.data;
  const evidenceList = evidenceQ.data?.evidence || [];
  const hypList = hypothesesQ.data?.hypotheses || [];
  const similarList = similarQ.data?.matches || [];
  const proposalList = remediationQ.data?.proposals || [];
  const execList = executionsQ.data?.executions || [];
  const auditList = auditQ.data?.audit || [];
  const stepList = stepsQ.data?.steps || [];

  const pendingProposal = proposalList.find((p) => {
    const expired = p.expires_at ? parseUtcMs(p.expires_at) <= nowMs : false;
    return p.status === "awaiting_approval" && p.policy_status === "accepted" && !expired;
  });

  const latestExec = execList[0] || null;
  const latestApproval = proposalList.find((p) => p.approval)?.approval || null;
  const isRunning = inc.latest_run_status === "running" || inc.latest_run_status === "queued";

  const lifecycleStages: LifecycleStage[] = [
    { key: "detect", label: "Detected", state: "done" },
    {
      key: "evidence",
      label: "Evidence",
      state: evidenceList.length > 0 ? "done" : isRunning ? "active" : "pending",
    },
    {
      key: "rag",
      label: "RAG Memory",
      state:
        similarList.length > 0 || hypList.length > 0
          ? "done"
          : isRunning && evidenceList.length > 0
            ? "active"
            : "pending",
    },
    {
      key: "rca",
      label: "Root Cause",
      state: hypList.length > 0 ? "done" : isRunning ? "active" : "pending",
    },
    {
      key: "hitl",
      label: "Human Gate",
      state: pendingProposal
        ? "paused"
        : latestApproval?.decision === "approved"
          ? "done"
          : latestApproval?.decision === "rejected"
            ? "failed"
            : "pending",
    },
    {
      key: "exec",
      label: "Execution",
      state: latestExec
        ? latestExec.status === "succeeded"
          ? "done"
          : "failed"
        : "pending",
    },
    {
      key: "verify",
      label: "Verified",
      state: latestExec?.verification
        ? latestExec.verification.recovered
          ? "done"
          : "failed"
        : "pending",
    },
  ];

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-2">
          <Link
            href="/incidents"
            className="inline-flex items-center gap-1 text-xs font-medium text-zinc-400 transition hover:text-white"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            All Incidents
          </Link>
          <h1 className="text-2xl font-semibold tracking-[-0.02em] text-white">{inc.title}</h1>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <StatusPill value={inc.severity} />
            <StatusPill value={inc.status} />
            <span className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 font-mono-code text-[11px] text-zinc-300">
              {inc.primary_service}
            </span>
            <span className="font-mono-code text-[11px] text-zinc-500">ID {inc.id.slice(0, 8)}</span>
            <span className="text-zinc-600">·</span>
            <span className="text-zinc-400 tabular-nums">
              Opened {formatRelativeTime(inc.opened_at)}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={refreshAll}>
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </Button>
          <Button
            variant="primary"
            disabled={investigateMut.isPending || isRunning}
            onClick={() => investigateMut.mutate()}
          >
            <Play className="h-3.5 w-3.5" />
            {isRunning
              ? "Investigating…"
              : investigateMut.isPending
                ? "Starting…"
                : latestRunId
                  ? "Re-run Investigation"
                  : "Run Investigation"}
          </Button>
        </div>
      </div>

      {toast && (
        <Callout
          tone={toast.tone}
          title={toast.title}
          message={toast.message}
          onDismiss={() => setToast(null)}
        />
      )}

      {/* Lifecycle Stepper */}
      <Surface className="px-6 py-4">
        <LifecycleStepper stages={lifecycleStages} />
      </Surface>

      {/* Live Target Microservice Telemetry Bar */}
      {simStateQ.data?.services && (
        <Surface className="flex flex-wrap items-center justify-between gap-3 px-5 py-3">
          <div className="flex items-center gap-3">
            <span className="text-xs font-medium text-zinc-400">Live Microservice State</span>
            <Link
              href="/observability"
              className="text-[11px] font-medium text-[#64D2FF] hover:underline"
            >
              Open Glass Box →
            </Link>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            {(["checkout-api", "payments-service", "inventory-service", "sim-db"] as const).map(
              (svc) => {
                const st = simStateQ.data?.services[svc];
                const faults = Object.keys(st?.active_faults || {});
                const bad = faults.length > 0;
                return (
                  <div
                    key={svc}
                    className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono-code text-[11px] ${
                      bad
                        ? "border-[#FF453A]/40 bg-[#FF453A]/15 text-[#FFB4AF]"
                        : "border-white/[0.08] bg-white/[0.03] text-zinc-300"
                    }`}
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        bad ? "bg-[#FF453A] animate-beacon" : "bg-[#30D158]"
                      }`}
                    />
                    <span>{svc}</span>
                    <span className="text-zinc-500">{st?.version}</span>
                    {bad && <span className="font-semibold text-[#FF6961]">({faults.join(",")})</span>}
                  </div>
                );
              },
            )}
          </div>
        </Surface>
      )}

      {/* LIVE REMEDIATION & RECOVERY PROGRESS CARD */}
      {inc.status === "remediating" && (
        <Surface highlight="blue" className="p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex h-9 w-9 items-center justify-center rounded-2xl border border-[#0A84FF]/40 bg-[#0A84FF]/20 text-[#64D2FF]">
                <RefreshCw className="h-4 w-4 animate-spin" />
              </div>
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Executing Approved Remediation &amp; Verifying Recovery…
                </h2>
                <p className="mt-0.5 text-xs text-zinc-300">
                  {execList.length === 0
                    ? "Step 1/3 · Running approved action via sim-controller…"
                    : !execList[0]?.verification
                      ? "Step 2/3 · Action succeeded — waiting for 3 consecutive healthy Prometheus checks…"
                      : "Step 3/3 · Recovery verified — finalizing Postmortem & audit trail…"}
                </p>
              </div>
            </div>
            <Link
              href="/observability"
              className="rounded-full border border-[#0A84FF]/40 bg-[#0A84FF]/15 px-3.5 py-1.5 text-xs font-medium text-[#64D2FF] transition hover:bg-[#0A84FF]/25"
            >
              Watch Live Charts &amp; Traces →
            </Link>
          </div>
        </Surface>
      )}

      {/* FRONT-AND-CENTER HUMAN-IN-THE-LOOP APPROVAL GATE (PAUSED) */}
      {pendingProposal && (
        <Surface highlight="amber" className="p-6">
          <div className="flex flex-wrap items-start justify-between gap-4 border-b border-white/[0.08] pb-4">
            <div className="flex items-start gap-3">
              <div className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-[#FF9F0A]/40 bg-[#FF9F0A]/20 text-[#FFD060]">
                <ShieldAlert className="h-5 w-5 animate-beacon" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-base font-semibold tracking-tight text-white">
                    Paused at Human Gate — Review Solution &amp; Approve
                  </h2>
                  <StatusPill value="awaiting_approval" />
                </div>
                <p className="mt-1 text-xs text-[#FFE0A3]/90">
                  The agent completed investigation and matched historical memory, then paused at a
                  LangGraph interrupt. Nothing executes until you click Approve &amp; Execute.
                </p>
              </div>
            </div>
            {pendingProposal.expires_at && (
              <div className="inline-flex items-center gap-1.5 rounded-full border border-[#FF9F0A]/35 bg-black/30 px-3 py-1 font-mono-code text-xs text-[#FFD060] tabular-nums">
                <Clock className="h-3.5 w-3.5" />
                {formatCountdown(pendingProposal.expires_at, nowMs)}
              </div>
            )}
          </div>

          {/* 3-Column Story: Diagnosis -> Historical Record -> Proposed Remedy */}
          <div className="mt-4 grid gap-4 md:grid-cols-3">
            {/* 1. Root Cause Diagnosis */}
            <div className="rounded-xl border border-white/[0.08] bg-black/30 p-4">
              <div className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
                1. Diagnosed Root Cause
              </div>
              {hypList[0] ? (
                <>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <StatusPill value={hypList[0].category} />
                    <span className="font-mono-code text-xs text-[#64B5FF]">
                      {hypList[0].culprit_service}
                    </span>
                  </div>
                  <p className="mt-2 text-xs leading-relaxed text-zinc-200">
                    {hypList[0].statement}
                  </p>
                  <div className="mt-2.5">
                    <ConfidenceBar
                      score={hypList[0].confidence}
                      level={hypList[0].confidence_level}
                    />
                  </div>
                </>
              ) : (
                <p className="mt-2 text-xs text-zinc-400">See Hypotheses tab for details.</p>
              )}
            </div>

            {/* 2. Closest Historical Incident Record (RAG) */}
            <div className="rounded-xl border border-white/[0.08] bg-black/30 p-4">
              <div className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
                2. Similar Past Record (RAG)
              </div>
              {similarList[0] ? (
                <>
                  <div className="mt-2 flex items-center justify-between gap-2">
                    <span className="font-mono-code text-xs font-semibold text-[#64B5FF]">
                      {similarList[0].slug}
                    </span>
                    <span className="font-mono-code text-[11px] text-zinc-400 tabular-nums">
                      score {similarList[0].score.toFixed(4)}
                    </span>
                  </div>
                  <div className="mt-1.5 text-xs font-medium text-white">{similarList[0].title}</div>
                  <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">
                    Past fix: {similarList[0].resolution}
                  </p>
                </>
              ) : (
                <p className="mt-2 text-xs text-zinc-400">No close historical match retrieved.</p>
              )}
            </div>

            {/* 3. Proposed Remedy */}
            <div className="rounded-xl border border-[#FF9F0A]/30 bg-black/40 p-4">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-[#FFD060]">
                  3. Proposed Remedy
                </span>
                <StatusPill value={pendingProposal.risk_level} showDot={false} />
              </div>
              <div className="mt-2 font-mono-code text-sm font-semibold text-white">
                {pendingProposal.action_type}
              </div>
              <div className="mt-0.5 font-mono-code text-xs text-[#64B5FF]">
                → {pendingProposal.target_service}
              </div>
              <pre className="mt-2 overflow-x-auto rounded-lg bg-white/[0.05] px-2.5 py-1.5 font-mono-code text-[11px] text-zinc-200">
                {JSON.stringify(pendingProposal.params)}
              </pre>
              <p className="mt-2 text-xs text-zinc-300">{pendingProposal.expected_outcome}</p>
              <div className="mt-2 flex items-center gap-1 font-mono-code text-[10px] text-zinc-500">
                <Lock className="h-3 w-3" />
                SHA-256 {pendingProposal.params_hash.slice(0, 14)}… · Rollback:{" "}
                {pendingProposal.rollback_plan}
              </div>
            </div>
          </div>

          <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
            <div className="text-xs text-zinc-400">
              Approving runs <span className="font-mono-code text-white">{pendingProposal.action_type}</span>{" "}
              via <span className="font-mono-code text-zinc-300">sim-controller</span>, verifies live
              recovery metrics, and writes the postmortem under operator{" "}
              <span className="font-mono-code text-white">{operator || "unset"}</span>.
            </div>
            <div className="flex items-center gap-2.5">
              <Button
                variant="danger"
                size="md"
                onClick={() => {
                  setDialogOperator(operator);
                  setDialogState({ mode: "reject", proposal: pendingProposal });
                }}
              >
                <XCircle className="h-4 w-4" />
                Reject Proposal
              </Button>
              <Button
                variant="success"
                size="md"
                onClick={() => {
                  setDialogOperator(operator);
                  setDialogState({ mode: "approve", proposal: pendingProposal });
                }}
              >
                <CheckCircle2 className="h-4 w-4" />
                Approve &amp; Execute
              </Button>
            </div>
          </div>
        </Surface>
      )}

      {/* CLOSED-LOOP OUTCOME CARD (AFTER APPROVAL & EXECUTION) */}
      {!pendingProposal && latestExec && (
        <Surface
          highlight={
            latestExec.verification
              ? latestExec.verification.recovered
                ? "green"
                : "red"
              : "blue"
          }
          className="p-6"
        >
          <div className="flex flex-wrap items-start justify-between gap-4 border-b border-white/[0.08] pb-4">
            <div className="flex items-start gap-3">
              <div
                className={`mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border ${
                  latestExec.verification?.recovered
                    ? "border-[#30D158]/40 bg-[#30D158]/20 text-[#5CE17E]"
                    : "border-[#FF453A]/40 bg-[#FF453A]/20 text-[#FF6961]"
                }`}
              >
                <ShieldCheck className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-semibold tracking-tight text-white">
                  {latestExec.verification?.recovered
                    ? "Human Approved → Remedy Executed → Recovery Verified"
                    : "Human Approved → Remedy Executed → Recovery Not Verified"}
                </h2>
                <p className="mt-0.5 text-xs text-zinc-300">
                  {latestApproval
                    ? `Approved by ${latestApproval.operator} (${formatRelativeTime(latestApproval.decided_at)})`
                    : "Executed approved remediation"}
                  {" · "}
                  <span className="font-mono-code text-white">
                    {latestExec.action_type} → {latestExec.target_service}
                  </span>
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              {latestExec.status === "succeeded" && latestExec.rollback_status === "none" && (
                <Button
                  variant="danger"
                  size="sm"
                  disabled={rollbackMut.isPending}
                  onClick={() => rollbackMut.mutate(latestExec.id)}
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  {rollbackMut.isPending ? "Rolling back…" : "Rollback"}
                </Button>
              )}
              <Button variant="secondary" size="sm" onClick={() => setActiveTab("execution")}>
                View Verification Checks
              </Button>
              <Button variant="primary" size="sm" onClick={() => setActiveTab("postmortem")}>
                <FileText className="h-3.5 w-3.5" />
                Read Postmortem
              </Button>
            </div>
          </div>
          {latestExec.verification && (
            <p className="mt-3 text-xs leading-relaxed text-zinc-200">
              {latestExec.verification.summary}
            </p>
          )}
        </Surface>
      )}

      {/* REJECTED DECISION CARD */}
      {!pendingProposal && !latestExec && latestApproval?.decision === "rejected" && (
        <Surface highlight="red" className="p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-white">
                Proposal Rejected at Human Gate by {latestApproval.operator}
              </h2>
              <p className="mt-0.5 text-xs text-zinc-300">
                Zero remediation actions were executed. Reason:{" "}
                {latestApproval.reason || "Operator chose manual intervention."}
              </p>
            </div>
            <Button variant="secondary" size="sm" onClick={() => setActiveTab("postmortem")}>
              Read Postmortem
            </Button>
          </div>
        </Surface>
      )}

      {/* ESCALATED / NO-PROPOSAL EXPLANATION CARD */}
      {!pendingProposal &&
        !latestExec &&
        latestApproval?.decision !== "rejected" &&
        inc.latest_run_status === "escalated" && (
          <Surface className="border-white/[0.12] p-5">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <h2 className="text-sm font-semibold text-white">
                    Escalated Safely — No Automated Remedy Proposed
                  </h2>
                  <StatusPill value="escalated" />
                </div>
                <p className="max-w-2xl text-xs leading-relaxed text-zinc-400">
                  {hypList[0]?.category === "unknown"
                    ? "Live metrics, logs, and traces did not show an active fault (root cause: unknown), so the safety policy refused to guess an action. Trigger a fault in the Fault Simulator on Overview first, then click Re-run Investigation to see the agent propose a remedy and pause at the Human Gate."
                    : "No proposed remediation passed the deterministic allowlist policy engine. Inspect the Remediation and Audit Trail tabs for exact policy reasons."}
                </p>
              </div>
              <Link href="/">
                <Button variant="secondary" size="sm">
                  Open Fault Simulator
                </Button>
              </Link>
            </div>
          </Surface>
        )}

      {/* Live Agent Step Trace */}
      {latestRunId && stepList.length > 0 && (
        <Surface className="px-5 py-3.5">
          <div className="mb-2.5 flex items-center justify-between">
            <div className="flex items-center gap-2 text-xs font-medium text-zinc-400">
              <span>Agent Trace</span>
              <span className="font-mono-code text-zinc-500">{latestRunId.slice(0, 8)}</span>
              {runActive && (
                <span className="inline-flex items-center gap-1 text-[11px] text-[#64B5FF]">
                  <span className="h-1.5 w-1.5 rounded-full bg-[#0A84FF] animate-beacon" />
                  Live
                </span>
              )}
            </div>
            <StatusPill value={stepsQ.data?.status || inc.latest_run_status || "running"} />
          </div>
          <div className="flex flex-wrap gap-1.5">
            {stepList.map((s) => (
              <div
                key={s.id}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/[0.07] bg-white/[0.03] px-2.5 py-1 text-[11px]"
              >
                <span className="font-mono-code text-zinc-200">{s.node}</span>
                <span className="font-mono-code text-zinc-500 tabular-nums">{s.latency_ms}ms</span>
              </div>
            ))}
          </div>
        </Surface>
      )}

      {/* Segmented Tabs */}
      <SegmentedControl<DetailTab>
        value={activeTab}
        onChange={setActiveTab}
        options={[
          { id: "summary", label: "Overview" },
          { id: "decisions", label: "Decision Logs", badge: (decisionsQ.data?.decisions || []).length },
          { id: "evidence", label: "Evidence", badge: evidenceList.length },
          { id: "hypotheses", label: "Hypotheses", badge: hypList.length },
          { id: "similar", label: "Similar Cases", badge: similarList.length },
          { id: "remediation", label: "Remediation", badge: proposalList.length },
          { id: "execution", label: "Execution & Recovery", badge: execList.length },
          { id: "audit", label: "Audit Trail", badge: auditList.length },
          { id: "postmortem", label: "Postmortem" },
        ]}
      />

      {/* TAB: Decision Logs */}
      {activeTab === "decisions" && (
        <div className="space-y-4">
          <Surface className="p-5">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.08] pb-3">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Observable Decision Timeline
                </h2>
                <p className="mt-0.5 text-xs text-zinc-400">
                  Why the AI chose each action, rejected alternatives, policy checks, and direct links to Langfuse &amp; Grafana traces.
                </p>
              </div>
              <span className="font-mono-code text-xs text-zinc-400">
                {(decisionsQ.data?.decisions || []).length} recorded decisions
              </span>
            </div>

            {(decisionsQ.data?.decisions || []).length === 0 ? (
              <p className="py-8 text-center text-xs text-zinc-400">
                No decision logs recorded yet. Run an investigation to capture observable AI and policy decisions.
              </p>
            ) : (
              <div className="mt-4 space-y-3">
                {(decisionsQ.data?.decisions || []).map((d, idx) => (
                  <div
                    key={d.id}
                    className="rounded-xl border border-white/[0.08] bg-[#0A0A0C] p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded bg-white/[0.08] px-1.5 py-0.5 font-mono-code text-[10px] text-zinc-300">
                          Step {idx + 1}
                        </span>
                        <span className="font-mono-code text-xs font-semibold text-white">
                          {d.stage}
                        </span>
                        <StatusPill value={d.policy_status === "accepted" ? "resolved" : d.policy_status === "rejected" ? "escalated" : "open"} />
                      </div>
                      <div className="flex items-center gap-3 text-xs">
                        <span className="font-mono-code text-zinc-300 tabular-nums">
                          Confidence: {Math.round((d.confidence || 0) * 100)}%
                        </span>
                        {d.created_at && (
                          <span className="text-zinc-500">{formatRelativeTime(d.created_at)}</span>
                        )}
                      </div>
                    </div>

                    <div className="mt-2 font-mono-code text-xs font-semibold text-[#F5F5F7]">
                      Chosen: {d.chosen_action}
                    </div>
                    {d.rationale && (
                      <p className="mt-1 text-xs leading-relaxed text-zinc-300">{d.rationale}</p>
                    )}

                    {d.rejected_options && d.rejected_options.length > 0 && (
                      <div className="mt-3 rounded-lg border border-white/[0.06] bg-white/[0.02] p-2.5">
                        <div className="text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
                          Rejected / Alternative Options
                        </div>
                        <ul className="mt-1.5 space-y-1 text-xs text-zinc-400">
                          {d.rejected_options.map((opt, oi) => (
                            <li key={oi} className="flex flex-wrap items-baseline gap-2">
                              <span className="font-mono-code text-zinc-200">
                                {opt.option || "option"}
                              </span>
                              <span>— {opt.reason || "Not selected"}</span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {d.policy_reasons && d.policy_reasons.length > 0 && (
                      <div className="mt-2 text-xs text-[#FF6961]">
                        Policy checks: {d.policy_reasons.join("; ")}
                      </div>
                    )}

                    <div className="mt-3 flex flex-wrap items-center gap-3 text-xs">
                      {d.langfuse_url && (
                        <a
                          href={d.langfuse_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 rounded-md border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 font-medium text-zinc-200 hover:bg-white/[0.08]"
                        >
                          Langfuse Trace
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                      {d.grafana_url && (
                        <a
                          href={d.grafana_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 rounded-md border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 font-medium text-zinc-200 hover:bg-white/[0.08]"
                        >
                          Grafana / Tempo Trace
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Surface>

          {/* Twilio On-Call Phone Alerts */}
          <Surface className="p-5">
            <div className="flex items-center justify-between border-b border-white/[0.08] pb-3">
              <div className="flex items-center gap-2">
                <PhoneCall className="h-4 w-4 text-zinc-300" />
                <h3 className="text-sm font-semibold text-white">Twilio On-Call Voice Alerts</h3>
              </div>
              <span className="font-mono-code text-xs text-zinc-400">
                {(callsQ.data?.calls || []).length} call records
              </span>
            </div>
            {(callsQ.data?.calls || []).length === 0 ? (
              <p className="py-6 text-center text-xs text-zinc-400">
                No outbound voice calls triggered for this incident.
              </p>
            ) : (
              <div className="mt-3 space-y-2">
                {(callsQ.data?.calls || []).map((c) => (
                  <div
                    key={c.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/[0.06] bg-[#0A0A0C] px-3 py-2 text-xs"
                  >
                    <div>
                      <span className="font-mono-code font-semibold text-white">
                        {c.trigger_reason}
                      </span>
                      <span className="ml-2 text-zinc-400">→ {c.to_number}</span>
                      {c.dtmf_digit && (
                        <span className="ml-2 rounded bg-white/[0.08] px-1.5 py-0.5 font-mono-code text-[10px] text-[#30D158]">
                          Keypad: {c.dtmf_digit === "1" ? "1 (Approve)" : "2 (Acknowledge)"}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2">
                      <StatusPill value={c.status} showDot={false} />
                      {c.created_at && (
                        <span className="text-zinc-500">{formatRelativeTime(c.created_at)}</span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Surface>
        </div>
      )}

      {/* TAB: Overview */}
      {activeTab === "summary" && (
        <div className="grid gap-5 md:grid-cols-2">
          <Surface className="p-5">
            <h2 className="mb-3 text-sm font-semibold text-white">Top Root-Cause Finding</h2>
            {hypList.length === 0 ? (
              <p className="text-xs text-zinc-400">
                No investigation completed yet. Click <strong className="text-white">Run Investigation</strong> above.
              </p>
            ) : (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <StatusPill value={hypList[0].category} />
                    <span className="font-mono-code text-xs text-[#64B5FF]">
                      {hypList[0].culprit_service}
                    </span>
                  </div>
                  <ConfidenceBar
                    score={hypList[0].confidence}
                    level={hypList[0].confidence_level}
                  />
                </div>
                <p className="text-sm leading-relaxed text-zinc-200">{hypList[0].statement}</p>
                <div className="flex flex-wrap items-center gap-1.5 pt-1">
                  <span className="text-[11px] text-zinc-500">Evidence:</span>
                  {hypList[0].supporting_evidence_ids.map((eid) => (
                    <button
                      key={eid}
                      type="button"
                      onClick={() => jumpToEvidence(eid)}
                      className="rounded-md border border-[#0A84FF]/35 bg-[#0A84FF]/15 px-2 py-0.5 font-mono-code text-[11px] text-[#7CC4FF] transition hover:bg-[#0A84FF]/25"
                    >
                      {eid}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </Surface>

          <Surface className="p-5">
            <h2 className="mb-3 text-sm font-semibold text-white">Triggering Alerts &amp; Activity</h2>
            {inc.alerts.length > 0 && (
              <div className="mb-4 space-y-2">
                {inc.alerts.map((a) => (
                  <div
                    key={a.id}
                    className="flex items-center justify-between rounded-xl border border-white/[0.07] bg-white/[0.03] px-3.5 py-2.5 text-xs"
                  >
                    <span className="font-mono-code font-medium text-white">{a.alert_name}</span>
                    <StatusPill value={a.status} />
                  </div>
                ))}
              </div>
            )}
            <div className="space-y-2">
              {auditList.slice(-6).map((a) => (
                <div
                  key={a.id}
                  className="flex items-center justify-between border-b border-white/[0.05] pb-2 text-xs last:border-0"
                >
                  <div>
                    <span className="font-mono-code text-zinc-200">{a.event}</span>
                    <span className="ml-2 text-zinc-500">by {a.actor}</span>
                  </div>
                  <span className="font-mono-code text-[11px] text-zinc-500 tabular-nums">
                    {formatRelativeTime(a.ts)}
                  </span>
                </div>
              ))}
            </div>
          </Surface>
        </div>
      )}

      {/* TAB: Evidence */}
      {activeTab === "evidence" && (
        <div className="space-y-3">
          {evidenceList.length === 0 ? (
            <Surface className="p-8 text-center text-sm text-zinc-400">
              No telemetry evidence collected yet. Click Run Investigation to gather live metrics, logs, and traces.
            </Surface>
          ) : (
            evidenceList.map((ev) => (
              <Surface
                key={ev.db_id}
                highlight={highlightedEv === ev.id ? "blue" : "none"}
                className="scroll-mt-24 p-5"
              >
                <div id={`ev-${ev.id}`} className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="rounded-lg border border-[#0A84FF]/40 bg-[#0A84FF]/15 px-2 py-0.5 font-mono-code text-xs font-semibold text-[#7CC4FF]">
                      {ev.id}
                    </span>
                    <StatusPill value={ev.source} showDot={false} />
                    <span className="font-mono-code text-xs text-zinc-300">{ev.template_id}</span>
                  </div>
                  <span className="font-mono-code text-[11px] text-zinc-500 tabular-nums">
                    {formatRelativeTime(ev.retrieved_at)}
                  </span>
                </div>
                <p className="mt-2.5 text-sm text-zinc-100">{ev.summary}</p>
                {ev.query && (
                  <pre className="mt-2.5 overflow-x-auto rounded-xl border border-white/[0.06] bg-black/35 px-3.5 py-2.5 font-mono-code text-[11px] text-zinc-400">
                    {ev.query}
                  </pre>
                )}
              </Surface>
            ))
          )}
        </div>
      )}

      {/* TAB: Hypotheses */}
      {activeTab === "hypotheses" && (
        <div className="space-y-4">
          {hypList.length === 0 ? (
            <Surface className="p-8 text-center text-sm text-zinc-400">
              No validated hypotheses yet.
            </Surface>
          ) : (
            hypList.map((h) => (
              <Surface key={h.id} className="space-y-3 p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <span className="font-mono-code text-xs text-zinc-500">#{h.rank}</span>
                    <StatusPill value={h.category} />
                    <span className="font-mono-code text-xs font-medium text-[#64B5FF]">
                      {h.culprit_service}
                    </span>
                  </div>
                  <div className="flex items-center gap-3">
                    <StatusPill value={h.confidence_level} showDot={false} />
                    <ConfidenceBar score={h.confidence} level={h.confidence_level} />
                  </div>
                </div>
                <p className="text-sm leading-relaxed text-zinc-100">{h.statement}</p>
                <div className="flex flex-wrap items-center gap-1.5 pt-1 text-xs">
                  <span className="text-zinc-400">Cited live evidence:</span>
                  {h.supporting_evidence_ids.length === 0 ? (
                    <span className="text-zinc-500">none</span>
                  ) : (
                    h.supporting_evidence_ids.map((eid) => (
                      <button
                        key={eid}
                        type="button"
                        onClick={() => jumpToEvidence(eid)}
                        className="rounded-md border border-[#0A84FF]/35 bg-[#0A84FF]/15 px-2 py-0.5 font-mono-code text-[11px] text-[#7CC4FF] hover:bg-[#0A84FF]/25"
                      >
                        {eid}
                      </button>
                    ))
                  )}
                </div>
                {h.historical_support_ids.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 text-xs">
                    <span className="text-zinc-400">Historical prior cases:</span>
                    {h.historical_support_ids.map((hid) => (
                      <span
                        key={hid}
                        className="rounded-md border border-white/[0.1] bg-white/[0.05] px-2 py-0.5 font-mono-code text-[11px] text-zinc-300"
                      >
                        {hid}
                      </span>
                    ))}
                  </div>
                )}
                {h.missing_evidence.length > 0 && (
                  <div className="rounded-xl border border-[#FF9F0A]/25 bg-[#FF9F0A]/[0.06] px-3.5 py-2.5 text-xs text-[#FFD899]">
                    <span className="font-medium">Missing evidence: </span>
                    {h.missing_evidence.join(" · ")}
                  </div>
                )}
              </Surface>
            ))
          )}
        </div>
      )}

      {/* TAB: Similar Cases (RAG) */}
      {activeTab === "similar" && (
        <div className="space-y-3">
          <Callout
            tone="info"
            title="Synthetic Historical Memory (Non-Authoritative Context)"
            message="Retrieved via local fastembed (BAAI/bge-small-en-v1.5) Hybrid RRF search. Prior cases guide investigation but are never treated as live evidence."
          />
          {similarList.length === 0 ? (
            <Surface className="p-8 text-center text-sm text-zinc-400">
              No similar historical incidents retrieved yet.
            </Surface>
          ) : (
            similarList.map((m) => (
              <Surface key={m.historical_incident_id} className="p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono-code text-xs font-semibold text-[#64B5FF]">
                      {m.slug}
                    </span>
                    <StatusPill value={m.root_cause_category} showDot={false} />
                    <span className="font-mono-code text-xs text-zinc-400">{m.culprit_service}</span>
                  </div>
                  <span className="rounded-full border border-white/[0.08] bg-white/[0.04] px-2.5 py-0.5 font-mono-code text-[11px] text-zinc-300 tabular-nums">
                    RRF {m.score.toFixed(4)}
                  </span>
                </div>
                <div className="mt-2 text-sm font-medium text-white">{m.title}</div>
                <p className="mt-1 text-xs leading-relaxed text-zinc-400">
                  Prior resolution: {m.resolution}
                </p>
              </Surface>
            ))
          )}
        </div>
      )}

      {/* TAB: Remediation History & Controls */}
      {activeTab === "remediation" && (
        <div className="space-y-4">
          {proposalList.length === 0 ? (
            <Surface className="p-8 text-center text-sm text-zinc-400">
              No remediation proposals created for this incident yet.
            </Surface>
          ) : (
            proposalList.map((p) => {
              const expired = p.expires_at ? parseUtcMs(p.expires_at) <= nowMs : false;
              const canDecide =
                p.status === "awaiting_approval" && !expired && p.policy_status === "accepted";
              return (
                <Surface
                  key={p.id}
                  highlight={canDecide ? "amber" : "none"}
                  className="space-y-4 p-5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono-code text-sm font-semibold text-white">
                        {p.action_type}
                      </span>
                      <span className="text-zinc-500">→</span>
                      <span className="font-mono-code text-xs text-[#64B5FF]">
                        {p.target_service}
                      </span>
                      <StatusPill value={p.risk_level} showDot={false} />
                      <StatusPill
                        value={expired && p.status === "awaiting_approval" ? "expired" : p.status}
                      />
                    </div>
                    <span className="font-mono-code text-[11px] text-zinc-500">
                      hash {p.params_hash.slice(0, 12)}
                    </span>
                  </div>

                  <div className="grid gap-3 md:grid-cols-2 text-xs">
                    <pre className="rounded-xl border border-white/[0.06] bg-black/35 p-3 font-mono-code text-zinc-200">
                      {JSON.stringify(p.params, null, 2)}
                    </pre>
                    <div className="space-y-1.5 text-zinc-300">
                      <div>
                        <span className="text-zinc-500">Rationale:</span> {p.rationale}
                      </div>
                      <div>
                        <span className="text-zinc-500">Expected outcome:</span> {p.expected_outcome}
                      </div>
                      <div>
                        <span className="text-zinc-500">Rollback plan:</span> {p.rollback_plan}
                      </div>
                    </div>
                  </div>

                  {p.policy_status === "rejected" && (
                    <Callout
                      tone="error"
                      title="Blocked by deterministic policy engine"
                      message={p.policy_reasons.join("; ")}
                    />
                  )}

                  {p.approval ? (
                    <Callout
                      tone={p.approval.decision === "approved" ? "success" : "warning"}
                      title={`${p.approval.decision.toUpperCase()} by ${p.approval.operator}`}
                      message={p.approval.reason || "No additional justification recorded."}
                    />
                  ) : (
                    <div className="flex flex-wrap items-center gap-2.5">
                      <Button
                        variant="success"
                        disabled={!canDecide}
                        onClick={() => {
                          setDialogOperator(operator);
                          setDialogState({ mode: "approve", proposal: p });
                        }}
                      >
                        <CheckCircle2 className="h-4 w-4" />
                        Approve &amp; Execute
                      </Button>
                      <Button
                        variant="danger"
                        disabled={!canDecide}
                        onClick={() => {
                          setDialogOperator(operator);
                          setDialogState({ mode: "reject", proposal: p });
                        }}
                      >
                        <XCircle className="h-4 w-4" />
                        Reject
                      </Button>
                    </div>
                  )}
                </Surface>
              );
            })
          )}
        </div>
      )}

      {/* TAB: Execution & Recovery */}
      {activeTab === "execution" && (
        <div className="space-y-4">
          {execList.length === 0 ? (
            <Surface className="p-8 text-center text-sm text-zinc-400">
              No remediations have been executed yet. Approved actions will appear here along with live recovery checks.
            </Surface>
          ) : (
            execList.map((ex) => (
              <Surface
                key={ex.id}
                highlight={
                  ex.verification
                    ? ex.verification.recovered
                      ? "green"
                      : "red"
                    : "none"
                }
                className="space-y-4 p-5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono-code text-sm font-semibold text-white">
                      {ex.action_type}
                    </span>
                    <span className="font-mono-code text-xs text-[#64B5FF]">
                      {ex.target_service}
                    </span>
                    <StatusPill value={ex.status} />
                    {ex.rollback_status && ex.rollback_status !== "none" && (
                      <StatusPill value={`rollback:${ex.rollback_status}`} showDot={false} />
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    {ex.status === "succeeded" && ex.rollback_status === "none" && (
                      <Button
                        variant="danger"
                        size="sm"
                        disabled={rollbackMut.isPending}
                        onClick={() => rollbackMut.mutate(ex.id)}
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        {rollbackMut.isPending ? "Rolling back…" : "Rollback"}
                      </Button>
                    )}
                    <span className="font-mono-code text-[11px] text-zinc-500">
                      idempotency {ex.idempotency_key.slice(0, 14)}
                    </span>
                  </div>
                </div>
                {ex.previous_state && Object.keys(ex.previous_state).length > 0 && (
                  <div className="rounded-lg border border-white/[0.06] bg-black/25 p-3 text-xs">
                    <div className="font-medium text-zinc-400">Saved Pre-Fix Working State</div>
                    <pre className="mt-1 overflow-x-auto font-mono-code text-[11px] text-zinc-300">
                      {JSON.stringify(ex.previous_state)}
                    </pre>
                  </div>
                )}
                {ex.rollback_status === "succeeded" && (
                  <Callout
                    tone="info"
                    title="Rolled Back to Saved Working State"
                    message={String(
                      (ex.rollback_result as { reason?: string })?.reason ||
                        "Previous state restored.",
                    )}
                  />
                )}
                {ex.rollback_status === "failed" && (
                  <Callout
                    tone="error"
                    title="Rollback Failed"
                    message={String(
                      (ex.rollback_result as { error?: string })?.error ||
                        "Failed to restore previous state.",
                    )}
                  />
                )}
                {ex.error && <Callout tone="error" title="Execution error" message={ex.error} />}
                {ex.verification && (
                  <div className="rounded-xl border border-white/[0.08] bg-black/30 p-4 text-xs">
                    <div className="flex items-center gap-2 font-semibold text-white">
                      <ShieldCheck
                        className={`h-4 w-4 ${
                          ex.verification.recovered ? "text-[#30D158]" : "text-[#FF453A]"
                        }`}
                      />
                      {ex.verification.recovered
                        ? "Recovery Verified from Live Metrics"
                        : "Recovery Not Verified"}
                    </div>
                    <p className="mt-1 text-zinc-300">{ex.verification.summary}</p>
                    <div className="mt-2 font-mono-code text-[11px] text-zinc-400 tabular-nums">
                      Polls: {ex.verification.checks.length} · Consecutive healthy:{" "}
                      {ex.verification.consecutive_healthy}/3
                    </div>
                  </div>
                )}
              </Surface>
            ))
          )}
        </div>
      )}

      {/* TAB: Audit Trail */}
      {activeTab === "audit" && (
        <Surface className="overflow-hidden">
          {auditList.length === 0 ? (
            <div className="p-8 text-center text-sm text-zinc-400">No audit entries recorded.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-white/[0.08] text-[11px] uppercase tracking-wider text-zinc-500">
                  <tr>
                    <th className="px-4 py-3">#</th>
                    <th className="px-4 py-3">Time</th>
                    <th className="px-4 py-3">Event</th>
                    <th className="px-4 py-3">Actor</th>
                    <th className="px-4 py-3">Payload</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.05] font-mono-code">
                  {auditList.map((row) => (
                    <tr key={row.id} className="hover:bg-white/[0.02]">
                      <td className="px-4 py-2.5 text-zinc-500 tabular-nums">{row.id}</td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-zinc-400 tabular-nums">
                        {formatRelativeTime(row.ts)}
                      </td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-[#7CC4FF]">{row.event}</td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-zinc-200">
                        {row.actor}{" "}
                        <span className="text-zinc-500">({row.actor_type})</span>
                      </td>
                      <td className="max-w-md truncate px-4 py-2.5 text-zinc-400">
                        {JSON.stringify(row.payload)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Surface>
      )}

      {/* TAB: Postmortem */}
      {activeTab === "postmortem" && (
        <Surface className="p-6">
          <div className="mb-5 flex items-center justify-between border-b border-white/[0.08] pb-4">
            <div className="flex items-center gap-2">
              <FileText className="h-4 w-4 text-[#0A84FF]" />
              <h2 className="text-sm font-semibold text-white">
                Incident Postmortem {postmortemQ.data ? `· v${postmortemQ.data.version}` : ""}
              </h2>
            </div>
            <Button
              variant="secondary"
              size="sm"
              disabled={regenPmMut.isPending}
              onClick={() => regenPmMut.mutate()}
            >
              {regenPmMut.isPending ? "Generating…" : "Regenerate"}
            </Button>
          </div>
          {postmortemQ.isLoading ? (
            <Skeleton className="h-48" />
          ) : postmortemQ.isError || !postmortemQ.data ? (
            <p className="py-6 text-center text-sm text-zinc-400">
              No postmortem generated yet. Complete or reject remediation, or click Regenerate.
            </p>
          ) : (
            <MarkdownReport content={postmortemQ.data.markdown} />
          )}
        </Surface>
      )}

      {/* Frosted Confirmation Sheet */}
      <SheetDialog
        open={Boolean(dialogState)}
        title={
          dialogState?.mode === "approve"
            ? "Approve & Execute Simulated Remediation"
            : "Reject Remediation Proposal"
        }
        subtitle={
          dialogState?.mode === "approve"
            ? "Single-use approval cryptographically bound to the exact parameters below."
            : "No action will be sent to sim-controller. The incident will move to postmortem."
        }
        onClose={() => setDialogState(null)}
      >
        {dialogState && (
          <div className="space-y-4 text-sm">
            <div className="space-y-1 rounded-xl border border-white/[0.08] bg-black/40 p-3.5 font-mono-code text-xs text-zinc-200">
              <div>
                <span className="text-zinc-500">action: </span>
                {dialogState.proposal.action_type}
              </div>
              <div>
                <span className="text-zinc-500">target: </span>
                <span className="text-[#64B5FF]">{dialogState.proposal.target_service}</span>
              </div>
              <div>
                <span className="text-zinc-500">params: </span>
                {JSON.stringify(dialogState.proposal.params)}
              </div>
              <div>
                <span className="text-zinc-500">sha256: </span>
                {dialogState.proposal.params_hash.slice(0, 18)}…
              </div>
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-zinc-400">
                Operator Identity (required — sent as X-Operator)
              </label>
              <input
                value={dialogOperator}
                onChange={(e) => setDialogOperator(e.target.value)}
                placeholder="e.g. alex-sre"
                className="w-full rounded-xl border border-white/[0.1] bg-black/30 px-3.5 py-2 font-mono-code text-xs text-white focus:border-[#0A84FF] focus:outline-none"
              />
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-zinc-400">
                Justification Note (optional)
              </label>
              <textarea
                rows={2}
                value={decisionReason}
                onChange={(e) => setDecisionReason(e.target.value)}
                placeholder="Why are you approving or rejecting this proposal?"
                className="w-full rounded-xl border border-white/[0.1] bg-black/30 px-3.5 py-2 text-xs text-white placeholder:text-zinc-500 focus:border-[#0A84FF] focus:outline-none"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="secondary" onClick={() => setDialogState(null)}>
                Cancel
              </Button>
              <Button
                variant={dialogState.mode === "approve" ? "success" : "danger"}
                disabled={decisionMut.isPending || !dialogOperator.trim()}
                onClick={() => decisionMut.mutate()}
              >
                {decisionMut.isPending
                  ? "Submitting…"
                  : dialogState.mode === "approve"
                    ? "Confirm & Execute"
                    : "Confirm Reject"}
              </Button>
            </div>
          </div>
        )}
      </SheetDialog>
    </div>
  );
}
