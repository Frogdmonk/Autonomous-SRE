# End-to-End Evaluation Report

## Setup

- **Date (UTC)**: 2026-12-13T20:20:14.231469+00:00
- **Git commit SHA**: `uncommitted`
- **LLM model**: `openai/gpt-oss-120b`
- **Embedding model**: `BAAI/bge-small-en-v1.5`
- **Scenarios evaluated (`n`)**: 5
- **Approval operator**: `eval-harness` (auto-approved by harness for unattended measurement; disclosed)

## Aggregate Results

| Metric | Value | n | Notes |
| --- | --- | --- | --- |
| Root-cause top-1 accuracy (category + culprit) | 4/5 (80.0%) | 5 | Deterministic exact match |
| Citation validity | 100.0% | 5 | Gate: 100% |
| Mean key-signal recall | 73.3% | 5 | Share of ground-truth signals cited |
| Tool execution success rate | 100.0% | 5 | From persisted agent_steps |
| Recovery verification correctness | 3/3 | 3 | Effective vs ineffective fixes |
| Investigation completion rate | 100.0% | 5 | Reached validated report |
| Investigation latency (median / P95) | 20.891s / 32.656s | 5 | Start to proposal ready (excludes human wait) |
| End-to-end latency (median / P95) | 41.562s / 50.219s | 5 | Includes verification polling |

## Per-Scenario Results

| Scenario / Variant | Ground Truth | Top Hypothesis | Correct? | Verified? | Lat (s) |
| --- | --- | --- | --- | --- | --- |
| `high_latency:base` | `slow_query` / `inventory-service` | `slow_query` / `inventory-service` | yes | n/a | 10.656 |
| `http_5xx_spike:base` | `bad_deployment` / `payments-service` | `bad_deployment` / `payments-service` | yes | True | 22.906 |
| `db_connection_failure:base` | `database_unavailable` / `sim-db` | `database_unavailable` / `sim-db` | yes | True | 35.094 |
| `cpu_pressure:base` | `resource_exhaustion` / `inventory-service` | `unknown` / `inventory-service` | no | n/a | 20.891 |
| `dependency_failure:base` | `dependency_failure` / `payments-service` | `dependency_failure` / `payments-service` | yes | True | 8.219 |

## Failures

- `cpu_pressure:base`: expected (resource_exhaustion, inventory-service), got (unknown, inventory-service)

## Limitations

- All scenarios, telemetry, history, and remediations are **synthetic and self-authored**.
- Sample size `n` is small; metrics validate prototype behaviour, not production SRE accuracy.
- Root-cause categories are restricted to a fixed 6-value enum.
- Approvals in harness runs are automated under operator `eval-harness`.
- Results depend on Groq model behaviour and rate limits at the time of execution.
