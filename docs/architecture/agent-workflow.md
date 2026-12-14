# Agent Workflow (LangGraph)

This diagram models the typed LangGraph state machine that drives every incident investigation and remediation lifecycle. Rather than a free-form chatbot, every transition is explicit, checkpointed in PostgreSQL via `langgraph-checkpoint-postgres`, and bounded by deterministic validation and human approval gates.

- **Day 3**: `collect_evidence` (Phase A deterministic pack + bounded Phase B tool calls), `normalize_evidence`, `generate_hypotheses`, and deterministic `validate_hypotheses` (citation verification, single-source confidence cap, bounded retries).
- **Day 4**: `retrieve_history` queries PostgreSQL pgvector + FTS memory and attaches prior cases as non-authoritative context.
- **Day 5**: `propose_remediation`, deterministic `policy_check`, `approval_gate` (`interrupt()` checkpointed in Postgres), `execute_action` (re-checks DB approval and params hash), `verify_recovery` (live metrics polling with one alternative retry), and `escalate_to_human`.
- **Day 6**: `generate_postmortem` assembles a factual Markdown postmortem from persisted rows across approved, rejected, failed, and escalated paths.

```mermaid
flowchart TD
  A([Incident opened]) --> B[collect_evidence]
  B --> C[normalize_evidence]
  C --> D[retrieve_history]
  D --> E[generate_hypotheses - LLM]
  E --> F{validate_hypotheses}
  F -->|citations invalid - retry once| E
  F -->|more evidence needed - max 2 loops| B
  F -->|valid| G[propose_remediation - LLM]
  G --> H{policy_check}
  H -->|violates allowlist| X[escalate_to_human]
  H -->|ok| I[approval_gate - interrupt]
  I -->|rejected| P[generate_postmortem]
  I -->|approved| J[execute_action]
  J --> K[verify_recovery]
  K -->|recovered| P
  K -->|not recovered| L{retries left?}
  L -->|yes| G
  L -->|no| X
  X --> P
  P --> Z([Incident closed])
```
