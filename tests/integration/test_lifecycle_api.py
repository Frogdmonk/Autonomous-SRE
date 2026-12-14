"""End-to-end lifecycle integration tests using FastAPI, SQLAlchemy DB, and scripted FakeLLM."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from apps.api.config import Settings
from apps.api.main import create_app
from apps.api.models import Base
from apps.api.workflow_runner import WorkflowService
from integrations.groq.client import GroqClient
from integrations.loki.client import LokiClient
from integrations.prometheus.client import PrometheusClient
from integrations.sim_controller.client import SimControllerClient
from integrations.tempo.client import TempoClient


@dataclass
class FakeMsg:
    content: str
    usage_metadata: dict[str, int] | None = None


class ScriptedLLM:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)

    async def ainvoke(self, _messages: list[Any]) -> FakeMsg:
        return FakeMsg(content=self._responses.pop(0) if self._responses else "{}")


def _make_test_app(
    responses: list[str],
    *,
    recover_after_action: bool = True,
) -> tuple[TestClient, list[str]]:
    sim_calls: list[str] = []
    state = {"fixed": False}

    def prom_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/alerts":
            alerts = (
                []
                if (state["fixed"] and recover_after_action)
                else [
                    {
                        "state": "firing",
                        "labels": {
                            "alertname": "HighErrorRate",
                            "service": "payments-service",
                            "severity": "critical",
                        },
                    }
                ]
            )
            return httpx.Response(200, json={"status": "success", "data": {"alerts": alerts}})
        q = req.url.params.get("query", "")
        if "app_info" in q:
            ver = "v1.4.0" if (state["fixed"] and recover_after_action) else "v1.4.2"
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "result": [
                            {
                                "metric": {"service": "payments-service", "version": ver},
                                "value": [1, "1"],
                            }
                        ]
                    },
                },
            )
        val = "0.0" if (state["fixed"] and recover_after_action) else "0.55"
        if "histogram_quantile" in q:
            val = "0.08" if (state["fixed"] and recover_after_action) else "0.4"
        return httpx.Response(
            200,
            json={"status": "success", "data": {"result": [{"metric": {}, "value": [1, val]}]}},
        )

    def loki_handler(_req: httpx.Request) -> httpx.Response:
        line = json.dumps(
            {
                "event": "charge_exception",
                "msg": "Charge failed in payments-service version=v1.4.2",
                "version": "v1.4.2",
                "error_type": "RuntimeError",
            }
        )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "result": [
                        {
                            "stream": {"service": "payments-service", "level": "error"},
                            "values": [["1700000000000000000", line]],
                        }
                    ]
                },
            },
        )

    def tempo_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"traces": []})

    def sim_handler(req: httpx.Request) -> httpx.Response:
        sim_calls.append(f"{req.method} {req.url.path}")
        if req.method == "POST":
            state["fixed"] = True
            return httpx.Response(200, json={"action": req.url.path, "status": "ok"})
        return httpx.Response(200, json={"services": {"payments-service": {"version": "v1.4.2"}}})

    settings = Settings(
        database_url="sqlite:///:memory:",
        detector_enabled=False,
        verify_settle_seconds=0,
        verify_poll_seconds=1,
        verify_timeout_seconds=3,
    )
    app = create_app(settings)
    Base.metadata.create_all(app.state.engine)
    sf = sessionmaker(bind=app.state.engine, autoflush=False, autocommit=False)
    app.state.workflow_service = WorkflowService(
        settings=settings,
        session_factory=sf,
        llm=GroqClient(chat_model=ScriptedLLM(responses)),
        prometheus=PrometheusClient(
            "http://prom.test", transport=httpx.MockTransport(prom_handler)
        ),
        loki=LokiClient("http://loki.test", transport=httpx.MockTransport(loki_handler)),
        tempo=TempoClient("http://tempo.test", transport=httpx.MockTransport(tempo_handler)),
        sim_client=SimControllerClient(
            "http://sim.test", "change-me-locally", transport=httpx.MockTransport(sim_handler)
        ),
    )
    return TestClient(app), sim_calls


HYP_RESPONSE = json.dumps(
    {
        "hypotheses": [
            {
                "id": "HYP-01",
                "category": "bad_deployment",
                "culprit_service": "payments-service",
                "statement": "Version v1.4.2 introduced RuntimeError on /charge",
                "confidence_score": 0.9,
                "supporting_evidence_ids": ["EV-0003", "EV-0008"],
                "missing_evidence": ["Git diff of v1.4.2"],
            }
        ],
        "needs_more_evidence": False,
        "requested_tools": [],
    }
)

PROPOSAL_RESPONSE = json.dumps(
    {
        "proposals": [
            {
                "hypothesis_id": "HYP-01",
                "action_type": "rollback_deployment",
                "target_service": "payments-service",
                "params": {"target_version": "v1.3.9"},
                "rationale": "Revert bad deployment v1.4.2 to known-good v1.3.9",
                "expected_outcome": "5xx error rate drops below 1%",
                "rollback_plan": "Roll forward to v1.4.0 if needed",
            }
        ],
        "escalate": False,
        "escalation_reason": "",
    }
)


def test_full_lifecycle_approve_execute_verify_postmortem() -> None:
    client, sim_calls = _make_test_app([HYP_RESPONSE, PROPOSAL_RESPONSE], recover_after_action=True)

    # 1. Open incident
    inc = client.post(
        "/incidents",
        json={
            "title": "HighErrorRate on payments-service",
            "primary_service": "payments-service",
            "severity": "critical",
        },
    )
    assert inc.status_code == 201
    inc_id = inc.json()["id"]

    # 2. Run investigation -> pauses at awaiting_approval
    inv = client.post(f"/incidents/{inc_id}/investigate?sync=true")
    assert inv.status_code == 202
    assert inv.json()["status"] == "awaiting_approval"
    run_id = inv.json()["run_id"]

    # Nothing executed yet!
    assert [c for c in sim_calls if c.startswith("POST")] == []

    # 3. Inspect evidence, hypotheses, proposals, steps
    assert len(client.get(f"/incidents/{inc_id}/evidence").json()["evidence"]) >= 5
    assert (
        client.get(f"/incidents/{inc_id}/hypotheses").json()["hypotheses"][0]["category"]
        == "bad_deployment"
    )
    assert len(client.get(f"/runs/{run_id}/steps").json()["steps"]) >= 5

    proposals = client.get(f"/incidents/{inc_id}/remediation").json()["proposals"]
    assert len(proposals) == 1
    prop_id = proposals[0]["id"]
    assert proposals[0]["status"] == "awaiting_approval"

    # 4. Double approval rejected after first approval succeeds
    approve = client.post(
        f"/remediations/{prop_id}/approve",
        headers={"X-Operator": "sre-alice"},
        json={"reason": "Verified bad deploy in logs"},
    )
    assert approve.status_code == 200
    assert approve.json()["operator"] == "sre-alice"

    second = client.post(
        f"/remediations/{prop_id}/approve",
        headers={"X-Operator": "sre-bob"},
        json={"reason": "Duplicate click"},
    )
    assert second.status_code == 409

    # 5. Execution, recovery verification, audit trail, postmortem, and dashboard summary
    execs = client.get(f"/incidents/{inc_id}/executions").json()["executions"]
    assert len(execs) == 1
    assert execs[0]["status"] == "succeeded"
    assert execs[0]["verification"]["recovered"] is True

    postmortem = client.get(f"/incidents/{inc_id}/postmortem")
    assert postmortem.status_code == 200
    md = postmortem.json()["markdown"]
    for heading in (
        "## Summary",
        "## Impact",
        "## Timeline",
        "## Root Cause",
        "## Evidence",
        "## Remediation",
        "## Confidence and Limitations",
    ):
        assert heading in md

    audit_events = [a["event"] for a in client.get(f"/incidents/{inc_id}/audit").json()["audit"]]
    assert "approval.approved" in audit_events
    assert "execution.succeeded" in audit_events
    assert "verification.passed" in audit_events
    assert "postmortem.generated" in audit_events

    summary = client.get("/dashboard/summary").json()
    assert summary["counts"]["total"] == 1
    assert summary["health"]["database"] == "ok"


def test_full_lifecycle_reject_path_never_executes_and_generates_postmortem() -> None:
    client, sim_calls = _make_test_app([HYP_RESPONSE, PROPOSAL_RESPONSE])

    inc_id = client.post(
        "/incidents",
        json={
            "title": "HighErrorRate reject test",
            "primary_service": "payments-service",
            "severity": "critical",
        },
    ).json()["id"]

    inv = client.post(f"/incidents/{inc_id}/investigate?sync=true")
    assert inv.json()["status"] == "awaiting_approval"

    prop_id = client.get(f"/incidents/{inc_id}/remediation").json()["proposals"][0]["id"]
    rej = client.post(
        f"/remediations/{prop_id}/reject",
        headers={"X-Operator": "sre-alice"},
        json={"reason": "Will handle manually"},
    )
    assert rej.status_code == 200
    assert rej.json()["decision"] == "rejected"

    # Zero execution calls sent to sim-controller
    assert [c for c in sim_calls if c.startswith("POST")] == []
    assert client.get(f"/incidents/{inc_id}/executions").json()["executions"] == []

    # Postmortem still generated for rejected path
    pm = client.get(f"/incidents/{inc_id}/postmortem")
    assert pm.status_code == 200
    assert "rejected" in pm.json()["markdown"].lower()
