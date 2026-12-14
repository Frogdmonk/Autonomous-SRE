# API Reference Overview

All endpoints return JSON. Errors follow one unified envelope:

```json
{
  "error": {
    "code": "ERROR_CODE",
    "message": "Human-readable description",
    "details": {}
  }
}
```

## Endpoints

| Method & Path | Purpose | Notes |
| --- | --- | --- |
| `GET /health` | Liveness check | Always 200 when API process is alive |
| `GET /ready` | Readiness check | Runs `SELECT 1` on `platform-db`; 503 if unreachable |
| `GET /dashboard/summary` | Overview metrics, health, recent incidents | Polled by Overview UI |
| `GET /incidents` | List incidents | Optional `?status=active|resolved|<status>` |
| `POST /incidents` | Open manual incident | Returns 201 |
| `GET /incidents/:id` | Incident details, alerts, and runs | 404 if unknown |
| `POST /incidents/:id/investigate` | Start LangGraph investigation run | Returns 202 with `run_id`; supports `?sync=true` |
| `GET /runs/:id` | Run status, model, report | |
| `GET /runs/:id/steps` | Ordered node execution trace | Polled every 2s by UI during active runs |
| `GET /incidents/:id/evidence` | Collected evidence items (`EV-0001`...) | Includes query template, params, summary |
| `GET /incidents/:id/hypotheses` | Ranked validated hypotheses | Separate `supporting_evidence_ids` & `historical_support_ids` |
| `GET /incidents/:id/similar` | Historical RAG matches | Synthetic prior cases with scores and mode |
| `GET /incidents/:id/remediation` | Remediation proposals & approval status | Policy-rejected proposals never shown for approval |
| `POST /remediations/:id/approve` | Approve proposal & resume graph | Requires non-empty `X-Operator`; single-use; bound to `params_hash` |
| `POST /remediations/:id/reject` | Reject proposal & resume to postmortem | Requires non-empty `X-Operator`; never executes |
| `GET /incidents/:id/executions` | Execution history & verification results | Includes `idempotency_key`, `previous_state`, checks |
| `GET /incidents/:id/audit` | Append-only chronological audit trail | DB trigger blocks `UPDATE` and `DELETE` |
| `GET /incidents/:id/postmortem` | Latest DB-grounded Markdown postmortem | |
| `POST /incidents/:id/postmortem/regenerate` | Re-generate postmortem from stored rows | Increments version |
| `GET /sim/scenarios` | Public scenario list (zero ground truth) | |
| `POST /sim/scenarios/:name/trigger` | Trigger simulated fault scenario | Proxied to `sim-controller` with server-side bearer token |
| `POST /sim/reset` | Reset all simulated faults to baseline | |
