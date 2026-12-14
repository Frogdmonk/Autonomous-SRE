# Database ER Diagram

This diagram describes the PostgreSQL + pgvector relational schema stored in `platform-db`. Every table uses UUID primary keys (`gen_random_uuid()`), `timestamptz` timestamps, `jsonb` structured payloads, and explicit `CHECK` constraints for status enums. `audit_log` is enforced append-only via a PostgreSQL trigger that raises an exception on `UPDATE` or `DELETE`.

- **Day 1**: Migration `0001_initial_schema.py` creates the `vector` extension and all v1 tables plus the append-only trigger on `audit_log`.
- **Day 3**: `incidents`, `alerts`, `agent_runs`, `agent_steps`, `evidence_items`, `hypotheses`, and `hypothesis_evidence` are populated by the detector and investigation graph.
- **Day 4**: `historical_incidents` (with 384-dim embeddings and generated `tsvector` + GIN index) and `historical_matches` power hybrid RAG retrieval.
- **Day 5**: Migration `0002_remediation_constraints.py` hardens `remediation_proposals`, `approvals`, `executions` (unique `idempotency_key`), and `verifications`.
- **Day 6**: `postmortems`, `eval_runs`, and `eval_results` store generated reports and deterministic evaluation runs.

```mermaid
erDiagram
  INCIDENTS ||--o{ ALERTS : has
  INCIDENTS ||--o{ AGENT_RUNS : investigated_by
  AGENT_RUNS ||--o{ AGENT_STEPS : records
  AGENT_RUNS ||--o{ EVIDENCE_ITEMS : collects
  AGENT_RUNS ||--o{ HYPOTHESES : produces
  HYPOTHESES ||--o{ HYPOTHESIS_EVIDENCE : cites
  EVIDENCE_ITEMS ||--o{ HYPOTHESIS_EVIDENCE : supports
  HYPOTHESES ||--o{ HISTORICAL_MATCHES : informed_by
  HISTORICAL_INCIDENTS ||--o{ HISTORICAL_MATCHES : matched_as
  AGENT_RUNS ||--o{ REMEDIATION_PROPOSALS : proposes
  REMEDIATION_PROPOSALS ||--o{ APPROVALS : decided_by
  REMEDIATION_PROPOSALS ||--o{ EXECUTIONS : executed_as
  EXECUTIONS ||--o| VERIFICATIONS : verified_by
  INCIDENTS ||--o| POSTMORTEMS : summarized_in
  INCIDENTS ||--o{ AUDIT_LOG : logged_in

  INCIDENTS {
    uuid id PK
    text title
    text status
    text severity
    text primary_service
    timestamptz opened_at
    timestamptz resolved_at
  }
  ALERTS {
    uuid id PK
    uuid incident_id FK
    text fingerprint
    jsonb labels
    timestamptz fired_at
  }
  AGENT_RUNS {
    uuid id PK
    uuid incident_id FK
    text status
    text model
    timestamptz started_at
    timestamptz finished_at
  }
  AGENT_STEPS {
    uuid id PK
    uuid run_id FK
    text node
    int latency_ms
    jsonb output_ref
    text error
  }
  EVIDENCE_ITEMS {
    uuid id PK
    uuid run_id FK
    text source
    text template_id
    jsonb params
    text summary
    jsonb data
  }
  HYPOTHESES {
    uuid id PK
    uuid run_id FK
    text category
    text culprit_service
    float confidence
    jsonb missing_evidence
  }
  HYPOTHESIS_EVIDENCE {
    uuid hypothesis_id FK
    uuid evidence_id FK
    text stance
  }
  HISTORICAL_INCIDENTS {
    uuid id PK
    text title
    text root_cause
    text resolution
    vector embedding "384 dims"
    tsvector search_tsv
  }
  HISTORICAL_MATCHES {
    uuid hypothesis_id FK
    uuid historical_id FK
    float score
  }
  REMEDIATION_PROPOSALS {
    uuid id PK
    uuid run_id FK
    text action_type
    jsonb params
    bool protected
    text status
  }
  APPROVALS {
    uuid id PK
    uuid proposal_id FK
    text decision
    text operator
    text reason
    timestamptz decided_at
  }
  EXECUTIONS {
    uuid id PK
    uuid proposal_id FK
    text idempotency_key
    text status
    jsonb result
    jsonb previous_state
  }
  VERIFICATIONS {
    uuid id PK
    uuid execution_id FK
    bool recovered
    jsonb checks
  }
  POSTMORTEMS {
    uuid id PK
    uuid incident_id FK
    text markdown
  }
  AUDIT_LOG {
    bigint id PK
    uuid incident_id FK
    text actor
    text actor_type
    text event
    jsonb payload
    timestamptz ts
  }
```
