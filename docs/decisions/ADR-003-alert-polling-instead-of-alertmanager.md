# ADR-003: Alert Polling Instead of Alertmanager

## Status
Accepted

## Context
The platform needs to detect firing Prometheus alerts and open deduplicated incident rows automatically while keeping container count and configuration complexity bounded for local Docker Compose execution.

## Decision
Implement an in-process background detector (`apps/api/detector.py`) that polls Prometheus `GET /api/v1/alerts` on a configurable interval (default 10s), deduplicates by a deterministic SHA-256 fingerprint of alert labels, opens incidents when alerts fire, and resolves incidents after their alerts are absent for 2 consecutive polls.

## Alternatives considered
- Running Prometheus Alertmanager with webhook routing to FastAPI: adds an extra container, routing YAML, and webhook auth surface for minimal prototype gain.

## Consequences
- Fewer moving parts and trivially unit-testable with a fake Prometheus transport.
- Slightly higher detection latency (up to one poll interval) compared to push webhooks; documented as a prototype simplification.
