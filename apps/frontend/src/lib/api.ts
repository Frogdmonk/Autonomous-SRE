import type {
  AuditRecord,
  BenchmarksSnapshot,
  ChaosScenarioSpec,
  ConnectedTarget,
  DashboardSummary,
  DecisionLogRecord,
  EnterpriseJob,
  EnterpriseOperator,
  EnterpriseRunbook,
  EnterpriseStatusSnapshot,
  EvidenceRecord,
  ExecutionRecord,
  HypothesisRecord,
  IncidentDetail,
  IncidentSummary,
  LaunchFaultResponse,
  LiveObservabilitySnapshot,
  LiveServiceState,
  LiveTargetsObservabilitySnapshot,
  PhoneCallLogRecord,
  PostmortemRecord,
  RemediationProposalRecord,
  RunStepRecord,
  ScenarioSpec,
  SimilarIncidentRecord,
  StoreCustomer,
  StoreNotification,
  StoreOrder,
  StoreOverviewSnapshot,
  StoreProduct,
  StoreShipment,
  StoreShippingQuote,
  TargetEventRecord,
  UnifiedApiError,
} from "./types";

export class ApiClientError extends Error {
  code: string;
  status: number;
  details: Record<string, unknown>;

  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

let activeAuthToken: string | null = null;

export function setActiveAuthToken(token: string | null) {
  activeAuthToken = token;
}

export function getActiveAuthToken(): string | null {
  return activeAuthToken;
}

async function requestJson<T>(
  path: string,
  options: { method?: string; body?: unknown; operator?: string } = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (options.operator) {
    headers["X-Operator"] = options.operator;
  }
  if (activeAuthToken) {
    headers["Authorization"] = `Bearer ${activeAuthToken}`;
  }

  const res = await fetch(`/api/proxy${path}`, {
    method: options.method || "GET",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    cache: "no-store",
  });

  const text = await res.text();
  let parsed: unknown = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = null;
  }

  if (!res.ok) {
    const errObj = (parsed as UnifiedApiError | null)?.error;
    throw new ApiClientError(
      res.status,
      errObj?.code || `HTTP_${res.status}`,
      errObj?.message || text || `Request failed with status ${res.status}`,
      errObj?.details || {},
    );
  }
  return parsed as T;
}

export const api = {
  getDashboardSummary: () => requestJson<DashboardSummary>("/dashboard/summary"),
  listIncidents: (status?: string) =>
    requestJson<{ incidents: IncidentSummary[]; total: number }>(
      status && status !== "all" ? `/incidents?status=${encodeURIComponent(status)}` : "/incidents",
    ),
  createIncident: (payload: { title: string; primary_service: string; severity: string }) =>
    requestJson<IncidentSummary>("/incidents", { method: "POST", body: payload }),
  getIncident: (id: string) => requestJson<IncidentDetail>(`/incidents/${id}`),
  startInvestigation: (id: string) =>
    requestJson<{ run_id: string; incident_id: string; status: string }>(
      `/incidents/${id}/investigate`,
      { method: "POST" },
    ),
  getEvidence: (id: string) =>
    requestJson<{ incident_id: string; run_id: string | null; evidence: EvidenceRecord[] }>(
      `/incidents/${id}/evidence`,
    ),
  getHypotheses: (id: string) =>
    requestJson<{ incident_id: string; run_id: string | null; hypotheses: HypothesisRecord[] }>(
      `/incidents/${id}/hypotheses`,
    ),
  getSimilar: (id: string) =>
    requestJson<{ incident_id: string; matches: SimilarIncidentRecord[] }>(
      `/incidents/${id}/similar`,
    ),
  getRemediation: (id: string) =>
    requestJson<{ incident_id: string; proposals: RemediationProposalRecord[] }>(
      `/incidents/${id}/remediation`,
    ),
  approveProposal: (proposalId: string, operator: string, reason: string) =>
    requestJson<{ approval_id: string; decision: string; operator: string }>(
      `/remediations/${proposalId}/approve?async_exec=true`,
      { method: "POST", operator, body: { reason } },
    ),
  rejectProposal: (proposalId: string, operator: string, reason: string) =>
    requestJson<{ approval_id: string; decision: string; operator: string }>(
      `/remediations/${proposalId}/reject?async_exec=true`,
      { method: "POST", operator, body: { reason } },
    ),
  getExecutions: (id: string) =>
    requestJson<{ incident_id: string; executions: ExecutionRecord[] }>(
      `/incidents/${id}/executions`,
    ),
  rollbackExecution: (executionId: string, operator: string, reason = "") =>
    requestJson<{
      execution_id: string;
      proposal_id: string;
      rollback_status: string;
      rollback_result: Record<string, unknown>;
      rolled_back_at: string | null;
    }>(`/executions/${executionId}/rollback`, {
      method: "POST",
      operator,
      body: { reason },
    }),
  getDecisions: (id: string) =>
    requestJson<{ incident_id: string; decisions: DecisionLogRecord[] }>(
      `/incidents/${id}/decisions`,
    ),
  getIncidentCalls: (id: string) =>
    requestJson<{ incident_id: string; calls: PhoneCallLogRecord[] }>(
      `/incidents/${id}/calls`,
    ),
  getAudit: (id: string) =>
    requestJson<{ incident_id: string; audit: AuditRecord[] }>(`/incidents/${id}/audit`),
  getRunSteps: (runId: string) =>
    requestJson<{ run_id: string; status: string; steps: RunStepRecord[] }>(
      `/runs/${runId}/steps`,
    ),
  getPostmortem: (id: string) => requestJson<PostmortemRecord>(`/incidents/${id}/postmortem`),
  regeneratePostmortem: (id: string) =>
    requestJson<PostmortemRecord>(`/incidents/${id}/postmortem/regenerate`, { method: "POST" }),
  listScenarios: () => requestJson<{ scenarios: ScenarioSpec[] }>("/sim/scenarios"),
  getSimState: () => requestJson<{ services: Record<string, LiveServiceState> }>("/sim/state"),
  triggerScenario: (name: string) =>
    requestJson<Record<string, unknown>>(`/sim/scenarios/${encodeURIComponent(name)}/trigger`, {
      method: "POST",
    }),
  launchFaultAndInvestigate: (payload: {
    mode: "random" | "scenario" | "custom";
    scenario?: string;
    service?: string;
    kind?: string;
    duration_seconds?: number;
    auto_investigate?: boolean;
  }) => requestJson<LaunchFaultResponse>("/sim/launch", { method: "POST", body: payload }),
  getLiveObservability: (incidentId?: string) =>
    requestJson<LiveObservabilitySnapshot>(
      incidentId
        ? `/observability/live?incident_id=${encodeURIComponent(incidentId)}`
        : "/observability/live",
    ),
  getLiveTargetsObservability: (targetId?: string) =>
    requestJson<LiveTargetsObservabilitySnapshot>(
      targetId
        ? `/observability/live-targets?target_id=${encodeURIComponent(targetId)}`
        : "/observability/live-targets",
    ),
  getBenchmarks: () => requestJson<BenchmarksSnapshot>("/observability/benchmarks"),
  listTargets: () => requestJson<{ targets: ConnectedTarget[] }>("/connect/targets"),
  connectTarget: (payload: {
    name?: string;
    url: string;
    kind?: "website" | "api" | "webapp";
    interval_seconds?: number;
    latency_threshold_ms?: number;
    expected_status?: number;
    webhook_url?: string;
  }) =>
    requestJson<{ target: ConnectedTarget }>("/connect/targets", {
      method: "POST",
      body: payload,
    }),
  deleteTarget: (id: string) =>
    requestJson<{ status: string }>(`/connect/targets/${id}`, { method: "DELETE" }),
  probeTarget: (id: string) =>
    requestJson<{ target: ConnectedTarget; probe: Record<string, unknown> }>(
      `/connect/targets/${id}/probe`,
      { method: "POST" },
    ),
  diagnoseTarget: (id: string) =>
    requestJson<{ incident_id: string; run_id: string; top_hypothesis: Record<string, unknown> }>(
      `/connect/targets/${id}/diagnose`,
      { method: "POST" },
    ),
  getTargetEvents: (id: string) =>
    requestJson<{ events: TargetEventRecord[]; probes: Record<string, unknown>[] }>(
      `/connect/targets/${id}/events`,
    ),
  sendTestTargetEvent: (
    ingestKey: string,
    payload: { event_type: string; message: string; level?: string; url?: string },
  ) =>
    requestJson<{ status: string }>(`/connect/ingest/${encodeURIComponent(ingestKey)}`, {
      method: "POST",
      body: { source: "browser_sdk", ...payload },
    }),
  getStoreOverview: () => requestJson<StoreOverviewSnapshot>("/store/overview"),
  getStoreCatalog: (params?: { q?: string; category?: string; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.q) qs.set("q", params.q);
    if (params?.category && params.category !== "All") qs.set("category", params.category);
    if (params?.limit) qs.set("limit", String(params.limit));
    const q = qs.toString();
    return requestJson<{ items: StoreProduct[]; total: number; categories: string[] }>(
      `/store/catalog${q ? `?${q}` : ""}`,
    );
  },
  getStoreCustomers: () =>
    requestJson<{ customers: StoreCustomer[]; total: number }>("/store/customers"),
  getStorePromos: () =>
    requestJson<{
      promos: Array<{ code: string; type: string; value: number; min_cents: number; active: boolean }>;
    }>("/store/promos"),
  getStoreTrending: (limit = 6) =>
    requestJson<{ items: StoreProduct[] }>(`/store/trending?limit=${limit}`),
  quoteShippingRates: (payload: { region: string; weight_kg: number; subtotal_cents: number }) =>
    requestJson<{ quotes: StoreShippingQuote[] }>("/store/shipping/rates", {
      method: "POST",
      body: payload,
    }),
  getStoreShipments: (limit = 25) =>
    requestJson<{ shipments: StoreShipment[]; total: number }>(`/store/shipments?limit=${limit}`),
  getStoreNotifications: (limit = 25) =>
    requestJson<{ notifications: StoreNotification[]; total: number }>(
      `/store/notifications?limit=${limit}`,
    ),
  placeStoreOrder: (payload: {
    items: Array<{ sku: string; quantity: number }>;
    customer_id?: string;
    region?: string;
    payment_method?: string;
    promo_code?: string;
    carrier?: string;
    service_level?: string;
    shipping_fee_override_cents?: number;
  }) => requestJson<{ status: string; order: StoreOrder }>("/store/checkout", { method: "POST", body: payload }),
  refundStoreOrder: (orderId: string) =>
    requestJson<{ order: StoreOrder; status: string }>(
      `/store/orders/${encodeURIComponent(orderId)}/refund`,
      { method: "POST" },
    ),
  getEnterpriseStatus: () => requestJson<EnterpriseStatusSnapshot>("/enterprise/status"),
  testPiiRedaction: (text: string) =>
    requestJson<{
      redacted_text: string;
      total_redactions: number;
      counts_by_type: Record<string, number>;
      cumulative_stats: Record<string, number>;
    }>("/enterprise/pii/test", { method: "POST", body: { text } }),
  listEnterpriseUsers: () =>
    requestJson<{ users: EnterpriseOperator[] }>("/enterprise/users"),
  createEnterpriseUser: (payload: {
    username: string;
    email: string;
    role: "viewer" | "approver" | "admin";
    tenant_id: string;
  }) => requestJson<EnterpriseOperator>("/enterprise/users", { method: "POST", body: payload }),
  issueOperatorToken: (username: string) =>
    requestJson<{
      access_token: string;
      token_type: string;
      username: string;
      role: string;
      tenant_id: string;
      expires_in_seconds: number;
    }>("/enterprise/auth/token", { method: "POST", body: { username } }),
  previewK8sPatch: (payload: {
    action_type: string;
    target_service: string;
    params: Record<string, unknown>;
    namespace: string;
    dry_run: boolean;
  }) => requestJson<Record<string, unknown>>("/enterprise/k8s/preview", { method: "POST", body: payload }),
  listEnterpriseJobs: () =>
    requestJson<{ jobs: EnterpriseJob[] }>("/enterprise/jobs"),
  retryEnterpriseJob: (jobId: string) =>
    requestJson<{ id: string; status: string }>(`/enterprise/jobs/${jobId}/retry`, {
      method: "POST",
    }),
  listEnterpriseRunbooks: () =>
    requestJson<{ runbooks: EnterpriseRunbook[] }>("/enterprise/runbooks"),
  getSlackApprovalPreview: () => requestJson<Record<string, unknown>>("/enterprise/slack/preview"),
  sendPagerDutyWebhook: (payload: { summary: string; service: string; severity: string }) =>
    requestJson<{ status: string; incident_id: string; run_id: string; job_id: string }>(
      "/enterprise/webhooks/pagerduty",
      { method: "POST", body: payload },
    ),
  listChaosScenarios: () =>
    requestJson<{ scenarios: ChaosScenarioSpec[] }>("/enterprise/chaos"),
  triggerChaosScenario: (name: string) =>
    requestJson<{ scenario: string; incident_id: string; job_id: string }>(
      `/enterprise/chaos/${encodeURIComponent(name)}/trigger`,
      { method: "POST" },
    ),
  resetSimulation: () => requestJson<Record<string, unknown>>("/sim/reset", { method: "POST" }),
};
