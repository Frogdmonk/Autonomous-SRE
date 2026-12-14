# Remediation & Human Approval Architecture

## Guarantees

1. **Proposals are typed data, never tool calls**: The LLM outputs a `RemediationProposalBatch` conforming to `agents/remediation/schemas.py`. It cannot execute shell commands, call arbitrary URLs, or invoke `sim-controller` directly.
2. **Fixed allowlist + deterministic policy engine**: `agents/remediation/policy.py` validates every proposal against `ACTION_REGISTRY` (`restart_service`, `rollback_deployment`, `scale_service`, `clear_cache`, `toggle_feature_flag`), strict Pydantic discriminated-union constraints (`extra="forbid"`, `replicas` 1..5, recorded previous versions, registered feature flags), incident topology neighbourhood, and validated hypothesis linkage (`unknown` category always escalates).
3. **Human approval gate via LangGraph `interrupt()`**: Protected proposals are idempotently upserted into `remediation_proposals` BEFORE calling `interrupt(payload)`, checkpointed by `thread_id = run_id`. Approvals require `X-Operator`, are single-use (`UNIQUE(proposal_id)`), expire after `APPROVAL_TTL_MINUTES` (default 30 min), and bind to `proposal_id` + `params_hash` (SHA-256 of canonical JSON).
4. **DB-reverified idempotent execution**: `agents/remediation/executor.py` re-reads `remediation_proposals` and `approvals` from the database before acting, recomputes `params_hash`, checks TTL and single-use binding, enforces a unique `idempotency_key`, captures `previous_state`, and calls `sim-controller` with a 10s timeout.
5. **Independent recovery verification**: `agents/remediation/verifier.py` waits `VERIFY_SETTLE_SECONDS` (30s) and polls live Prometheus alerts and metrics until 3 consecutive healthy checks pass (or fails honestly when an ineffective fix is applied, allowing 1 alternative retry before escalating).
6. **Append-only audit log**: Every transition writes an `audit_log` row; a database trigger (`trg_audit_log_no_update_delete`) raises on any `UPDATE` or `DELETE`.

## Verification Matrix (12 Negative Security Tests)

All 12 negative security tests live in `tests/security/test_allowlist.py` and `tests/security/test_approval_enforcement.py` and run in CI on every commit.
