# ADR-002: LangGraph with PostgreSQL Checkpointer

## Status
Accepted

## Context
The incident response workflow must pause at a human approval gate (`interrupt()`) and resume later—including after an API container restart—without losing evidence, hypotheses, or proposal state.

## Decision
Use `langgraph` for the typed incident state machine and `langgraph-checkpoint-postgres` backed by the existing `platform-db` PostgreSQL instance, keyed by `thread_id = str(run_id)`.

## Alternatives considered
- In-memory `MemorySaver`: loses paused approval runs whenever the API restarts.
- Temporal workflow engine: explicitly excluded as a non-goal due to operational complexity and memory footprint.

## Consequences
- Approval pauses survive container restarts.
- Because LangGraph re-executes the interrupted node from its start upon resume, all database writes before `interrupt()` in `approval_gate` must be idempotent upserts keyed by proposal ID.
