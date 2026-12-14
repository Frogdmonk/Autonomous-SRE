# ADR-006: Langfuse Cloud Optional Tracing vs Self-Hosted

## Status
Accepted

## Context
Self-hosting Langfuse v3 requires ClickHouse, a Redis/Valkey-compatible store, and S3-compatible object storage, conflicting with both the single-machine memory budget and the explicit exclusion of Valkey.

## Decision
Default to optional **Langfuse Cloud** integration enabled only when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set in the environment (only synthetic data is ever sent). Always persist every agent run and node execution locally in PostgreSQL (`agent_runs` and `agent_steps`) so full observability works with zero external accounts or internet access.

## Alternatives considered
- Self-hosted Langfuse v3 in Docker Compose: violates Valkey exclusion and adds significant RAM/disk overhead.
- No LLM trace storage: reduces debuggability of prompts, latencies, and node transitions.

## Consequences
- Zero local container overhead for LLM observability.
- Full offline traceability via `GET /runs/:id/steps` even when Langfuse credentials are absent.
