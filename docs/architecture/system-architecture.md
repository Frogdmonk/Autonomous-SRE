# System Architecture

This diagram shows the end-to-end runtime topology of the Autonomous SRE & Incident Response Agent across four boundaries: the Next.js operator dashboard, the FastAPI + LangGraph platform with PostgreSQL/pgvector, the simulated microservices with an isolated `sim-db` and `sim-controller`, and the local observability stack (Prometheus, Loki, Tempo, Grafana Alloy, Grafana).

- **Day 1**: Repository foundation, FastAPI skeleton, `platform-db` (PostgreSQL + pgvector), and Alembic v1 schema.
- **Day 2**: Simulated services (`checkout-api`, `payments-service`, `inventory-service`), `sim-db`, `sim-controller`, `loadgen`, Prometheus, Loki, Tempo, Alloy, Grafana, and typed read-only telemetry adapters.
- **Day 3**: Incident detector polling Prometheus alerts and the LangGraph investigation workflow powered by Groq (with optional Langfuse tracing).
- **Day 4**: Local CPU embeddings via `fastembed`, pgvector + full-text historical incident memory, and retrieval evaluation.
- **Day 5**: Allowlisted remediation proposals, deterministic policy engine, LangGraph `interrupt()` human approval gate, idempotent execution through `sim-controller`, and live-metric recovery verification.
- **Day 6**: Postmortem generation, Next.js + shadcn/ui dashboard with server-side API proxy, and the 25-scenario evaluation harness.

```mermaid
flowchart LR
  subgraph Client
    UI["Next.js Dashboard"]
  end
  subgraph Platform["Platform - Docker Compose"]
    API["FastAPI API"]
    AG["LangGraph Agent Runtime"]
    DET["Incident Detector"]
    PDB[("PostgreSQL + pgvector")]
    EMB["Local embeddings - fastembed"]
  end
  subgraph Sim["Simulated Infrastructure"]
    CO["checkout-api"]
    PA["payments-service"]
    IN["inventory-service"]
    SDB[("sim-db")]
    SC["sim-controller"]
  end
  subgraph Obs["Observability"]
    PR["Prometheus"]
    LO["Loki"]
    TE["Tempo"]
    AL["Grafana Alloy"]
    GR["Grafana"]
  end
  GQ[["Groq API"]]
  LF[["Langfuse"]]
  UI -->|REST + polling| API
  API --> AG
  DET -->|poll firing alerts| PR
  DET --> PDB
  AG -->|read-only query templates| PR
  AG --> LO
  AG --> TE
  AG -->|inference| GQ
  AG -.->|agent traces| LF
  AG --> PDB
  AG --> EMB
  AG -->|approved actions only| SC
  CO --> PA
  CO --> IN
  PA --> SDB
  IN --> SDB
  SC --> CO
  SC --> PA
  SC --> IN
  PR -->|scrape metrics| CO
  PR --> PA
  PR --> IN
  AL -->|container logs| LO
  CO -->|OTLP| TE
  PA -->|OTLP| TE
  IN -->|OTLP| TE
  GR --> PR
  GR --> LO
  GR --> TE
```
