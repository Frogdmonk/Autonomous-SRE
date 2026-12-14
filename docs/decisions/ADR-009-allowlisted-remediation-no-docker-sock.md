# ADR-009: Allowlisted Remediation via sim-controller Without docker.sock

## Status
Accepted

## Context
Allowing an LLM or agent runtime to execute shell commands, restart host containers via `docker.sock`, or send arbitrary HTTP requests creates unacceptable blast radius—even in a prototype.

## Decision
All remediation actions are strictly simulated through an internal HTTP service (`sim-controller`, port `127.0.0.1:8110`, `app-net` only) authenticated by a bearer token (`SIM_CONTROLLER_TOKEN`). The agent proposes actions purely as typed Pydantic data from a fixed allowlist (`restart_service`, `rollback_deployment`, `scale_service`, `clear_cache`, `toggle_feature_flag`). A deterministic policy engine validates every proposal before human approval, and `integrations/sim_controller/client.py` exposes only explicit methods for registry actions with no generic request helper. No container mounts `docker.sock`.

## Alternatives considered
- Controlling real Docker containers via `docker.sock`: breaks container isolation and violates the safety boundary.
- Generic webhook/command tool for the LLM: allows prompt-injection escalation into arbitrary actions.

## Consequences
- Every remediation action is bounded, reversible/recorded, auditable, and safe to run on a laptop.
- Clearly documented as a simulated remediation control plane rather than production infrastructure automation.
