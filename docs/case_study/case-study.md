# Case Study — Autonomous SRE & Incident Response Agent

## Problem
Monitoring alerts tell an on-call engineer *that* something is broken, not *why*—and giving an LLM unrestricted shell access to fix infrastructure is unsafe. Mid-incident triage requires correlating metrics, logs, traces, and prior incident history, forming grounded hypotheses, gating risky actions behind human approval, and verifying recovery independently.

## Engineering Approach
Built as a modular monorepo covering the complete 10-stage incident lifecycle:
1. **Detection**: Background Prometheus alert poller with SHA-256 label fingerprinting and 2-clear-poll auto-resolution.
2. **Controlled Investigation**: LangGraph state machine executing a concurrent Phase A evidence pack + bounded Phase B tool calls through 10 read-only typed query templates (never raw PromQL/LogQL/TraceQL).
3. **Evidence vs. Interpretation**: Code generates `EV-xxxx` evidence rows with deterministic summaries; the LLM cites IDs; a deterministic validator rejects invented IDs, rejects history-only hypotheses, and caps single-source confidence at medium (`<= 0.65`).
4. **Historical Incident Memory (RAG)**: 60 synthetic incidents embedded locally via `fastembed` (`BAAI/bge-small-en-v1.5`, 384 dims) stored in PostgreSQL + pgvector with HNSW cosine index and full-text `tsvector` GIN index, combined via Reciprocal Rank Fusion (`k = 60`).
5. **Human-in-the-Loop Remediation**: Typed discriminated-union proposals validated by a deterministic policy engine, paused at a checkpointed LangGraph `interrupt()`, approved via `X-Operator` bound to `proposal_id` + `params_hash` + TTL, executed idempotently through simulated `sim-controller`, and verified against live metrics for 3 consecutive healthy checks.
6. **Audit & Postmortem**: Append-only `audit_log` protected by a DB trigger and DB-grounded Markdown postmortem generation across approved, rejected, failed, and escalated paths.

## Measured Retrieval & End-to-End Results (Real Runs)
### Historical Retrieval Evaluation (`n = 30` probes)
Evaluated on 60 synthetic incidents and 30 independently phrased probes (`<= 60%` token overlap, 26 graded + 4 no-relevant) with `BAAI/bge-small-en-v1.5`:
- **Semantic (cosine)**: Recall@5 = `0.6731`, MRR = `0.8763`, nDCG@5 = `0.7905`, Negative FP rate = `0.00`
- **Keyword (TF-IDF / FTS OR)**: Recall@5 = `0.6731`, MRR = `0.9038`, nDCG@5 = `0.8068`, Negative FP rate = `1.00`
- **Hybrid (RRF k=60 + `0.69` cosine gate, selected)**: Recall@5 = **`0.7500`**, MRR = **`0.9212`**, nDCG@5 = **`0.8446`**, Negative FP rate = **`0.00`**

### Live Core End-to-End Agent Evaluation (`n = 5` scenarios)
Evaluated live against the 5 core fault scenarios (`high_latency`, `http_5xx_spike`, `db_connection_failure`, `cpu_pressure`, `dependency_failure`) with `openai/gpt-oss-120b` + `gemini-3.5-flash-lite` failover:
- **Root-cause top-1 exact match**: `4/5` (`80.0%`); **Culprit service accuracy**: `5/5` (`100.0%`)
- **Citation validity**: `100.0%`; **Tool execution success**: `100.0%`; **Recovery verified**: `3/3` (`100.0%`)
- **Median latency**: `20.89s` investigation / `41.56s` end-to-end

Full breakdowns: [retrieval-evaluation.md](retrieval-evaluation.md) and [evaluation.md](evaluation.md).

## Key Lessons & Limitations
- Separating **deterministic evidence creation** from **LLM interpretation** is far more reliable than prompt engineering alone.
- Adding a **`0.69` cosine similarity gate** ahead of RRF fusion eliminated all 4 negative false positives (`1.00 -> 0.00`) while keeping top-5 recall at `0.7500`.
- Isolating rolling telemetry buffers across sequential tests and exposing cross-platform `process_cpu_seconds_total` doubled live E2E top-1 accuracy from `40%` (`2/5`) to `80%` (`4/5`).
- All infrastructure, scenarios, and historical records are synthetic and self-authored; full 25-scenario multi-variant evaluation requires `make eval` on Docker Compose.
