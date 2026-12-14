"""Prometheus alert polling incident detector with fingerprint dedup and auto-resolve."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.audit import write_audit
from apps.api.config import Settings
from apps.api.db import get_session_factory
from apps.api.models import Alert, Incident
from integrations.prometheus.client import PrometheusClient

logger = logging.getLogger(__name__)

OPEN_STATUSES = ("open", "investigating", "awaiting_approval", "remediating")


def alert_fingerprint(labels: dict[str, Any]) -> str:
    canonical_keys = {
        k: str(v)
        for k, v in sorted(labels.items())
        if k in ("alertname", "service", "severity", "target")
    }
    encoded = json.dumps(canonical_keys, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


class IncidentDetector:
    """Polls Prometheus firing alerts, deduplicates by fingerprint, and resolves after 2 clears."""

    def __init__(self, prometheus: PrometheusClient, *, clear_threshold: int = 2) -> None:
        self.prometheus = prometheus
        self.clear_threshold = clear_threshold
        self._clear_counts: dict[str, int] = {}

    async def poll_once(self, db: Session) -> dict[str, int]:
        firing = await self.prometheus.firing_alerts()
        firing_by_fp: dict[str, dict[str, Any]] = {}
        for alert in firing:
            labels = dict(alert.get("labels", {}))
            fp = alert_fingerprint(labels)
            firing_by_fp[fp] = alert

        opened = 0
        resolved = 0

        # 1. Open new incidents or refresh firing alerts
        for fp, alert in firing_by_fp.items():
            self._clear_counts.pop(fp, None)
            labels = dict(alert.get("labels", {}))
            annotations = dict(alert.get("annotations", {}))
            alert_name = str(labels.get("alertname", "UnknownAlert"))
            service = str(labels.get("service", "checkout-api"))
            severity = str(labels.get("severity", "warning"))
            if severity not in ("info", "warning", "critical"):
                severity = "warning"

            existing = db.execute(
                select(Incident).where(
                    Incident.fingerprint == fp,
                    Incident.status.in_(OPEN_STATUSES),
                )
            ).scalar_one_or_none()

            if existing is None:
                title = str(annotations.get("summary") or f"{alert_name} on {service}")
                incident = Incident(
                    title=title,
                    status="open",
                    severity=severity,
                    primary_service=service,
                    fingerprint=fp,
                )
                db.add(incident)
                db.flush()

                alert_row = Alert(
                    incident_id=incident.id,
                    alert_name=alert_name,
                    fingerprint=fp,
                    status="firing",
                    labels=labels,
                    annotations=annotations,
                )
                db.add(alert_row)
                write_audit(
                    db,
                    event="incident.opened",
                    actor="incident-detector",
                    actor_type="system",
                    incident_id=incident.id,
                    payload={"fingerprint": fp, "alert_name": alert_name, "service": service},
                )
                opened += 1

        # 2. Check open incidents whose fingerprint is no longer firing
        # Never auto-resolve an incident that is paused awaiting human approval
        open_incidents = list(
            db.execute(
                select(Incident).where(
                    Incident.status.in_(("open", "investigating", "remediating")),
                    Incident.fingerprint.is_not(None),
                )
            ).scalars()
        )
        for inc in open_incidents:
            fp = inc.fingerprint
            if not fp or fp in firing_by_fp:
                continue
            self._clear_counts[fp] = self._clear_counts.get(fp, 0) + 1
            if self._clear_counts[fp] >= self.clear_threshold:
                now = datetime.now(UTC)
                inc.status = "resolved"
                inc.resolved_at = now
                alerts = list(
                    db.execute(
                        select(Alert).where(Alert.incident_id == inc.id, Alert.status == "firing")
                    ).scalars()
                )
                for a in alerts:
                    a.status = "resolved"
                    a.resolved_at = now
                write_audit(
                    db,
                    event="incident.resolved",
                    actor="incident-detector",
                    actor_type="system",
                    incident_id=inc.id,
                    payload={"fingerprint": fp, "reason": "cleared_for_consecutive_polls"},
                )
                self._clear_counts.pop(fp, None)
                resolved += 1

        db.commit()
        return {"firing": len(firing_by_fp), "opened": opened, "resolved": resolved}


async def run_detector_loop(settings: Settings) -> None:
    prom = PrometheusClient(settings.prometheus_url)
    detector = IncidentDetector(prom)
    session_factory = get_session_factory()
    while True:
        try:
            with session_factory() as db:
                stats = await detector.poll_once(db)
                if stats["opened"] or stats["resolved"]:
                    logger.info("Detector poll: %s", stats)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Detector poll failed: %s", exc)
        await asyncio.sleep(settings.detector_poll_interval_seconds)
