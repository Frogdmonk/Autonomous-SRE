# Local Deployment Guide

> **Deployment tier**: Verified local prototype via Docker Compose. This project is **not** a production service and must not be deployed against real infrastructure.

## Prerequisites

- 16 GB RAM, 25 GB free disk, Docker Desktop allocated >= 6 GB RAM
- Git 2.40+, Python 3.12 (`uv`), Node.js 22 LTS + `pnpm`, Docker + Compose v2
- Groq API key (`GROQ_API_KEY` + `GROQ_MODEL`) and/or Google Gemini API key (`GEMINI_API_KEY`, default `GEMINI_MODEL=gemini-2.5-flash`) for live LLM investigations. With `LLM_PROVIDER=auto` (default), Groq runs first when configured and automatically falls back to Gemini if Groq is unset or fails (all unit/security/CI tests run with mocked LLMs and zero secrets).

## Step-by-Step Setup

1. Clone and enter the repository:
   ```bash
   git clone <REPO_URL>
   cd Autonomous-SRE
   ```
2. Create `.env` from `.env.example` (never commit `.env`):
   ```bash
   cp .env.example .env
   ```
   Fill in `GROQ_API_KEY` and `GROQ_MODEL`. Optionally set `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` (the stack works fully offline without Langfuse).
3. Start the full stack:
   ```bash
   docker compose up -d --build
   ```
4. Seed the 60 synthetic historical incidents (downloads `BAAI/bge-small-en-v1.5` once into the `embedding-models` volume):
   ```bash
   docker compose exec api python -m memory.ingest
   ```

## Local Service Ports (all bound strictly to `127.0.0.1`)

| Service | URL | Purpose |
| --- | --- | --- |
| Next.js Dashboard | `http://127.0.0.1:3000` | Operator UI (server-side proxy injects `API_DEV_TOKEN`) |
| FastAPI API | `http://127.0.0.1:8000` | Platform API + Swagger at `/docs` |
| Grafana | `http://127.0.0.1:3001` | Provisioned Prometheus, Loki, Tempo dashboard (`admin` / `GRAFANA_ADMIN_PASSWORD`) |
| Prometheus | `http://127.0.0.1:9090` | Metrics scrape & 5 alert rules |
| Loki | `http://127.0.0.1:3100` | Structured log storage |
| Tempo | `http://127.0.0.1:3200` | Distributed trace search (OTLP gRPC on `:4317`) |
| Alloy | `http://127.0.0.1:12345` | Log push receiver (`:3500`) without `docker.sock` |
| `sim-controller` | `http://127.0.0.1:8110` | Token-protected scenario trigger & simulated remediation |
| `checkout-api` / `payments` / `inventory` | `:8101` / `:8102` / `:8103` | Simulated microservices |
| `platform-db` / `sim-db` | `:5432` / `:5433` | Isolated PostgreSQL 16 instances (`platform-db` has `pgvector`) |

## Health Checks

- `curl http://127.0.0.1:8000/health` -> `{"status":"ok"}`
- `curl http://127.0.0.1:8000/ready` -> `{"status":"ready","database":"ok"}` (503 if DB unreachable)
- `http://127.0.0.1:9090/targets` -> `checkout-api`, `payments-service`, `inventory-service` all `UP`

## Troubleshooting

- **HuggingFace Xet download timeout on Windows**: Set `HF_HUB_DISABLE_XET=1` before running local embedding ingestion or retrieval eval.
- **Port conflict on 5432 or 3000**: Stop local Postgres/Next.js or remap host ports in `docker-compose.yml`.
- **Groq rate limits**: Use `--throttle-seconds 3` in `evaluation/run_eval.py` or reduce `--limit 5`.
- **Clean-room reset (destructive)**: `docker compose down -v` deletes all local PostgreSQL, Prometheus, Loki, Tempo, and Grafana volumes.
