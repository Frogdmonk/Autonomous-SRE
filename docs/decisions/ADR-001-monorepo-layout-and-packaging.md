# ADR-001: Monorepo Layout and Python Packaging

## Status
Accepted

## Context
The repository organizes code across root-level packages (`apps/`, `agents/`, `workflows/`, `integrations/`, `memory/`, `database/`, `simulations/`, `evaluation/`). Both local CLI runs (`uv run ...`) and Docker builds need clean, consistent imports across these top-level packages without brittle `PYTHONPATH` hacks.

## Decision
Use a single root `pyproject.toml` managed by `uv` (Python 3.12) with `hatchling` declaring all top-level directories as packages, installed editable locally and copied with the Docker build context set to the repository root. Every dependency is justified in one line below:

- `fastapi`: HTTP API framework for platform API, simulated services, and `sim-controller`.
- `uvicorn[standard]`: ASGI server for FastAPI services.
- `pydantic`: Strict typed schemas for telemetry, hypotheses, remediation proposals, and API contracts.
- `pydantic-settings`: Environment-only configuration management without hardcoded secrets.
- `sqlalchemy`: Database engine, connection pooling, and ORM/core queries.
- `psycopg[binary]` & `psycopg-pool`: PostgreSQL v3 driver and connection pool required by SQLAlchemy and LangGraph checkpointer.
- `alembic`: Reproducible SQL schema migrations.
- `pgvector`: PostgreSQL vector column type support for SQLAlchemy/psycopg.
- `httpx`: Typed async HTTP client for observability adapters, `sim-controller`, and load generation.
- `pyyaml`: Parsing `topology.yml` and scenario YAML specifications.
- `tenacity`: Bounded exponential-backoff retries for transient LLM and telemetry errors.
- `prometheus-client`: Exposing RED and DB metrics from simulated services.
- `opentelemetry-*`: Tracing instrumentation and OTLP gRPC export to Tempo.
- `langgraph` & `langgraph-checkpoint-postgres`: Stateful investigation/remediation graph with durable interrupts.
- `langchain-core` & `langchain-groq`: Structured LLM invocation and tool bindings for Groq.
- `langchain-google-genai`: Optional Google Gemini API provider and automatic fallback when Groq is unconfigured or rate-limited.
- `langfuse`: Optional agent trace export to Langfuse Cloud.
- `fastembed`: Local CPU ONNX embeddings (384-dim) for historical incident retrieval.

## Alternatives considered
- Separate `pyproject.toml` per service with workspace members: heavier configuration for a 7-day single-developer sprint.
- Nested `src/` layout: deviates from the requested top-level package layout (`agents/`, `workflows/`, etc.).

## Consequences
- All packages are importable identically locally and inside containers.
- Dockerfiles use the repository root as their build context and copy only the packages they require.
