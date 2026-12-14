# Autonomous SRE & Incident Response Agent

> **Local Prototype Notice:** All infrastructure, microservices, telemetry, historical incidents, and remediations in this repository are **synthetic and simulated**. This project demonstrates an auditable agentic incident-response architecture locally via Docker Compose or the one-command local runner (`scripts/run_local_stack.py`). It is **not** production-ready and never touches real infrastructure.

## Measured Results at a Glance

Reproducible metrics measured directly in this repository against live simulated microservices, `openai/gpt-oss-120b` (+ automatic `gemini-3.5-flash-lite` failover), and local `BAAI/bge-small-en-v1.5` embeddings (viewable live in the UI at **`/benchmarks`**):

| Benchmark | Metric | Measured Result | Scope / Report |
| --- | --- | --- | --- |
| **Live Agent E2E** | Root-Cause Top-1 Accuracy | **`80.0%` (4/5)** · **100%** culprit match (`5/5`) | 5 core fault categories ([evaluation.md](docs/case_study/evaluation.md)) |
| **Live Agent E2E** | Citation Validity & Tool Success | **`100.0%`** citations · **`100.0%`** tools (`n=5`) | Deterministic validator + typed query templates |
| **Live Agent E2E** | Recovery Verification | **`100.0%` (3/3)** · `20.89s` median triage | 3 consecutive healthy Prometheus checks |
| **Hybrid RAG Memory** | Recall@5 / MRR / nDCG@5 | **`0.7500`** / **`0.9212`** / **`0.8446`** | 60 incidents, 26 low-overlap probes ([retrieval-evaluation.md](docs/case_study/retrieval-evaluation.md)) |
| **Hybrid RAG Gate** | Negative False-Positive Rate | **`0.00` (0/4)** via `0.69` cosine gate | Dropped from `1.00` (`k=60` RRF + semantic floor) |
| **Security & Unit Suite** | Automated Pytest + Negative Security | **58 passed** (incl. **12/12** security invariants) | `tests/security/`, `tests/integration/`, `tests/unit/` |

---

## 1. Overview & Problem Statement

Monitoring alerts tell on-call engineers *that* something broke, not *why*—and giving an LLM an unrestricted shell to fix production is unsafe. Mid-incident triage requires correlating metrics, logs, traces, and prior incident history, forming grounded root-cause hypotheses, gating risky actions behind human approval, and independently verifying recovery.

This repository implements the complete **10-stage incident-response lifecycle**:

`Incident Detection -> Evidence Collection -> Investigation -> Root-Cause Analysis -> Historical Retrieval (RAG) -> Remediation Proposal -> Human Approval -> Controlled Execution -> Recovery Verification -> Postmortem`

## 2. Architecture Diagrams

All diagrams are versioned and reconciled with the implementation under [`docs/architecture/`](docs/architecture/):

- [System Architecture](docs/architecture/system-architecture.md)
- [Agent Workflow (LangGraph)](docs/architecture/agent-workflow.md)
- [Infrastructure Architecture (Docker Compose)](docs/architecture/infrastructure.md)
- [Database ER Diagram (PostgreSQL + pgvector)](docs/architecture/er-diagram.md)
- [API Interaction Sequence](docs/architecture/api-sequence.md)
- [Observability Conventions](docs/architecture/observability.md)
- [Remediation & Approval Guarantees](docs/architecture/remediation-and-approval.md)
- [Security Model](docs/architecture/security-model.md) & [Security Review](docs/architecture/security-review.md)

## 3. Technology Selection & Justification

Architecture Decision Records (`ADR-001` through `ADR-010`) live in [`docs/decisions/`](docs/decisions/):

| Layer | Technology | Rationale |
| --- | --- | --- |
| Platform API | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic | Strict typed schemas, async IO, clean OpenAPI contract ([ADR-001](docs/decisions/ADR-001-monorepo-layout-and-packaging.md)) |
| Agent Runtime | LangGraph + `langgraph-checkpoint-postgres` + Groq (`langchain-groq`) + Gemini (`langchain-google-genai`) | Explicit state machine with durable human approval `interrupt()`; automatic Groq-to-Gemini fallback ([ADR-002](docs/decisions/ADR-002-langgraph-postgres-checkpointer.md)) |
| Storage & RAG | PostgreSQL 16 + `pgvector` + `fastembed` (`BAAI/bge-small-en-v1.5`, 384 dims) | Local CPU embeddings + HNSW cosine + Postgres FTS + RRF ([ADR-007](docs/decisions/ADR-007-local-embeddings-fastembed.md)) |
| Observability | Prometheus, Loki, Grafana Tempo, Grafana Alloy, Grafana, OpenTelemetry | Full 3-signal telemetry with zero `docker.sock` mounts ([ADR-004](docs/decisions/ADR-004-alloy-for-log-shipping.md), [ADR-005](docs/decisions/ADR-005-tempo-for-traces.md)) |
| LLM Tracing | PostgreSQL `agent_steps` + optional Langfuse Cloud | Works fully offline; zero ClickHouse/Valkey overhead ([ADR-006](docs/decisions/ADR-006-langfuse-cloud-vs-self-host.md)) |
| Fault Isolation | Separate `platform-db` and `sim-db`, token-protected `sim-controller` | Injected DB outages cannot take down platform state ([ADR-008](docs/decisions/ADR-008-separate-platform-and-sim-databases.md), [ADR-009](docs/decisions/ADR-009-allowlisted-remediation-no-docker-sock.md)) |
| Dashboard | Next.js App Router, TypeScript, Tailwind CSS, TanStack Query | Server-side API proxy keeps tokens out of the browser ([ADR-010](docs/decisions/ADR-010-approval-identity-model.md)) |

**Explicitly excluded:** Kubernetes, Kafka, Temporal, Valkey, real infrastructure mutations.

## 4. Database Design

Alembic migrations ([`0001_initial_schema.py`](database/migrations/versions/0001_initial_schema.py) and [`0002_remediation_constraints.py`](database/migrations/versions/0002_remediation_constraints.py)) create `pgcrypto`, `vector`, and 17 tables (`incidents`, `alerts`, `agent_runs`, `agent_steps`, `evidence_items`, `hypotheses`, `hypothesis_evidence`, `historical_incidents`, `historical_matches`, `remediation_proposals`, `approvals`, `executions`, `verifications`, `postmortems`, `audit_log`, `eval_runs`, `eval_results`).

- `audit_log` is enforced **append-only** by PostgreSQL trigger `trg_audit_log_no_update_delete`.
- `approvals` enforces single-use approval via `UNIQUE(proposal_id)` and non-empty `operator`.
- `executions` enforces idempotency via `UNIQUE(idempotency_key)`.

## 5. API Documentation

Full endpoint table and unified error format (`{"error": {"code", "message", "details"}}`) are documented in [`docs/api/overview.md`](docs/api/overview.md). Interactive Swagger UI is available at `http://127.0.0.1:8000/docs` when the stack is running.

## 6. Agent Workflow & Tool Definitions

- **Evidence vs. Interpretation:** Code collects telemetry via 10 strict Pydantic-validated query templates (`get_service_topology`, `get_service_status`, `request_rate`, `error_rate`, `latency_p95`, `cpu_usage`, `db_pool_usage`, `top_error_logs`, `log_pattern_counts`, `slow_traces`) and assigns sequential IDs (`EV-0001`, ...). The LLM never writes PromQL, LogQL, or TraceQL.
- **Deterministic Validation:** `agents/root_cause_analyzer/validator.py` rejects uncited hypotheses, rejects invented IDs (triggering at most 1 regeneration), rejects history-only hypotheses without live evidence IDs, and caps single-source confidence at `medium` (`<= 0.65`).
- **Allowlisted Remediation Actions:** `restart_service`, `rollback_deployment`, `scale_service` (`1..5`), `clear_cache`, `toggle_feature_flag` (registered flags only). Unknown actions (`run_shell`) and invalid arguments are rejected by `agents/remediation/policy.py` before reaching human approval.

## 7. Security Model & Human Approval Workflow

1. **Untrusted telemetry delimiting:** Log lines are truncated, control characters stripped, breakout tags neutralized, and wrapped inside `<telemetry_data>...</telemetry_data>`.
2. **Human approval gate:** Protected proposals pause the LangGraph state machine via `interrupt()` and require `POST /remediations/:id/approve` (or `/reject`) with an `X-Operator` header. Decisions are single-use, expire after `APPROVAL_TTL_MINUTES` (default 30 min), and bind to `proposal_id` + SHA-256 `params_hash`.
3. **DB-reverified idempotent execution:** `execute_approved_proposal` re-reads approval state from the database inside a transaction before calling `sim-controller`, refusing unapproved, rejected, expired, mutated, or mismatched approvals.
4. **Network & container hygiene:** All 13 published host ports bind to `127.0.0.1`; zero `docker.sock` mounts; `.env` is gitignored.

## 8. Incident Simulation Instructions

Five core scenarios (25 total evaluation variants including 3 ambiguous overlap cases and 2 benign anomalies) live in [`simulations/scenarios/`](simulations/scenarios/) with ground truth isolated in `load_eval_scenarios()` and stripped from every `sim-controller` endpoint:

- `high_latency` — slow query path in `inventory-service` (effective: `rollback_deployment`; ineffective: `scale_service`)
- `http_5xx_spike` — bad deploy `v1.4.2` in `payments-service` (effective: `rollback_deployment`; ineffective: `restart_service`)
- `db_connection_failure` — `sim-db` refuses connections (effective: `restart_service sim-db`; ineffective: `scale_service`)
- `cpu_pressure` — bounded single-thread busy loop in `inventory-service`, max 120s (effective: `restart_service`; ineffective: `clear_cache`)
- `dependency_failure` — `payments-service` hangs causing checkout 504s (effective: `restart_service`; ineffective: `rollback_deployment`)

Trigger via UI Overview panel or CLI:
```bash
make scenario NAME=high_latency
make sim-reset
```

## 9. Testing Instructions

All unit, security, and mocked-LLM lifecycle tests run locally with zero external API keys:

```bash
uv sync --python 3.12
uv run ruff check .
uv run ruff format --check .
uv run pytest -v -m "not requires_stack"
uv run pytest tests/security -v
pnpm --dir apps/frontend run lint
pnpm --dir apps/frontend run build
```

## 10. Evaluation Methodology & Results

- **Historical Retrieval Evaluation** ([`docs/case_study/retrieval-evaluation.md`](docs/case_study/retrieval-evaluation.md)): Measured with local `fastembed` (`BAAI/bge-small-en-v1.5`, 384 dims) across 60 synthetic incidents and 30 independently phrased probes (`<= 60%` token overlap, 26 graded + 4 no-relevant):
  - `semantic`: Recall@5 = `0.6731`, MRR = `0.8763`, nDCG@5 = `0.7905`, Negative FP = `0.00`
  - `keyword`: Recall@5 = `0.6731`, MRR = `0.9038`, nDCG@5 = `0.8068`, Negative FP = `1.00`
  - `hybrid` (RRF `k=60` + `0.69` cosine floor, selected): Recall@5 = **`0.7500`**, MRR = **`0.9212`**, nDCG@5 = **`0.8446`**, Negative FP = **`0.00`**
- **End-to-End Core Evaluation** ([`docs/case_study/evaluation.md`](docs/case_study/evaluation.md)): Measured against the live 5 core fault scenarios (`--core-only --limit 5`):
  - Root-cause top-1 exact match: **`4/5` (`80.0%`)**, Culprit service accuracy: **`5/5` (`100.0%`)**
  - Citation validity: **`100.0%`**, Tool success rate: **`100.0%`**, Completion rate: **`100.0%`**
  - Recovery verification correctness: **`3/3` (`100.0%`)**, Median investigation latency: **`20.891s`** (P95 **`32.656s`**)
  - Full 25-scenario suite command: `uv run python -m evaluation.run_eval --limit 25`

## 11. Deployment Instructions

- **No-Docker 1-Command Local Stack (Recommended for local demos):**
  ```bash
  uv sync --python 3.12
  pnpm --dir apps/frontend install && pnpm --dir apps/frontend run build
  uv run python scripts/run_local_stack.py
  ```
  Opens the Apple-HIG Operator Dashboard at **`http://127.0.0.1:3000`**, the **Live Glass Box** (`http://127.0.0.1:3000/observability` showing live service topology, Grafana/Prometheus charts, Tempo distributed trace waterfalls, Loki logs, and every LangGraph + RAG step), and **`http://127.0.0.1:3000/benchmarks`**.
- **Full Docker Compose Stack (PostgreSQL + pgvector + Prometheus + Loki + Tempo + Grafana + Alloy):**
  See [`docs/deployment/local-deployment.md`](docs/deployment/local-deployment.md) for prerequisites, `.env` setup, `docker compose up -d --build`, seeding (`python -m memory.ingest`), health checks, and troubleshooting.

## 12. Known Limitations & Future Improvements

- **Simulated infrastructure and remediation only** — never claim production readiness.
- **Synthetic, self-authored corpus and scenarios** — metrics validate pipeline correctness, not real-world incident archives.
- **Fixed 6-category root-cause enum** — real incidents span a broader taxonomy.
- **Header-based operator identity (`X-Operator`) & single dev token** — replace with OIDC/RBAC for multi-user deployments.
- **Remaining 25-scenario E2E scale-up:** Core 5-category E2E eval (`n=5`) is checked in (`80.0%` top-1, `100%` culprit/citation/recovery); running all 25 scenarios (including ambiguous overlaps & benign anomalies) can be run via `make eval` on Postgres + Docker Compose.

---

## 13. Vobiz Voice Call Alerts (on `CRITICAL` Logs)

When any application logger emits a `CRITICAL` (or `FATAL`) log entry, [`VobizCriticalLogHandler`](apps/api/logging_config.py) asynchronously dispatches [`triggerCriticalCall`](alerting/vobizCaller.py) on a background daemon thread (never blocking requests and guarded against recursive alert loops).

### Environment Variables

Configure these in `.env` (never hardcode secrets):

```bash
VOBIZ_AUTH_ID=your_vobiz_auth_id
VOBIZ_AUTH_TOKEN=your_vobiz_auth_token
VOBIZ_FROM_NUMBER=+14155551234
ONCALL_NUMBERS=+919876543210,+919876543211
PUBLIC_BASE_URL=https://your-subdomain.ngrok-free.app
ALERT_COOLDOWN_SECONDS=600
VOBIZ_MAX_CALLS_PER_HOUR=5
DRY_RUN=false
```

### Testing Locally with ngrok

1. Start the local stack (`uv run python scripts/run_local_stack.py`) so FastAPI listens on `http://127.0.0.1:8000`.
2. Expose port `8000` with ngrok and copy the HTTPS forwarding URL into `PUBLIC_BASE_URL` in `.env`:
   ```bash
   ngrok http 8000
   ```
3. Set `DRY_RUN=true` first to verify payloads in stdout logs without placing real calls, then set `DRY_RUN=false` when ready.

### Triggering a Test `CRITICAL` Error

Trigger via API:

```bash
curl -X POST http://127.0.0.1:8000/vobiz/test-critical \
  -H "Content-Type: application/json" \
  -d '{"message": "Simulated critical database pool exhaustion"}'
```

Or via Python:

```bash
uv run python -c "import logging; from apps.api.logging_config import configure_logging; configure_logging(); logging.getLogger('test').critical('Simulated critical error')"
```

Vobiz will `POST` to `/vobiz/answer?alert_id=...` (returning `<Response><Speak voice="WOMAN" language="en-US" loop="1">...</Speak></Response>`) and `POST` call outcomes to `/vobiz/hangup`.
