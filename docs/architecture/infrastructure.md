# Infrastructure Architecture

This diagram shows the local Docker Compose networking and container layout on a single developer machine. All published host ports bind strictly to `127.0.0.1`, no container mounts `docker.sock` or `/var/lib/docker`, and platform storage (`platform-db`) is strictly isolated from simulated failure injection (`sim-db`).

- **Day 1**: `platform-db` (pgvector/pgvector:pg16) and `api` on `app-net`.
- **Day 2**: `sim-db`, `checkout-api`, `payments-service`, `inventory-service`, `sim-controller`, `loadgen`, plus `prometheus`, `loki`, `tempo`, `alloy`, and `grafana` across `app-net` and `obs-net`.
- **Day 6**: `frontend` (Next.js App Router on `127.0.0.1:3000`) talking exclusively to `api` through a server-side proxy route handler.
- **Security boundary**: `sim-controller` attaches only to `app-net`, requires a bearer token (`SIM_CONTROLLER_TOKEN`), and triggers in-process fault or simulated remediation state only.

```mermaid
flowchart TB
  subgraph Host["Developer machine - ports bound to 127.0.0.1"]
    subgraph appnet["Network: app-net"]
      web["frontend :3000"]
      api["api :8000"]
      pdb[("platform-db :5432")]
      sc["sim-controller :8110"]
      co["checkout-api :8101"]
      pa["payments-service :8102"]
      inv["inventory-service :8103"]
      sdb[("sim-db :5433")]
      lg["loadgen"]
    end
    subgraph obsnet["Network: obs-net"]
      prom["prometheus :9090"]
      loki["loki :3100"]
      tempo["tempo :3200, OTLP :4317"]
      alloy["alloy :12345"]
      graf["grafana :3001"]
    end
  end
  web --> api
  api --> pdb
  api --> sc
  api --> prom
  api --> loki
  api --> tempo
  lg --> co
  co --> pa
  co --> inv
  pa --> sdb
  inv --> sdb
  prom --> co
  alloy --> loki
  graf --> prom
  graf --> loki
  graf --> tempo
```
