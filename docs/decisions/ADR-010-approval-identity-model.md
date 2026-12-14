# ADR-010: Operator Identity and Frontend Proxy Security Model

## Status
Accepted

## Context
Multi-tenant authentication (OAuth/OIDC/RBAC) is explicitly out of scope for this 7-day single-operator local prototype, yet human approvals must record who approved/rejected an action and browser code must never expose backend API tokens.

## Decision
1. Approvals require an explicit `X-Operator` HTTP header (non-empty operator identifier) recorded in `approvals` and `audit_log`.
2. Backend mutation endpoints optionally verify a shared dev token (`X-API-Token` matching `API_DEV_TOKEN`).
3. The Next.js frontend routes all backend calls through a server-side proxy route handler (`/api/proxy/[...path]`) that injects `API_DEV_TOKEN` server-side from environment variables (`API_DEV_TOKEN` is never prefixed with `NEXT_PUBLIC_`).
4. Frontend dependencies `@tanstack/react-query` (2s active-run polling) and `openapi-typescript` (typed API client generation) are added solely to keep client/server contracts type-safe and responsive.

## Alternatives considered
- Full OIDC/Auth0/NextAuth setup: unnecessary complexity for a single-developer local prototype.
- Calling FastAPI directly from browser JS with `NEXT_PUBLIC_API_TOKEN`: leaks the shared token to browser DevTools and bundles.

## Consequences
- Clean audit attribution (`X-Operator`) and zero secrets in browser bundles.
- Header-based identity is explicitly disclosed as a known prototype limitation and NOT production authentication.
