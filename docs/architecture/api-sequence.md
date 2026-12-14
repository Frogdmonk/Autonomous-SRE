# API Interaction Sequence

This sequence diagram traces a full incident lifecycle from automated Prometheus alert detection through investigation, human approval, controlled simulated remediation, live recovery verification, and postmortem display in the Next.js dashboard.

- **Day 3**: Alert polling opens an incident; `POST /incidents/:id/investigate` starts a LangGraph run (`thread_id = run_id`), queries Prometheus/Loki/Tempo via named templates, persists evidence, and generates cited hypotheses via Groq.
- **Day 4**: Vector and full-text retrieval against `historical_incidents` runs inside the investigation graph before hypothesis generation.
- **Day 5**: Proposal persistence and `interrupt()` pause the run at `awaiting_approval`; `POST /remediations/:id/approve` (with `X-Operator`) writes the approval and resumes the checkpointed graph to execute via `sim-controller` and verify recovery.
- **Day 6**: The Next.js dashboard proxies all API requests server-side, polls active run progress, submits approvals, and renders `GET /incidents/:id/postmortem`.

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator
  participant UI as Next.js
  participant API as FastAPI
  participant AG as LangGraph
  participant OBS as Prometheus Loki Tempo
  participant LLM as Groq
  participant DB as PostgreSQL
  participant SC as sim-controller
  Note over API,OBS: Detector polls firing alerts and opens an incident
  API->>DB: insert incident, status open
  UI->>API: POST /incidents/:id/investigate
  API->>AG: start run, thread_id = run_id
  AG->>OBS: read-only query templates
  OBS-->>AG: metrics, logs, traces
  AG->>DB: store evidence_items
  AG->>DB: vector and full-text search
  AG->>LLM: hypotheses as typed output
  AG->>LLM: remediation proposal as allowlist schema
  AG->>DB: save proposal, status awaiting_approval
  AG-->>API: interrupt, paused and checkpointed
  UI->>API: GET /incidents/:id (polling)
  Op->>UI: Approve or reject
  UI->>API: POST /remediations/:id/approve with X-Operator
  API->>DB: approval and audit_log
  API->>AG: resume with Command
  AG->>SC: execute allowlisted action
  SC-->>AG: result
  AG->>OBS: verify recovery by polling
  AG->>DB: execution, verification, postmortem
  UI->>API: GET /incidents/:id/postmortem
```
