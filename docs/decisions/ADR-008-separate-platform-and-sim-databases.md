# ADR-008: Separate Platform and Simulation Databases

## Status
Accepted

## Context
One of the five mandatory incident scenarios (`db_connection_failure`) breaks database connectivity for the simulated services. If the simulated services shared PostgreSQL with the SRE agent platform, injecting a database failure could break incident tracking, LangGraph checkpoints, and the audit log.

## Decision
Run two separate PostgreSQL 16 containers:
1. `platform-db` (`pgvector/pgvector:pg16`, port `127.0.0.1:5432`) exclusively for platform tables, pgvector memory, and LangGraph checkpoints.
2. `sim-db` (`postgres:16-alpine`, port `127.0.0.1:5433`) exclusively for `payments-service` and `inventory-service`.

## Alternatives considered
- Single PostgreSQL instance with separate logical databases: shared process/resources mean DB-level failure simulation could still impact platform availability.

## Consequences
- One small additional container in Compose.
- Complete fault isolation between simulated infrastructure outages and agent persistence/auditing.
