# ADR-004: Grafana Alloy for Log Shipping Without docker.sock

## Status
Accepted

## Context
Promtail has reached end-of-life, and scraping Docker container logs from `/var/lib/docker` or mounting `/var/run/docker.sock` violates the project's security model and is not portable on Docker Desktop.

## Decision
Use **Grafana Alloy** (`grafana/alloy:v1.5.1`) exposing `loki.source.api` on port `3500` and forwarding to Loki via `loki.write` with static label `env=sim`. Simulated services push structured JSON logs to Alloy via an in-process batched background `LokiPushHandler` (1s flush, non-blocking, drops and counts on failure, low-cardinality labels `service` and `level` only; `trace_id` kept inside the JSON line).

## Alternatives considered
- Promtail with `/var/run/docker.sock`: deprecated and breaks the no-`docker.sock` security rule.
- Pushing directly to Loki without Alloy: skips the collector tier; remains the documented fallback if Alloy misbehaves.

## Consequences
- Zero host socket or container log-file mounts.
- Clean separation between application logging and Loki ingestion pipelines.
