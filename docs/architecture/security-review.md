# Security & Permissions Review

## Scope
Static and automated verification of security boundaries across Docker Compose, FastAPI, LangGraph, `sim-controller`, Next.js frontend proxy, and the database schema.

## Controls Verified

| Control | Verification Method | Status |
| --- | --- | --- |
| Published ports bound to `127.0.0.1` only | Inspection of `docker-compose.yml` | Verified (all 13 host port mappings prefixed with `127.0.0.1:`) |
| Zero `docker.sock` or `/var/lib/docker` mounts | Repo-wide grep + Alloy `loki.source.api` design (ADR-004) | Verified (0 mounts) |
| Secrets via environment variables only | `.env` gitignored; `.env.example` holds placeholders only | Verified (`git ls-files .env` empty) |
| Frontend token isolation | Next.js `/api/proxy/[...path]` injects `API_DEV_TOKEN` server-side; zero `NEXT_PUBLIC_*` secrets | Verified |
| LLM query safety | `TelemetryToolRegistry` exposes 10 named templates with strict Pydantic enums; zero raw PromQL/LogQL/TraceQL | Verified (unit tests) |
| Remediation allowlist & policy engine | `ACTION_REGISTRY` + `evaluate_proposal` reject unknown actions (`run_shell`), out-of-range params (`replicas=50`), shell metacharacters, unknown hypotheses | Verified (negative tests #5, #6) |
| Human approval enforcement | `execute_approved_proposal` re-checks DB approval, TTL expiry, `params_hash` match, proposal-ID binding, and `idempotency_key` | Verified (negative tests #1–#4, #7, #9, #10) |
| `sim-controller` authentication | Constant-time Bearer token check (`SIM_CONTROLLER_TOKEN`) | Verified (negative test #8, 401 without token) |
| Append-only audit log | PostgreSQL trigger `trg_audit_log_no_update_delete` (migration `0001`) + SQLite mirror in security tests | Verified (negative test #11) |
| Untrusted telemetry delimiting | Control chars stripped, closing tag breakouts neutralized, wrapped in `<telemetry_data>` | Verified (negative test #12) |

## Residual Risks (Disclosed Prototype Limitations)

1. **Header-based operator identity (`X-Operator`)**: Suitable for local single-operator attribution (ADR-010), NOT multi-tenant authentication or RBAC.
2. **Shared local dev token (`API_DEV_TOKEN`)**: Intended only for loopback (`127.0.0.1`) use.
3. **Prompt injection mitigation is defence-in-depth, not infallible**: Delimiting reduces instruction hijacking, while the hard security boundary is enforced deterministically in Python (allowlist policy engine + human approval gate + DB-verified executor).
