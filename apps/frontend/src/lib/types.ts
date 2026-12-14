export interface UnifiedApiError {
  error: {
    code: string;
    message: string;
    details: Record<string, unknown>;
  };
}

export interface IncidentSummary {
  id: string;
  title: string;
  status: string;
  severity: "info" | "warning" | "critical";
  primary_service: string;
  fingerprint?: string | null;
  opened_at: string | null;
  resolved_at: string | null;
  latest_run_id: string | null;
  latest_run_status: string | null;
}

export interface IncidentDetail extends IncidentSummary {
  alerts: Array<{
    id: string;
    alert_name: string;
    status: string;
    labels: Record<string, string>;
    fired_at: string | null;
  }>;
  runs: Array<{
    id: string;
    status: string;
    model: string;
    error_message: string | null;
    started_at: string | null;
    finished_at: string | null;
  }>;
}

export interface DashboardSummary {
  counts: {
    active: number;
    awaiting_approval: number;
    resolved_today: number;
    total: number;
  };
  health: {
    api: string;
    database: string;
  };
  recent_incidents: IncidentSummary[];
}

export interface EvidenceRecord {
  id: string;
  db_id: string;
  source: string;
  template_id: string;
  params: Record<string, unknown>;
  time_range: Record<string, unknown>;
  query: string;
  summary: string;
  data: Record<string, unknown>;
  retrieved_at: string | null;
}

export interface HypothesisRecord {
  id: string;
  rank: number;
  category: string;
  culprit_service: string;
  statement: string;
  confidence: number;
  confidence_level: "low" | "medium" | "high";
  supporting_evidence_ids: string[];
  contradicting_evidence_ids: string[];
  historical_support_ids: string[];
  missing_evidence: string[];
  validated: boolean;
}

export interface SimilarIncidentRecord {
  historical_incident_id: string;
  slug: string;
  title: string;
  root_cause_category: string;
  culprit_service: string;
  resolution: string;
  score: number;
  mode: string;
  matched_fields: string[];
  source: string;
}

export interface RemediationProposalRecord {
  id: string;
  run_id: string;
  rank: number;
  action_type: string;
  target_service: string;
  params: Record<string, unknown>;
  params_hash: string;
  protected: boolean;
  risk_level: "low" | "medium" | "high";
  rationale: string;
  expected_outcome: string;
  rollback_plan: string;
  policy_status: string;
  policy_reasons: string[];
  status: string;
  expires_at: string | null;
  created_at: string | null;
  approval: {
    id: string;
    decision: string;
    operator: string;
    reason: string;
    decided_at: string | null;
  } | null;
}

export interface ExecutionRecord {
  id: string;
  proposal_id: string;
  action_type: string;
  target_service: string;
  idempotency_key: string;
  status: string;
  result: Record<string, unknown>;
  previous_state: Record<string, unknown>;
  rollback_status: "none" | "pending" | "succeeded" | "failed" | string;
  rollback_result: Record<string, unknown>;
  rolled_back_at: string | null;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  verification: {
    id: string;
    recovered: boolean;
    consecutive_healthy: number;
    checks: Array<Record<string, unknown>>;
    summary: string;
    verified_at: string | null;
  } | null;
}

export interface DecisionLogRecord {
  id: string;
  run_id: string | null;
  proposal_id: string | null;
  stage: string;
  chosen_action: string;
  rationale: string;
  rejected_options: Array<{ option?: string; reason?: string; status?: string }>;
  confidence: number;
  policy_status: string;
  policy_reasons: string[];
  langfuse_trace_id: string | null;
  langfuse_url: string | null;
  grafana_trace_id: string | null;
  grafana_url: string | null;
  created_at: string | null;
}

export interface PhoneCallLogRecord {
  id: string;
  proposal_id: string | null;
  trigger_reason: string;
  to_number: string;
  call_sid: string | null;
  status: string;
  dtmf_digit: string | null;
  message: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface AuditRecord {
  id: number;
  run_id: string | null;
  actor: string;
  actor_type: string;
  event: string;
  payload: Record<string, unknown>;
  ts: string | null;
}

export interface RunStepRecord {
  id: string;
  node: string;
  status: string;
  latency_ms: number;
  output_ref: Record<string, unknown>;
  error: string | null;
  created_at: string | null;
}

export interface PostmortemRecord {
  id: string;
  incident_id: string;
  run_id: string | null;
  version: number;
  summary: string;
  markdown: string;
  generated_at: string | null;
}

export interface ScenarioSpec {
  name: string;
  description: string;
  expected_alerts: string[];
  variants: string[];
}

export interface LiveServiceState {
  service?: string;
  version: string;
  previous_version?: string;
  replicas: number;
  restart_count: number;
  cache_clear_count?: number;
  feature_flags?: Record<string, boolean>;
  active_faults: Record<
    string,
    {
      kind: string;
      params?: Record<string, unknown>;
      remaining_seconds?: number;
    }
  >;
}

export interface LaunchFaultResponse {
  incident_id: string;
  run_id: string | null;
  title: string;
  primary_service: string;
  fault: string;
}

export interface TelemetryPoint {
  ts: number;
  up: number;
  version: string;
  rps: number;
  p95_ms: number;
  error_rate_pct: number;
  cpu_pct: number;
  db_errors: number;
  db_pool_used: number;
  db_pool_size: number;
}

export interface TopologyEdgeMetric {
  from: string;
  to: string;
  rps: number;
  p95_ms: number;
  error_rate_pct: number;
  timeout_rate: number;
}

export interface TraceSpan {
  span_id: string;
  service: string;
  route: string;
  event: string;
  level: string;
  status: number | null;
  duration_ms: number;
  start_ms: number;
  offset_ms: number;
  error_type: string;
  msg: string;
}

export interface LiveTraceRecord {
  trace_id: string;
  started_at_ms: number;
  root_service: string;
  root_route: string;
  status: number;
  has_error: boolean;
  total_ms: number;
  span_count: number;
  spans: TraceSpan[];
}

export interface LiveLogRecord {
  ts_ms: number;
  ts: string;
  level: string;
  service: string;
  version: string;
  event: string;
  route: string;
  status: number | null;
  duration_ms: number | null;
  trace_id: string;
  span_id: string;
  error_type: string;
  msg: string;
}

export interface LiveAlertRecord {
  state: string;
  labels: Record<string, string>;
  annotations: Record<string, string>;
}

export interface LiveObservabilitySnapshot {
  generated_at: string;
  stack: {
    prometheus_grafana: {
      status: string;
      firing_alerts: number;
      scraped_services: number;
      total_services?: number;
    };
    tempo: {
      status: string;
      traces_buffered: number;
      error_traces: number;
    };
    loki: {
      status: string;
      logs_buffered: number;
      error_logs: number;
    };
    rag_memory: {
      status: string;
      indexed_incidents: number;
      mode: string;
      embedding_model: string;
    };
    agent_ai: {
      status: string;
      provider: string;
      primary_model: string;
      fallback_model: string;
      active_model: string;
    };
    sim_controller: {
      status: string;
      active_faults: number;
    };
    voice_alerts?: {
      enabled: boolean;
      dry_run: boolean;
      from_number: string;
      oncall_numbers: string[];
      calls_last_hour: number;
      max_calls_per_hour: number;
      recent_calls: Array<{
        alert_id: string;
        summary: string;
        to_number: string;
        attempt_index: number;
        is_backup: boolean;
        status: string;
        call_uuid: string | null;
        hangup_status: string | null;
        hangup_cause: string | null;
        escalated_to_backup: boolean;
        error: string | null;
        ts: number;
      }>;
    };
  };
  telemetry: {
    generated_at: number;
    services: Record<string, TelemetryPoint>;
    series: Record<string, TelemetryPoint[]>;
    alerts: LiveAlertRecord[];
    topology_edges: TopologyEdgeMetric[];
    traces: LiveTraceRecord[];
    logs: LiveLogRecord[];
  };
  sim_state: Record<string, LiveServiceState>;
  agent: {
    active_run: {
      run_id: string;
      incident_id: string;
      incident_title: string;
      incident_status: string;
      severity: string;
      primary_service: string;
      run_status: string;
      model: string;
      started_at: string | null;
      finished_at: string | null;
    } | null;
    steps: RunStepRecord[];
    evidence: Array<{
      code: string;
      source: string;
      template_id: string;
      query: string;
      summary: string;
      params: Record<string, unknown>;
    }>;
    hypotheses: Array<{
      rank: number;
      category: string;
      culprit_service: string;
      statement: string;
      confidence: number;
      confidence_level: string;
      supporting_evidence_ids: string[];
      historical_support_ids: string[];
    }>;
    historical_matches: Array<{
      slug: string;
      title: string;
      root_cause_category: string;
      culprit_service: string;
      resolution: string;
      score: number;
      mode: string;
    }>;
    pending_proposal: {
      id: string;
      incident_id: string;
      incident_title: string;
      action_type: string;
      target_service: string;
      params: Record<string, unknown>;
      risk_level: string;
      rationale: string;
      expected_outcome: string;
      rollback_plan: string;
      expires_at: string | null;
    } | null;
    llm_telemetry?: {
      prompt_tokens: number;
      completion_tokens: number;
      total_tokens: number;
      repaired_calls: number;
      providers_used: string[];
      models_used: string[];
    };
  };
  events: Array<{
    id: number;
    ts: string | null;
    actor: string;
    actor_type: string;
    event: string;
    incident_id: string | null;
    payload: Record<string, unknown>;
  }>;
}

export interface RetrievalModeMetrics {
  recall_at_5: number;
  mrr: number;
  ndcg_at_5: number;
  graded_n: number;
  no_relevant_fp_rate: number;
  no_relevant_n: number;
  fp_threshold: number;
}

export interface BenchmarksSnapshot {
  generated_at: string;
  retrieval: {
    metadata: {
      timestamp_utc: string;
      commit_sha: string;
      backend: string;
      embedding_model: string;
      corpus_size: number;
      probe_count: number;
      graded_probes: number;
      negative_probes: number;
    };
    results: {
      k: number;
      min_semantic_score?: number;
      recommended_mode: string;
      modes: Record<"semantic" | "keyword" | "hybrid", RetrievalModeMetrics>;
    };
  } | null;
  e2e: {
    metadata: {
      timestamp_utc: string;
      commit_sha: string;
      model: string;
      embedding_model: string;
      operator: string;
    };
    summary: {
      n: number;
      root_cause_top1_exact: number;
      root_cause_top1_accuracy: number;
      citation_validity_rate: number;
      mean_key_signal_recall: number;
      mean_tool_success_rate: number;
      recovery_verified_correct: number;
      recovery_verified_n: number;
      completion_rate: number;
      investigation_latency_median_s: number | null;
      investigation_latency_p95_s: number | null;
      e2e_latency_median_s: number | null;
      e2e_latency_p95_s: number | null;
    };
    rows: Array<{
      scenario_name: string;
      variant_name: string;
      incident_id: string;
      run_id: string;
      ground_truth_category: string;
      ground_truth_service: string;
      top_category: string;
      top_service: string;
      top1_exact_match: boolean;
      citation_valid: boolean;
      key_signal_recall: number;
      tool_success_rate: number;
      recovery_correct: boolean | null;
      completed: boolean;
      investigation_latency_s: number;
      e2e_latency_s: number;
      failure_reason: string | null;
    }>;
  } | null;
  live_stats: {
    total_incidents: number;
    resolved_incidents: number;
    total_agent_runs: number;
    total_audit_events: number;
    indexed_rag_records: number;
  };
  security_invariants: Array<{
    id: string;
    title: string;
    rule: string;
    test: string;
  }>;
}

export interface TargetProbePoint {
  ok: boolean;
  http_status: number | null;
  latency_ms: number;
  checked_at: string | null;
}

export interface ConnectedTarget {
  id: string;
  name: string;
  url: string;
  kind: "website" | "api" | "webapp";
  ingest_key: string;
  interval_seconds: number;
  latency_threshold_ms: number;
  expected_status: number;
  has_webhook: boolean;
  enabled: boolean;
  last_status: "unknown" | "healthy" | "degraded" | "down";
  last_http_status: number | null;
  last_latency_ms: number | null;
  last_error: string | null;
  consecutive_failures: number;
  last_checked_at: string | null;
  uptime_pct: number | null;
  probe_count: number;
  event_count: number;
  sparkline: TargetProbePoint[];
  script_snippet: string;
  ingest_url: string;
}

export interface TargetEventRecord {
  id: number;
  source: string;
  level: string;
  event_type: string;
  message: string;
  url: string | null;
  stack: string | null;
  meta: Record<string, unknown>;
  created_at: string | null;
}

export interface LiveTargetSummary {
  id: string;
  name: string;
  url: string;
  kind: "website" | "api" | "webapp";
  ingest_key: string;
  last_status: "unknown" | "healthy" | "degraded" | "down";
  last_http_status: number | null;
  last_latency_ms: number | null;
  last_error: string | null;
  latency_threshold_ms: number;
  uptime_pct: number | null;
  event_count: number;
  last_checked_at: string | null;
}

export interface LiveTargetDownstream {
  host: string;
  calls: number;
  errors: number;
  error_rate_pct: number;
  avg_ms: number;
  p95_ms: number;
  last_status: number;
  sample_paths: string[];
}

export interface LiveTargetsObservabilitySnapshot {
  generated_at: string;
  targets: LiveTargetSummary[];
  selected_target: LiveTargetSummary | null;
  topology: {
    origin: {
      name: string;
      url: string;
      host: string;
      status: string;
      http_status: number | null;
      latency_ms: number | null;
      uptime_pct: number | null;
      total_calls: number;
      error_calls: number;
    };
    downstreams: LiveTargetDownstream[];
  } | null;
  series: Array<{
    ts: string | null;
    latency_ms: number;
    ok: boolean;
    status: number;
    source: string;
  }>;
  status_breakdown: {
    ok_2xx: number;
    err_4xx: number;
    err_5xx: number;
    js_errors: number;
  };
  waterfall: Array<{
    id: string;
    method: string;
    url: string;
    host: string;
    path: string;
    status: number | null;
    duration_ms: number;
    level: string;
    event_type: string;
    source: string;
    ts: string | null;
  }>;
  logs: Array<{
    id: string;
    ts: string | null;
    level: string;
    event_type: string;
    source: string;
    message: string;
    url: string | null;
    stack: string | null;
  }>;
  agent: LiveObservabilitySnapshot["agent"];
}

export interface StoreProduct {
  sku: string;
  name: string;
  brand: string;
  category: string;
  price_cents: number;
  compare_at_cents: number | null;
  rating: number;
  review_count: number;
  weight_grams: number;
  tags: string[];
  warehouses: Record<string, number>;
  reorder_point: number;
  available: number;
  low_stock: boolean;
}

export interface StoreCustomer {
  id: string;
  name: string;
  email: string;
  tier: string;
  region: string;
  default_payment_method: string;
  lifetime_orders: number;
  lifetime_spend_cents: number;
}

export interface StoreOrder {
  order_id: string;
  customer_id: string;
  customer_name: string;
  customer_tier: string;
  region: string;
  warehouse: string;
  payment_method: string;
  gateway: string;
  fraud_score: number;
  items: Array<{
    sku: string;
    name: string;
    quantity: number;
    unit_price_cents: number;
  }>;
  subtotal_cents: number;
  discount_cents: number;
  tax_cents: number;
  shipping_cents: number;
  total_cents: number;
  applied_promo: string | null;
  status: string;
  tracking_number: string;
  carrier?: string;
  service_level?: string;
  reservation_id: string;
  charge_id: string | null;
  created_at: string;
}

export interface StoreShippingQuote {
  carrier: string;
  service_level: string;
  rate_cents: number;
  eta_days: number;
  free_shipping_applied: boolean;
}

export interface StoreShipment {
  shipment_id: string;
  tracking_number: string;
  order_id: string;
  customer_name: string;
  destination_region: string;
  warehouse: string;
  carrier: string;
  service_level: string;
  rate_cents: number;
  weight_kg: number;
  eta_days: number;
  status: string;
  checkpoints: Array<{
    status: string;
    location: string;
    detail: string;
    timestamp: string;
  }>;
  created_at: string;
}

export interface StoreNotification {
  notification_id: string;
  channel: string;
  template: string;
  recipient: string;
  order_id: string | null;
  subject: string;
  preview: string;
  status: string;
  provider: string;
  created_at: string;
}

export interface StoreOverviewSnapshot {
  orders_total: number;
  orders_confirmed: number;
  orders_refunded: number;
  recent_orders: StoreOrder[];
  inventory: {
    total_skus?: number;
    total_units?: number;
    low_stock_skus?: number;
    active_reservations?: number;
    cache_hits?: number;
    cache_misses?: number;
    warehouses?: Array<{
      warehouse: string;
      total_units: number;
      low_stock_skus: number;
    }>;
  };
  payments: {
    total_charges?: number;
    gmv_cents?: number;
    net_revenue_cents?: number;
    refunded_cents?: number;
    avg_order_cents?: number;
    avg_fraud_score?: number;
    gateways?: Array<{
      gateway: string;
      count: number;
      gmv_cents: number;
    }>;
  };
  search?: {
    indexed_products?: number;
    total_queries?: number;
    cache_hit_rate_pct?: number;
    zero_result_rate_pct?: number;
    top_queries?: Array<{ term: string; count: number }>;
  };
  carts?: {
    active_carts?: number;
    abandoned_carts?: number;
    abandoned_rate_pct?: number;
    avg_cart_cents?: number;
    promo_redemptions?: number;
  };
  shipping?: {
    total_shipments?: number;
    by_carrier?: Record<string, number>;
    by_status?: Record<string, number>;
    avg_eta_days?: number;
    on_time_rate_pct?: number;
  };
  notifications?: {
    total_sent?: number;
    delivered_count?: number;
    delivery_rate_pct?: number;
    by_channel?: Record<string, number>;
  };
  customers_count: number;
  promos_count: number;
  version: string;
}

export interface EnterpriseStatusSnapshot {
  pii_shield: {
    enabled: boolean;
    stats: Record<string, number>;
  };
  remediation_backend: {
    active: string;
    k8s_namespace: string;
    k8s_dry_run: boolean;
    k8s_cluster_configured: boolean;
  };
  rbac: {
    jwt_algorithm: string;
    strict_mode: boolean;
    operators_count: number;
    roles: string[];
  };
  durable_jobs: {
    worker_active: boolean;
    total: number;
    queued: number;
    running: number;
    completed: number;
    dead_letter: number;
  };
  integrations: {
    runbooks_count: number;
    webhooks_count: number;
    slack_signing_configured: boolean;
    chaos_scenarios_count: number;
  };
}

export interface EnterpriseOperator {
  id: string;
  username: string;
  email: string;
  role: "viewer" | "approver" | "admin";
  tenant_id: string;
  active: boolean;
  created_at: string | null;
}

export interface EnterpriseJob {
  id: string;
  job_type: string;
  incident_id: string | null;
  run_id: string | null;
  proposal_id: string | null;
  status: string;
  attempts: number;
  max_attempts: number;
  worker_id: string | null;
  last_error: string | null;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface EnterpriseRunbook {
  id: string;
  slug: string;
  title: string;
  service: string;
  tags: string[];
  content_markdown: string;
  source: string;
  updated_at: string | null;
}

export interface ChaosScenarioSpec {
  name: string;
  description: string;
  expected_alerts: string[];
  fault_steps: Array<{
    service: string;
    kind: string;
    params: Record<string, unknown>;
    duration_seconds: number;
  }>;
}
