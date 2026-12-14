# Observability Architecture & Conventions

## Telemetry Signals

| Signal | Collection Path | Convention |
| --- | --- | --- |
| **Logs** | Services -> in-process `LokiPushHandler` -> Grafana Alloy (`:3500`) -> Loki (`:3100`) | One JSON line per event (`ts`, `level`, `service`, `version`, `event`, `msg`, `trace_id`, `span_id`, `route`, `status`, `duration_ms`, `error_type`). Stream labels restricted to `service`, `level`, `env=sim`. Zero `docker.sock` mounts. |
| **Metrics** | Prometheus (`:9090`) scrapes `/metrics` every 5s | `http_requests_total`, `http_request_duration_seconds`, `db_pool_in_use`, `db_pool_size`, `db_errors_total`, `dependency_requests_total`, `app_info`, `service_replicas`, `service_restarts_total`, plus default `process_cpu_seconds_total`. Route templates only (low cardinality). |
| **Traces** | Services -> OTLP gRPC (`:4317`) -> Grafana Tempo (`:3200`) | OpenTelemetry resource attributes `service.name` and `service.version`; `trace_id` injected into JSON logs and linked in Grafana via Loki derived field. |

## Prometheus Alert Rules (`infrastructure/prometheus/rules.yml`)

| Alert | Condition | For | Severity |
| --- | --- | --- | --- |
| `HighLatencyP95` | `p95 > 1.0s` over 1m | `1m` | `warning` |
| `HighErrorRate` | 5xx ratio `> 5%` over 1m | `1m` | `critical` |
| `DatabaseConnectionErrors` | `increase(db_errors_total{type="connection"}[1m]) > 5` | `30s` | `critical` |
| `HighCPU` | `rate(process_cpu_seconds_total[1m]) > 0.8` | `1m` | `warning` |
| `DependencyTimeouts` | `rate(dependency_requests_total{outcome="timeout"}[1m]) > 0.5` | `1m` | `critical` |

## Pinned Container Images

- `pgvector/pgvector:pg16`
- `postgres:16-alpine`
- `prom/prometheus:v2.55.1`
- `grafana/loki:3.2.1`
- `grafana/tempo:2.6.1`
- `grafana/alloy:v1.5.1`
- `grafana/grafana:11.3.1`
