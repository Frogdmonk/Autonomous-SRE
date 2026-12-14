"""Operational integrations: Slack Block Kit & HMAC callbacks, webhooks, and SRE runbooks."""

from __future__ import annotations

import hashlib
import hmac
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.models import (
    Incident,
    RemediationProposalRow,
    RunbookRow,
    WebhookIntegrationRow,
)

DEFAULT_RUNBOOKS: list[dict[str, Any]] = [
    {
        "slug": "db-pool-exhaustion",
        "title": "PostgreSQL Connection Pool Exhaustion & sim-db Recovery",
        "service": "sim-db",
        "tags": ["db_down", "connection_refused", "pool_exhausted", "postgresql"],
        "content_markdown": (
            "# PostgreSQL Connection Pool Exhaustion\n\n"
            "## Symptoms\n"
            "- `db_errors_total{type='connection'}` spikes sharply across downstream services\n"
            "- `db_pool_in_use == db_pool_size` (saturation)\n\n"
            "## Mitigation Steps\n"
            "1. Inspect primary DB health and verify active TCP connections.\n"
            "2. Restart `sim-db` cleanly or affected dependent service pool (`restart_service`).\n"
            "3. Confirm error rates drop below 1% over 2 consecutive Prometheus polls."
        ),
    },
    {
        "slug": "bad-deployment-rollback",
        "title": "Bad Release HTTP 5xx Regression — Canary & Deployment Rollback",
        "service": "payments-service",
        "tags": ["error_rate", "bad_deployment", "http_5xx", "rollback"],
        "content_markdown": (
            "# Bad Deployment HTTP 5xx Spike\n\n"
            "## Symptoms\n"
            "- Sharp jump in `http_requests_total{status=~'5..'}` after version bump (`v1.4.2`).\n"
            "- Unhandled exceptions in structured Loki logs.\n\n"
            "## Mitigation Steps\n"
            "1. Correlate deployment SHA/version in Prometheus `app_info`.\n"
            "2. Trigger `rollback_deployment` back to last known good tag `v1.4.0` or `v1.3.9`.\n"
            "3. Verify HTTP 5xx ratio returns to baseline (<0.5%)."
        ),
    },
    {
        "slug": "carrier-shipping-timeout",
        "title": "Shipping Carrier & Downstream Dependency Hang Mitigation",
        "service": "shipping-service",
        "tags": ["hang", "timeout", "504", "dependency_failure"],
        "content_markdown": (
            "# Downstream Hang & 504 Gateway Timeout\n\n"
            "## Symptoms\n"
            "- `dependency_requests_total{outcome='timeout'}` elevated on `checkout-api`.\n"
            "- Multi-span Tempo waterfall shows a single stalled downstream span.\n\n"
            "## Mitigation Steps\n"
            "1. Identify stalled leaf service in Tempo waterfall.\n"
            "2. Restart stalled worker pool (`restart_service`) or enable timeout circuit breaker."
        ),
    },
    {
        "slug": "high-cpu-hotloop",
        "title": "CPU Thread Saturation & Horizontal Autoscaling",
        "service": "checkout-api",
        "tags": ["cpu_burn", "resource_exhaustion", "high_cpu", "scaling"],
        "content_markdown": (
            "# Process CPU Saturation\n\n"
            "## Symptoms\n"
            "- `process_cpu_seconds_total` rate > 0.70 cores.\n"
            "- Rising request queuing latency across API endpoints.\n\n"
            "## Mitigation Steps\n"
            "1. Restart saturated pod (`restart_service`) or autoscale (`scale_service`).\n"
            "2. Confirm CPU usage normalizes below 40%."
        ),
    },
]


def seed_default_runbooks(db: Session) -> int:
    existing = db.execute(select(RunbookRow.id).limit(1)).first()
    if existing is not None:
        return 0
    for rb in DEFAULT_RUNBOOKS:
        db.add(RunbookRow(**rb))
    db.commit()
    return len(DEFAULT_RUNBOOKS)


def search_runbooks(
    db: Session, query: str, *, service: str | None = None, limit: int = 3
) -> list[RunbookRow]:
    rows = list(db.execute(select(RunbookRow)).scalars())
    tokens = {t.strip().lower() for t in query.split() if len(t.strip()) >= 2}
    scored: list[tuple[int, RunbookRow]] = []
    for rb in rows:
        score = 0
        if service and rb.service == service:
            score += 4
        hay = f"{rb.slug} {rb.title} {' '.join(rb.tags or [])} {rb.content_markdown}".lower()
        for tok in tokens:
            if tok in hay:
                score += 2
        if score > 0 or not tokens:
            scored.append((score, rb))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in scored[:limit]]


def verify_slack_signature(
    *,
    signing_secret: str,
    timestamp: str,
    raw_body: bytes,
    signature: str,
    max_age_seconds: int = 300,
) -> bool:
    """Verify Slack X-Slack-Signature (v0=HMAC_SHA256) with anti-replay check."""
    if not signing_secret or not timestamp or not signature:
        return False
    try:
        ts_int = int(timestamp)
    except ValueError:
        return False
    if abs(int(time.time()) - ts_int) > max_age_seconds:
        return False
    basestring = b"v0:" + timestamp.encode("utf-8") + b":" + raw_body
    expected = "v0=" + hmac.new(
        signing_secret.encode("utf-8"), basestring, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def build_slack_approval_blocks(
    *,
    proposal: RemediationProposalRow | None,
    incident: Incident | None,
) -> dict[str, Any]:
    if proposal is None or incident is None:
        prop_id = "00000000-0000-0000-0000-000000000000"
        title = "HighErrorRate on payments-service (sample preview)"
        svc = "payments-service"
        action = "rollback_deployment"
        params = {"target_version": "v1.4.0"}
        risk = "medium"
        rationale = "HTTP 5xx spiked immediately after v1.4.2 rollout."
    else:
        prop_id = str(proposal.id)
        title = incident.title
        svc = proposal.target_service
        action = proposal.action_type
        params = dict(proposal.params or {})
        risk = proposal.risk_level
        rationale = proposal.rationale

    return {
        "text": f"Human Gate Approval Required: {action} on {svc}",
        "blocks": [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": "Autonomous SRE — Human Gate Required"},
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Incident:*\n{title}"},
                    {"type": "mrkdwn", "text": f"*Target Service:*\n`{svc}`"},
                    {"type": "mrkdwn", "text": f"*Allowlisted Action:*\n`{action}`"},
                    {"type": "mrkdwn", "text": f"*Risk Level:*\n{risk.upper()}"},
                ],
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Rationale:* {rationale}\n*Parameters:* `{params}`",
                },
            },
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Approve & Execute"},
                        "style": "primary",
                        "action_id": "sre_approve",
                        "value": f"approve:{prop_id}",
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Reject Proposal"},
                        "style": "danger",
                        "action_id": "sre_reject",
                        "value": f"reject:{prop_id}",
                    },
                ],
            },
        ],
    }


async def dispatch_webhook_event(
    db: Session,
    *,
    event_name: str,
    payload: dict[str, Any],
) -> int:
    rows = list(
        db.execute(
            select(WebhookIntegrationRow).where(WebhookIntegrationRow.enabled.is_(True))
        ).scalars()
    )
    sent = 0
    async with httpx.AsyncClient(timeout=4.0, trust_env=False) as client:
        for wh in rows:
            if wh.events and event_name not in wh.events:
                continue
            try:
                resp = await client.post(
                    wh.webhook_url,
                    json={"event": event_name, "payload": payload},
                )
                wh.last_status = f"HTTP {resp.status_code}"
                wh.last_delivered_at = datetime.now(UTC)
                sent += 1
            except Exception as exc:
                wh.last_status = f"ERR: {str(exc)[:100]}"
    db.commit()
    return sent
