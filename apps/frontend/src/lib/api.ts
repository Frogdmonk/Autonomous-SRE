import type {
  AuditRecord,
  BenchmarksSnapshot,
  ConnectedTarget,
  DashboardSummary,
  EvidenceRecord,
  ExecutionRecord,
  HypothesisRecord,
  IncidentDetail,
  IncidentSummary,
  LaunchFaultResponse,
  LiveObservabilitySnapshot,
  LiveServiceState,
  LiveTargetsObservabilitySnapshot,
  PostmortemRecord,
  RemediationProposalRecord,
  RunStepRecord,
  ScenarioSpec,
  SimilarIncidentRecord,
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
  resetSimulation: () => requestJson<Record<string, unknown>>("/sim/reset", { method: "POST" }),
};
