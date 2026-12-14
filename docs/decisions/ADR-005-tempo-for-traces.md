# ADR-005: Grafana Tempo for Distributed Traces

## Status
Accepted

## Context
OpenTelemetry SDKs emit spans but do not store or query them. The agent and operator need to inspect slow or failing traces and pivot from logs via `trace_id`.

## Decision
Add **Grafana Tempo** (`grafana/tempo:2.6.1`, single binary with local storage) accepting OTLP gRPC (`4317`) and OTLP HTTP (`4318`) directly from the simulated services and exposing its HTTP search/query API on port `3200`. Provision Grafana with a Loki derived field linking `trace_id` to Tempo and Tempo trace-to-logs links back to Loki.

## Alternatives considered
- Jaeger + OTel Collector: extra containers and custom Grafana wiring.
- Skipping traces entirely: weakens multi-signal correlation across metrics, logs, and traces.

## Consequences
- One lightweight container provides native Grafana Explore trace waterfalls and HTTP trace search for `integrations/tempo`.
- Adding a standalone OpenTelemetry Collector remains a documented stretch goal.
