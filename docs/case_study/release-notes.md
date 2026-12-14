# Release Notes — v0.1.0-sprint

## Summary
Initial 7-day sprint prototype of the **Autonomous SRE & Incident Response Agent**.

## Included Capabilities
- **Foundation & Schema**: FastAPI platform API (`/health`, `/ready`, unified error envelope, structured JSON logging with secret redaction), PostgreSQL 16 + `pgvector` schema (`0001_initial_schema`, `0002_remediation_constraints`), append-only `audit_log` DB trigger, ADR-001 to ADR-010, and 5 Mermaid architecture diagrams.
- **Simulated Infrastructure & Observability**: `checkout-api`, `payments-service`, `inventory-service`, `sim-db`, `sim-controller`, `loadgen`, Prometheus + 5 alert rules, Loki + Grafana Alloy (`loki.source.api`, zero `docker.sock`), Tempo (OTLP gRPC), and provisioned Grafana overview dashboard. 25 evaluation scenario variants with strict ground-truth isolation.
- **LangGraph Investigation Agent**: Prometheus alert detector, 10 allowlisted query-template tools, Groq async wrapper with Pydantic validation + 1 repair retry + backoff, deterministic citation validator, and untrusted-telemetry prompt delimiting.
- **Historical Incident Memory (RAG)**: 60 synthetic incidents, 30 independently authored probes, local `fastembed` (`BAAI/bge-small-en-v1.5`, 384-dim) embeddings, semantic/keyword/hybrid RRF retrieval, and measured retrieval evaluation (`Recall@5 = 0.7500`, `MRR = 0.9404` for hybrid).
- **Human Approval & Controlled Remediation**: Discriminated-union allowlist registry, deterministic policy engine, LangGraph `interrupt()` approval gate, single-use `params_hash`-bound approvals with TTL, idempotent executor, live-metric recovery verifier, and 12 passing negative security tests.
- **Operator Dashboard & Evaluation Harness**: Next.js 15 + TypeScript + Tailwind + TanStack Query UI with server-side API proxy (zero browser secrets), live 2s step progress polling, 8-tab incident workspace, postmortem generator, and 25-scenario evaluation harness (`evaluation/run_eval.py`).

## Known Limitations
- Simulated infrastructure and remediation only; not production-ready.
- Synthetic, self-authored scenarios and historical records.
- Header-based operator identity (`X-Operator`), single operator, no OAuth/RBAC.
