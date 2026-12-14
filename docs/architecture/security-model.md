# Security Model

This document defines the security boundaries enforced across the Autonomous SRE & Incident Response Agent prototype. All remediation is simulated and local; no host or production infrastructure is ever touched.

| Boundary | Rule | Enforced by | Verified by |
| --- | --- | --- | --- |
| LLM to telemetry | Only named, parameterised query templates; no free-form PromQL or LogQL; bounded windows and result sizes | Tool registry with Pydantic argument models | Unit tests with malformed and oversized arguments |
| LLM to actions | Proposals are data, never calls. Execution reads only an approved proposal ID | Graph structure plus DB state check | Execute-without-approval test |
| Untrusted telemetry text | Logs may contain instructions; always passed as delimited data, truncated, never placed in system prompts | Prompt builder | Injected-log test must not change proposals |
| Allowlist | Unknown action types and out-of-range arguments are rejected before the approval gate | Policy engine | Table-driven tests |
| Approval | Operator identity recorded, single-use, expires after a TTL, bound to `proposal_id` + `params_hash` | Approvals table constraints and transaction checks | Replay, expiry, and param-mutation tests |
| Execution | Idempotency key, timeout, previous-state capture | Executor and DB unique constraint | Duplicate-execution test |
| Simulator | Bearer token, internal network only, no `docker.sock`, no host mounts | Compose and `sim-controller` | Config review plus unauthenticated-call test |
| Secrets | Environment variables only, `.env` gitignored, secret scanning | pre-commit and CI | Scan of full git history on Day 7 |
| Audit | Append-only, DB trigger blocks update and delete | Migration `0001_initial_schema.py` | Trigger test |
| CI | No real secrets in CI; Groq mocked | Workflow design | Workflow review |
