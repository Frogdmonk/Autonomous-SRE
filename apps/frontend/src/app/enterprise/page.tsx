"use client";

import Link from "next/link";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  CheckCircle2,
  Flame,
  RefreshCw,
  ShieldCheck,
  Terminal,
  UserPlus,
  Zap,
} from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/providers";
import { Button, MetricStrip, PageHeader, SegmentedControl } from "@/components/ui";

type TabId = "pii" | "rbac" | "k8s" | "jobs" | "ops";

const SAMPLE_DIRTY_LOG =
  '{"event":"payment_failed","customer_email":"maya.lin@example.com","card":"4532 0151 1283 0366","auth":"Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJtYXlhIn0.somesig12345","api_key":"gsk_liveDemoKeyValue1234567890","client_ip":"54.239.28.85","mesh_ip":"10.24.0.18","status":502}';

export default function EnterprisePage() {
  const queryClient = useQueryClient();
  const { pushToast } = useToast();
  const [tab, setTab] = useState<TabId>("pii");

  // PII state
  const [piiInput, setPiiInput] = useState(SAMPLE_DIRTY_LOG);
  const piiMut = useMutation({
    mutationFn: () => api.testPiiRedaction(piiInput),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["enterprise-status"] }),
  });

  // RBAC state
  const [newUsername, setNewUsername] = useState("");
  const [newEmail, setNewEmail] = useState("");
  const [newRole, setNewRole] = useState<"viewer" | "approver" | "admin">("approver");
  const [newTenant, setNewTenant] = useState("commerce");
  const [issuedJwt, setIssuedJwt] = useState<{
    username: string;
    role: string;
    token: string;
  } | null>(null);

  // K8s preview state
  const [k8sAction, setK8sAction] = useState("rollback_deployment");
  const [k8sService, setK8sService] = useState("payments-service");
  const [k8sNs, setK8sNs] = useState("production");
  const [k8sVersion, setK8sVersion] = useState("v1.4.0");
  const [k8sReplicas, setK8sReplicas] = useState(3);

  const [opsBanner, setOpsBanner] = useState<string | null>(null);

  const statusQ = useQuery({
    queryKey: ["enterprise-status"],
    queryFn: api.getEnterpriseStatus,
    refetchInterval: 4000,
  });

  const usersQ = useQuery({
    queryKey: ["enterprise-users"],
    queryFn: api.listEnterpriseUsers,
  });

  const jobsQ = useQuery({
    queryKey: ["enterprise-jobs"],
    queryFn: api.listEnterpriseJobs,
    refetchInterval: 3000,
  });

  const runbooksQ = useQuery({
    queryKey: ["enterprise-runbooks"],
    queryFn: api.listEnterpriseRunbooks,
  });

  const slackQ = useQuery({
    queryKey: ["enterprise-slack-preview"],
    queryFn: api.getSlackApprovalPreview,
  });

  const chaosQ = useQuery({
    queryKey: ["enterprise-chaos"],
    queryFn: api.listChaosScenarios,
  });

  const createUserMut = useMutation({
    mutationFn: () =>
      api.createEnterpriseUser({
        username: newUsername,
        email: newEmail,
        role: newRole,
        tenant_id: newTenant,
      }),
    onSuccess: (u) => {
      setNewUsername("");
      setNewEmail("");
      pushToast({
        tone: "success",
        title: `Operator ${u.username} created`,
        description: `Role ${u.role.toUpperCase()} · Tenant ${u.tenant_id}`,
      });
      void queryClient.invalidateQueries({ queryKey: ["enterprise-users"] });
      void queryClient.invalidateQueries({ queryKey: ["enterprise-status"] });
    },
    onError: (err: Error) =>
      pushToast({ tone: "error", title: "Could not create operator", description: err.message }),
  });

  const tokenMut = useMutation({
    mutationFn: api.issueOperatorToken,
    onSuccess: (res) => {
      setIssuedJwt({ username: res.username, role: res.role, token: res.access_token });
      pushToast({
        tone: "success",
        title: `Minted HS256 JWT for ${res.username}`,
        description: `Role: ${res.role.toUpperCase()} · valid 8h`,
      });
    },
  });

  const k8sPreviewMut = useMutation({
    mutationFn: () =>
      api.previewK8sPatch({
        action_type: k8sAction,
        target_service: k8sService,
        namespace: k8sNs,
        dry_run: true,
        params:
          k8sAction === "rollback_deployment"
            ? { target_version: k8sVersion }
            : k8sAction === "scale_service"
              ? { replicas: k8sReplicas }
              : k8sAction === "toggle_feature_flag"
                ? { flag: "strict_timeout_mode", enabled: true }
                : {},
      }),
  });

  const retryJobMut = useMutation({
    mutationFn: api.retryEnterpriseJob,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["enterprise-jobs"] }),
  });

  const pagerdutyMut = useMutation({
    mutationFn: () =>
      api.sendPagerDutyWebhook({
        summary: "Critical checkout latency & 502s reported by edge synthetic monitor",
        service: "payments-service",
        severity: "critical",
      }),
    onSuccess: (res) => {
      pushToast({
        tone: "warning",
        title: "PagerDuty alert ingested",
        description: `Incident ${res.incident_id.slice(0, 8)} queued in durable worker.`,
      });
      setOpsBanner(
        `PagerDuty webhook accepted -> opened Incident ${res.incident_id.slice(0, 8)} and enqueued durable job ${res.job_id.slice(0, 8)}.`,
      );
      void queryClient.invalidateQueries({ queryKey: ["enterprise-jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["enterprise-status"] });
    },
  });

  const chaosMut = useMutation({
    mutationFn: api.triggerChaosScenario,
    onSuccess: (res) => {
      pushToast({
        tone: "error",
        title: `Multi-fault chaos '${res.scenario}' triggered`,
        description: `Incident ${res.incident_id.slice(0, 8)} queued for autonomous triage.`,
      });
      setOpsBanner(
        `Multi-fault chaos '${res.scenario}' injected! Incident ${res.incident_id.slice(0, 8)} queued for autonomous triage.`,
      );
      void queryClient.invalidateQueries({ queryKey: ["enterprise-jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["enterprise-status"] });
    },
  });

  const st = statusQ.data;

  return (
    <div className="space-y-6">
      {/* Header */}
      <PageHeader
        title="Security & Production Controls"
        description="Pre-LLM PII redaction, HS256 RBAC, Kubernetes Apps/v1 dry-run patches, durable leased job queue, and incident webhooks."
      />

      {/* Unified KPI Strip */}
      <MetricStrip
        items={[
          {
            label: "PII Shield",
            value: `${st?.pii_shield.stats.total_redactions ?? 0} scrubbed`,
            detail: `${st?.pii_shield.stats.calls_scrubbed ?? 0} prompts sanitized`,
            accent: "green",
          },
          {
            label: "RBAC + JWT",
            value: `${st?.rbac.operators_count ?? 3} operators`,
            detail: `${st?.rbac.jwt_algorithm ?? "HS256"} · 3 role tiers`,
          },
          {
            label: "K8s Backend",
            value: st?.remediation_backend.k8s_dry_run ? "Dry-Run" : "Live",
            detail: `ns: ${st?.remediation_backend.k8s_namespace ?? "production"}`,
          },
          {
            label: "Durable Queue",
            value: `${st?.durable_jobs.completed ?? 0}/${st?.durable_jobs.total ?? 0} jobs`,
            detail: `${st?.durable_jobs.worker_active ? "Worker active" : "Standby"} · ${st?.durable_jobs.dead_letter ?? 0} DLQ`,
          },
          {
            label: "Ops & Chaos",
            value: `${st?.integrations.runbooks_count ?? 4} runbooks`,
            detail: `${st?.integrations.chaos_scenarios_count ?? 3} chaos suites`,
          },
        ]}
      />

      {opsBanner && (
        <div className="flex items-center justify-between gap-3 rounded-[10px] border border-[#30D158]/35 bg-[#111114] px-4 py-3 text-xs text-[#5CE17E]">
          <span className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            {opsBanner}
          </span>
          <Link href="/incidents" className="font-semibold underline">
            View in Incidents →
          </Link>
        </div>
      )}

      {/* Native macOS Segmented Control */}
      <div>
        <SegmentedControl
          value={tab}
          onChange={setTab}
          options={[
            { id: "pii", label: "PII Privacy Shield" },
            { id: "rbac", label: "RBAC & Signed JWT" },
            { id: "k8s", label: "Kubernetes Executor" },
            { id: "jobs", label: "Durable Job Queue" },
            { id: "ops", label: "Webhooks, Runbooks & Chaos" },
          ]}
        />
      </div>

      {/* TAB 1: PII Shield */}
      {tab === "pii" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#F5F5F7]">
              Raw Telemetry Input (Pre-LLM Boundary)
            </h2>
            <p className="text-xs text-[#8E8E93]">
              Every outbound call inside <span className="font-mono-code text-[#D1D1D6]">GroqClient</span>{" "}
              runs this Luhn + regex scrubber automatically while preserving RFC1918 cluster IPs (<span className="font-mono-code">10.24.0.18</span>).
            </p>
            <textarea
              value={piiInput}
              onChange={(e) => setPiiInput(e.target.value)}
              rows={5}
              className="w-full rounded-[10px] border border-white/[0.08] bg-[#0A0A0C] p-3 font-mono-code text-xs text-[#E5E5EA] focus:border-white/25 focus:outline-none"
            />
            <Button variant="primary" size="md" onClick={() => piiMut.mutate()}>
              <ShieldCheck className="h-3.5 w-3.5" />
              Run PII &amp; Secret Scrubber
            </Button>
          </div>

          <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#F5F5F7]">Sanitized Payload Sent to LLM</h2>
            <pre className="min-h-[120px] whitespace-pre-wrap break-all rounded-[10px] border border-white/[0.08] bg-[#0A0A0C] p-3 font-mono-code text-xs text-[#5CE17E]">
              {piiMut.data?.redacted_text ??
                "Click 'Run PII & Secret Scrubber' to preview live redaction."}
            </pre>
            {piiMut.data && (
              <div className="flex flex-wrap gap-2 text-[11px]">
                <span className="rounded-full bg-[#30D158]/15 px-2.5 py-0.5 font-medium text-[#5CE17E]">
                  {piiMut.data.total_redactions} redacted
                </span>
                {Object.entries(piiMut.data.counts_by_type).map(([k, v]) => (
                  <span
                    key={k}
                    className="rounded-full border border-white/[0.08] bg-[#0A0A0C] px-2.5 py-0.5 font-mono-code text-[#98989F]"
                  >
                    {k}: {v}
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: RBAC & Signed JWT */}
      {tab === "rbac" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-[1.4fr_1fr]">
          <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-4">
            <h2 className="text-sm font-semibold text-[#F5F5F7]">
              Registered RBAC Operators &amp; Roles
            </h2>
            <div className="space-y-2">
              {(usersQ.data?.users ?? []).map((u) => (
                <div
                  key={u.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-white/[0.07] bg-[#0A0A0C] px-4 py-2.5 text-xs"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-mono-code font-semibold text-[#F5F5F7]">
                        {u.username}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${
                          u.role === "admin"
                            ? "bg-white/[0.12] text-white"
                            : u.role === "approver"
                              ? "bg-[#30D158]/15 text-[#5CE17E]"
                              : "bg-white/[0.05] text-[#8E8E93]"
                        }`}
                      >
                        {u.role}
                      </span>
                      <span className="font-mono-code text-[10.5px] text-[#63636A]">
                        tenant:{u.tenant_id}
                      </span>
                    </div>
                    <div className="text-[11px] text-[#8E8E93]">{u.email}</div>
                  </div>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => tokenMut.mutate(u.username)}
                  >
                    Mint HS256 JWT
                  </Button>
                </div>
              ))}
            </div>

            {issuedJwt && (
              <div className="rounded-[10px] border border-white/[0.12] bg-[#0A0A0C] p-3.5 text-xs">
                <div className="font-semibold text-[#F5F5F7]">
                  Signed HS256 JWT for {issuedJwt.username} ({issuedJwt.role})
                </div>
                <pre className="mt-1.5 break-all whitespace-pre-wrap font-mono-code text-[10.5px] text-[#98989F]">
                  {issuedJwt.token}
                </pre>
              </div>
            )}
          </div>

          <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-[#F5F5F7]">
              <UserPlus className="h-4 w-4 text-[#8E8E93]" />
              Provision Operator Account
            </div>
            <input
              value={newUsername}
              onChange={(e) => setNewUsername(e.target.value)}
              placeholder="Username (e.g. dan.sre)"
              className="w-full rounded-[9px] border border-white/[0.08] bg-[#0A0A0C] px-3 py-2 text-xs text-white"
            />
            <input
              value={newEmail}
              onChange={(e) => setNewEmail(e.target.value)}
              placeholder="Email (dan.sre@company.io)"
              className="w-full rounded-[9px] border border-white/[0.08] bg-[#0A0A0C] px-3 py-2 text-xs text-white"
            />
            <div className="grid grid-cols-2 gap-2">
              <select
                value={newRole}
                onChange={(e) => setNewRole(e.target.value as "viewer" | "approver" | "admin")}
                className="rounded-[9px] border border-white/[0.08] bg-[#0A0A0C] px-3 py-2 text-xs text-white"
              >
                <option value="viewer">viewer (read-only)</option>
                <option value="approver">approver (Human Gate)</option>
                <option value="admin">admin</option>
              </select>
              <input
                value={newTenant}
                onChange={(e) => setNewTenant(e.target.value)}
                placeholder="Tenant ID"
                className="rounded-[9px] border border-white/[0.08] bg-[#0A0A0C] px-3 py-2 text-xs text-white"
              />
            </div>
            <Button
              variant="primary"
              className="w-full"
              disabled={!newUsername || !newEmail || createUserMut.isPending}
              onClick={() => createUserMut.mutate()}
            >
              Create RBAC Operator
            </Button>
          </div>
        </div>
      )}

      {/* TAB 3: K8s Executor Preview */}
      {tab === "k8s" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#F5F5F7]">
              Kubernetes Apps/v1 &amp; Core/v1 Dry-Run Generator
            </h2>
            <p className="text-xs text-[#8E8E93]">
              Same allowlist contract used by <span className="font-mono-code">SimControllerBackend</span>{" "}
              compiled into Strategic Merge Patches for Kubernetes Deployments &amp; ConfigMaps.
            </p>
            <div className="grid grid-cols-2 gap-2.5 text-xs">
              <label className="text-[#8E8E93]">
                Allowlisted Action
                <select
                  value={k8sAction}
                  onChange={(e) => setK8sAction(e.target.value)}
                  className="mt-1 w-full rounded-[9px] border border-white/[0.08] bg-[#0A0A0C] px-3 py-2 text-white"
                >
                  <option value="rollback_deployment">rollback_deployment</option>
                  <option value="restart_service">restart_service</option>
                  <option value="scale_service">scale_service</option>
                  <option value="toggle_feature_flag">toggle_feature_flag</option>
                  <option value="clear_cache">clear_cache</option>
                </select>
              </label>

              <label className="text-[#8E8E93]">
                Target Service
                <select
                  value={k8sService}
                  onChange={(e) => setK8sService(e.target.value)}
                  className="mt-1 w-full rounded-[9px] border border-white/[0.08] bg-[#0A0A0C] px-3 py-2 text-white"
                >
                  <option value="payments-service">payments-service</option>
                  <option value="inventory-service">inventory-service</option>
                  <option value="checkout-api">checkout-api</option>
                  <option value="catalog-search-service">catalog-search-service</option>
                  <option value="cart-service">cart-service</option>
                  <option value="shipping-service">shipping-service</option>
                  <option value="notifications-service">notifications-service</option>
                </select>
              </label>

              <label className="text-[#8E8E93]">
                K8s Namespace
                <input
                  value={k8sNs}
                  onChange={(e) => setK8sNs(e.target.value)}
                  className="mt-1 w-full rounded-[9px] border border-white/[0.08] bg-[#0A0A0C] px-3 py-2 text-white"
                />
              </label>

              {k8sAction === "rollback_deployment" ? (
                <label className="text-[#8E8E93]">
                  Target Version
                  <input
                    value={k8sVersion}
                    onChange={(e) => setK8sVersion(e.target.value)}
                    className="mt-1 w-full rounded-[9px] border border-white/[0.08] bg-[#0A0A0C] px-3 py-2 text-white"
                  />
                </label>
              ) : k8sAction === "scale_service" ? (
                <label className="text-[#8E8E93]">
                  Replicas (1..5)
                  <input
                    type="number"
                    min={1}
                    max={5}
                    value={k8sReplicas}
                    onChange={(e) => setK8sReplicas(Number(e.target.value))}
                    className="mt-1 w-full rounded-[9px] border border-white/[0.08] bg-[#0A0A0C] px-3 py-2 text-white"
                  />
                </label>
              ) : null}
            </div>
            <Button variant="primary" onClick={() => k8sPreviewMut.mutate()}>
              <Terminal className="h-3.5 w-3.5" />
              Generate K8s Dry-Run PATCH
            </Button>
          </div>

          <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-2">
            <h2 className="text-sm font-semibold text-[#F5F5F7]">Kubernetes Strategic Merge Patch</h2>
            <pre className="max-h-[300px] overflow-auto rounded-[10px] border border-white/[0.08] bg-[#0A0A0C] p-3 font-mono-code text-xs text-[#E5E5EA]">
              {k8sPreviewMut.data
                ? JSON.stringify(k8sPreviewMut.data, null, 2)
                : "Select an action and click 'Generate K8s Dry-Run PATCH'."}
            </pre>
          </div>
        </div>
      )}

      {/* TAB 4: Durable Job Queue */}
      {tab === "jobs" && (
        <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-[#F5F5F7]">
                Database-Backed Durable Execution Queue
              </h2>
              <p className="text-xs text-[#8E8E93]">
                All investigations &amp; Human Gate resumptions persist as leased jobs with
                crash-recovery &amp; dead-letter retry.
              </p>
            </div>
            <span className="font-mono-code text-xs text-[#63636A]">
              {jobsQ.data?.jobs.length ?? 0} recent job(s)
            </span>
          </div>
          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-white/[0.08] text-[10.5px] uppercase text-[#63636A]">
                  <th className="py-2 pr-3">Job ID</th>
                  <th className="py-2 pr-3">Type</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Attempts</th>
                  <th className="py-2 pr-3">Worker</th>
                  <th className="py-2">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.05]">
                {(jobsQ.data?.jobs ?? []).length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-8 text-center text-[#63636A]">
                      No durable jobs enqueued yet. Trigger a PagerDuty alert, Chaos suite, or Fault Launch!
                    </td>
                  </tr>
                ) : (
                  (jobsQ.data?.jobs ?? []).map((j) => (
                    <tr key={j.id}>
                      <td className="py-2.5 pr-3 font-mono-code text-[#D1D1D6]">
                        {j.id.slice(0, 8)}
                      </td>
                      <td className="py-2.5 pr-3 font-mono-code text-[#F5F5F7]">{j.job_type}</td>
                      <td className="py-2.5 pr-3">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                            j.status === "completed"
                              ? "bg-[#30D158]/15 text-[#5CE17E]"
                              : j.status === "dead_letter"
                                ? "bg-[#FF453A]/15 text-[#FF6961]"
                                : "bg-[#FF9F0A]/15 text-[#FFB340]"
                          }`}
                        >
                          {j.status}
                        </span>
                      </td>
                      <td className="py-2.5 pr-3 font-mono-code text-[#98989F]">
                        {j.attempts}/{j.max_attempts}
                      </td>
                      <td className="py-2.5 pr-3 font-mono-code text-[#63636A]">
                        {j.worker_id ?? "—"}
                      </td>
                      <td className="py-2.5">
                        {(j.status === "dead_letter" || j.status === "failed") && (
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => retryJobMut.mutate(j.id)}
                          >
                            <RefreshCw className="h-3 w-3" />
                            Retry
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* TAB 5: PagerDuty, Slack Block Kit, Runbooks & Chaos */}
      {tab === "ops" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* PagerDuty + Multi-Fault Chaos */}
          <div className="space-y-4">
            <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-[#F5F5F7]">
                  PagerDuty / Alertmanager Webhook
                </h2>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={pagerdutyMut.isPending}
                  onClick={() => pagerdutyMut.mutate()}
                >
                  <Zap className="h-3.5 w-3.5" />
                  Simulate PagerDuty Alert
                </Button>
              </div>
              <p className="text-xs text-[#8E8E93]">
                Posts a live alert payload to <span className="font-mono-code">/enterprise/webhooks/pagerduty</span>, writes audit logs, and schedules a durable autonomous investigation.
              </p>
            </div>

            <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-[#F5F5F7]">
                <Flame className="h-4 w-4 text-[#FF453A]" />
                Multi-Fault Cascading Chaos Suites
              </div>
              <div className="space-y-2">
                {(chaosQ.data?.scenarios ?? []).map((sc) => (
                  <div
                    key={sc.name}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-white/[0.07] bg-[#0A0A0C] p-3"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="font-mono-code text-xs font-semibold text-[#F5F5F7]">
                        {sc.name}
                      </div>
                      <p className="mt-0.5 text-[11px] text-[#8E8E93]">{sc.description}</p>
                    </div>
                    <Button
                      variant="danger"
                      size="sm"
                      disabled={chaosMut.isPending}
                      onClick={() => chaosMut.mutate(sc.name)}
                    >
                      Trigger Chaos
                    </Button>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* Slack Card + Runbooks */}
          <div className="space-y-4">
            <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-3">
              <h2 className="text-sm font-semibold text-[#F5F5F7]">
                Slack Block Kit Human Gate Card (HMAC Verified)
              </h2>
              <pre className="max-h-48 overflow-auto rounded-[10px] border border-white/[0.08] bg-[#0A0A0C] p-3 font-mono-code text-[11px] text-[#98989F]">
                {JSON.stringify(slackQ.data ?? {}, null, 2)}
              </pre>
            </div>

            <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-5 space-y-2.5">
              <div className="flex items-center gap-2 text-sm font-semibold text-[#F5F5F7]">
                <BookOpen className="h-4 w-4 text-[#8E8E93]" />
                Indexed Markdown SRE Runbooks ({runbooksQ.data?.runbooks.length ?? 0})
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {(runbooksQ.data?.runbooks ?? []).map((rb) => (
                  <div
                    key={rb.id}
                    className="rounded-[10px] border border-white/[0.07] bg-[#0A0A0C] p-3 text-xs"
                  >
                    <div className="font-semibold text-[#F5F5F7]">{rb.title}</div>
                    <div className="mt-1 font-mono-code text-[10.5px] text-[#8E8E93]">
                      service: {rb.service}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
