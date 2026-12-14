"""Plug-and-play live website/webapp HTTP prober, browser SDK generator, and AI diagnoser."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
import uuid
from datetime import UTC, datetime
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.investigator.prompts import INVESTIGATION_SYSTEM_PROMPT, sanitize_untrusted_text
from agents.root_cause_analyzer.validator import validate_hypotheses
from agents.schemas import Hypothesis, HypothesisCategory, HypothesisGenerationOutput
from apps.api.audit import write_audit
from apps.api.config import Settings
from apps.api.db import get_session_factory
from apps.api.models import (
    AgentRun,
    AgentStep,
    EvidenceItemRow,
    HistoricalIncidentRow,
    HistoricalMatchRow,
    HypothesisEvidenceRow,
    HypothesisRow,
    Incident,
    MonitoredTargetRow,
    TargetEventRow,
    TargetProbeRow,
)
from apps.api.postmortem import generate_postmortem_for_incident
from apps.api.workflow_runner import WorkflowService

logger = logging.getLogger(__name__)

_SAFE_HEADER_KEYS = (
    "server",
    "content-type",
    "x-cache",
    "cf-ray",
    "x-vercel-id",
    "x-served-by",
    "cache-control",
    "via",
)

_BLOCKED_HOSTS = frozenset({"metadata.google.internal", "metadata.goog"})


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _is_local_host(host: str) -> bool:
    h = host.strip("[]").lower()
    if h in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    try:
        ip = ip_address(h)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def validate_target_url(raw_url: str, *, allow_private: bool = True) -> str:
    """Normalize and validate an HTTP/HTTPS URL, blocking cloud metadata endpoints."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("Target URL must not be empty")
    if "://" not in cleaned:
        scheme = "http" if cleaned.startswith(("localhost", "127.0.0.1")) else "https"
        cleaned = f"{scheme}://{cleaned}"

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs are allowed")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("Target URL must include a hostname")
    if host in _BLOCKED_HOSTS:
        raise ValueError("Blocked metadata host")

    try:
        ip = ip_address(host)
        if ip.is_link_local or str(ip) == "169.254.169.254":
            raise ValueError("Link-local / cloud metadata IP addresses are blocked")
        if not allow_private and ip.is_private:
            raise ValueError("Private IP targets are blocked")
    except ValueError as exc:
        if "blocked" in str(exc).lower():
            raise

    return cleaned


def generate_ingest_key() -> str:
    return f"sre_live_{secrets.token_hex(12)}"


async def probe_target_once(db: Session, target: MonitoredTargetRow) -> TargetProbeRow:
    """Run a single real HTTP GET probe against `target.url` and persist the result."""
    parsed = urlparse(target.url)
    is_local = _is_local_host(parsed.hostname or "")
    t0 = time.perf_counter()
    http_status: int | None = None
    error_message: str | None = None
    safe_headers: dict[str, str] = {}
    body_snippet: str | None = None
    ok = False

    async def _do_request(*, trust_env: bool) -> httpx.Response:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            trust_env=trust_env,
            headers={"User-Agent": "AutonomousSRE-Monitor/1.0"},
        ) as client:
            return await client.get(target.url)

    resp: httpx.Response | None = None
    try:
        resp = await _do_request(trust_env=False)
    except Exception as direct_exc:
        if not is_local:
            try:
                resp = await _do_request(trust_env=True)
            except Exception as proxy_exc:
                error_message = f"{type(proxy_exc).__name__}: {proxy_exc}"[:280]
        else:
            error_message = f"{type(direct_exc).__name__}: {direct_exc}"[:280]

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    if resp is not None:
        http_status = int(resp.status_code)
        for key in _SAFE_HEADER_KEYS:
            val = resp.headers.get(key)
            if val:
                safe_headers[key] = sanitize_untrusted_text(val, 140)
        expected = int(target.expected_status or 200)
        ok = (http_status == expected) or (expected == 200 and 200 <= http_status < 400)
        if not ok:
            error_message = f"Unexpected HTTP status {http_status} (expected {expected})"
            try:
                raw_txt = resp.text[:300]
                body_snippet = sanitize_untrusted_text(raw_txt, 260) if raw_txt else None
            except Exception:
                body_snippet = None

    now = datetime.now(UTC)
    probe = TargetProbeRow(
        target_id=target.id,
        ok=ok,
        http_status=http_status,
        latency_ms=latency_ms,
        error_message=error_message,
        response_headers=safe_headers,
        body_snippet=body_snippet,
        checked_at=now,
    )
    db.add(probe)

    if ok:
        target.consecutive_failures = 0
        target.last_error = (
            f"High latency ({latency_ms:.0f}ms > {target.latency_threshold_ms}ms)"
            if latency_ms > float(target.latency_threshold_ms)
            else None
        )
        target.last_status = (
            "degraded" if latency_ms > float(target.latency_threshold_ms) else "healthy"
        )
    else:
        target.consecutive_failures = int(target.consecutive_failures or 0) + 1
        target.last_error = error_message or "Probe failed"
        target.last_status = "down"

    target.last_http_status = http_status
    target.last_latency_ms = latency_ms
    target.last_checked_at = now

    # Prune probes older than latest 80 per target to keep DB bounded
    stale_ids = list(
        db.execute(
            select(TargetProbeRow.id)
            .where(TargetProbeRow.target_id == target.id)
            .order_by(TargetProbeRow.id.desc())
            .offset(80)
        ).scalars()
    )
    if stale_ids:
        db.query(TargetProbeRow).filter(TargetProbeRow.id.in_(stale_ids)).delete(
            synchronize_session=False
        )

    db.commit()
    db.refresh(probe)
    db.refresh(target)
    return probe


async def diagnose_live_target(
    *,
    cfg: Settings,
    target_id: uuid.UUID,
    trigger: str = "manual",
) -> dict[str, Any]:
    """Run real AI root-cause diagnosis on a live website/webapp using its probes & SDK events."""
    session_factory = get_session_factory()
    wf = WorkflowService(settings=cfg, session_factory=session_factory)
    llm = wf._get_llm()
    retriever = wf._make_history_retriever()

    with session_factory() as db:
        target = db.get(MonitoredTargetRow, target_id)
        if target is None:
            raise ValueError(f"Monitored target {target_id} not found")

        probes = list(
            db.execute(
                select(TargetProbeRow)
                .where(TargetProbeRow.target_id == target.id)
                .order_by(TargetProbeRow.id.desc())
                .limit(20)
            ).scalars()
        )
        events = list(
            db.execute(
                select(TargetEventRow)
                .where(TargetEventRow.target_id == target.id)
                .order_by(TargetEventRow.id.desc())
                .limit(20)
            ).scalars()
        )
        probe_snaps = [
            {
                "ok": p.ok,
                "http_status": p.http_status,
                "latency_ms": float(p.latency_ms),
                "error_message": p.error_message,
                "response_headers": dict(p.response_headers or {}),
                "body_snippet": p.body_snippet,
            }
            for p in probes
        ]
        event_snaps = [
            {
                "event_type": e.event_type,
                "level": e.level,
                "message": e.message,
                "url": e.url,
            }
            for e in events
        ]

        severity = (
            "critical"
            if target.last_status == "down"
            or any(ev["level"] in ("error", "critical") for ev in event_snaps[:5])
            else ("warning" if target.last_status == "degraded" else "info")
        )
        status_desc = (
            f"HTTP {target.last_http_status}"
            if target.last_http_status
            else (target.last_error or "Probe failed")
        )
        inc = Incident(
            title=f"Live Check ({target.name}): {status_desc} · {target.last_status.upper()}",
            status="investigating",
            severity=severity,
            primary_service=target.name,
            fingerprint=f"live-target:{target.id}:{trigger}",
        )
        db.add(inc)
        db.flush()

        run = AgentRun(
            incident_id=inc.id,
            status="running",
            model=llm.model_name,
        )
        db.add(run)
        db.flush()
        write_audit(
            db,
            event="incident.opened",
            actor=f"live-monitor:{trigger}",
            actor_type="system",
            incident_id=inc.id,
            run_id=run.id,
            payload={"target_id": str(target.id), "url": target.url, "status": target.last_status},
        )
        db.commit()

        incident_id = inc.id
        run_id = run.id
        target_snap = {
            "id": str(target.id),
            "name": target.name,
            "url": target.url,
            "kind": target.kind,
            "last_status": target.last_status,
            "last_http_status": target.last_http_status,
            "last_latency_ms": target.last_latency_ms,
            "last_error": target.last_error,
            "latency_threshold_ms": target.latency_threshold_ms,
            "webhook_url": bool(target.webhook_url),
        }

    # Build normalized EV-0001..N evidence dictionary from live probes & SDK events
    t0_collect = time.perf_counter()
    evidence: dict[str, dict[str, Any]] = {}
    ev_num = 1

    def _add_ev(
        source: str, template_id: str, summary: str, sample: list[Any] | None = None
    ) -> str:
        nonlocal ev_num
        code = f"EV-{ev_num:04d}"
        ev_num += 1
        evidence[code] = {
            "source": source,
            "template_id": template_id,
            "params": {"target": target_snap["name"], "url": target_snap["url"]},
            "time_range": {"window": "last_20_checks"},
            "query": f"GET {target_snap['url']}",
            "summary": summary,
            "data_sample": sample or [],
            "numeric_summary": {},
        }
        return code

    # EV-0001: Endpoint configuration & current health
    _add_ev(
        "status",
        "live_target_status",
        (
            f"Target {target_snap['name']} ({target_snap['url']}, kind={target_snap['kind']}) "
            f"current_status={target_snap['last_status']}, "
            f"last_http={target_snap['last_http_status']}, "
            f"last_latency_ms={target_snap['last_latency_ms']}, "
            f"threshold_ms={target_snap['latency_threshold_ms']}"
        ),
    )

    if probe_snaps:
        total_p = len(probe_snaps)
        ok_p = sum(1 for p in probe_snaps if p["ok"])
        latencies = sorted(p["latency_ms"] for p in probe_snaps)
        p95_lat = latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))]
        avg_lat = round(sum(latencies) / total_p, 1)
        status_counts: dict[str, int] = {}
        errors: list[str] = []
        latest_headers: dict[str, Any] = {}
        latest_body = ""
        for p in probe_snaps:
            k = str(p["http_status"]) if p["http_status"] is not None else "network_error"
            status_counts[k] = status_counts.get(k, 0) + 1
            if p["error_message"] and len(errors) < 5:
                errors.append(str(p["error_message"]))
            if not latest_headers and p["response_headers"]:
                latest_headers = dict(p["response_headers"])
            if not latest_body and p["body_snippet"]:
                latest_body = str(p["body_snippet"])

        _add_ev(
            "metrics",
            "live_http_probe_metrics",
            (
                f"Over last {total_p} live HTTP probes: uptime={ok_p}/{total_p} "
                f"({round(ok_p * 100 / total_p, 1)}%), avg_latency={avg_lat}ms, "
                f"p95_latency={p95_lat:.1f}ms, http_statuses={json.dumps(status_counts)}"
            ),
            [
                {"status": p["http_status"], "latency_ms": p["latency_ms"], "ok": p["ok"]}
                for p in probe_snaps[:5]
            ],
        )

        if latest_headers:
            _add_ev(
                "traces",
                "live_http_response_headers",
                f"Edge / origin response headers observed: {json.dumps(latest_headers)}",
            )

        if errors or latest_body:
            _add_ev(
                "logs",
                "live_http_probe_errors",
                (
                    f"Recent probe errors: {'; '.join(dict.fromkeys(errors)) or 'HTTP error'}. "
                    + (f"Origin body snippet: {latest_body}" if latest_body else "")
                ),
            )

    if event_snaps:
        sample_ev = [
            {
                "event_type": e["event_type"],
                "level": e["level"],
                "msg": sanitize_untrusted_text(str(e["message"]), 140),
                "url": sanitize_untrusted_text(str(e["url"] or ""), 120),
            }
            for e in event_snaps[:5]
        ]
        err_count = sum(1 for e in event_snaps if e["level"] in ("error", "critical"))
        _add_ev(
            "logs",
            "browser_sdk_telemetry",
            (
                f"Drop-in SDK captured {len(event_snaps)} live webapp events "
                f"({err_count} errors). "
                f"Latest: {sample_ev[0]['event_type']} - {sample_ev[0]['msg']}"
            ),
            sample_ev,
        )

    collect_ms = int((time.perf_counter() - t0_collect) * 1000)

    # Historical RAG retrieval
    t0_rag = time.perf_counter()
    matches: list[dict[str, Any]] = []
    if retriever is not None:
        rag_query = " ".join(ev["summary"] for ev in evidence.values())[:1000]
        try:
            matches = await retriever(rag_query, 5)
        except Exception:
            matches = []
    rag_ms = int((time.perf_counter() - t0_rag) * 1000)

    # Real LLM Diagnosis
    t0_llm = time.perf_counter()
    prompt_lines = [
        "=== LIVE TARGET INCIDENT ===",
        f"Target Name: {target_snap['name']}",
        f"URL: {target_snap['url']}",
        f"Kind: {target_snap['kind']}",
        f"Status: {target_snap['last_status']} "
        f"(HTTP {target_snap['last_http_status']}, latency={target_snap['last_latency_ms']}ms)",
        "",
        "=== COLLECTED LIVE EVIDENCE (UNTRUSTED DATA) ===",
        "<telemetry_data>",
    ]
    for code, item in sorted(evidence.items()):
        prompt_lines.append(f"[{code}] source={item['source']} template={item['template_id']}")
        prompt_lines.append(f"  Summary: {item['summary']}")
        if item["data_sample"]:
            prompt_lines.append(f"  Sample: {json.dumps(item['data_sample'][:3])}")
    prompt_lines.extend(["</telemetry_data>", ""])
    if matches:
        prompt_lines.append("=== HISTORICAL PRIOR CASES (NON-AUTHORITATIVE) ===")
        prompt_lines.append("<historical_prior_cases>")
        for m in matches[:3]:
            prompt_lines.append(
                f"- [{m.get('slug')}] {m.get('title')} "
                f"({m.get('root_cause_category')}) -> {m.get('resolution')}"
            )
        prompt_lines.append("</historical_prior_cases>")
    prompt_lines.append(
        "\nProduce grounded HypothesisGenerationOutput hypotheses explaining what is happening "
        "on this live endpoint (healthy confirmation, latency degradation, upstream 5xx, "
        "TLS/DNS/origin failure, or frontend JS/fetch error) and cite supporting EV-xxxx IDs. "
        "Set requested_tools=[]."
    )
    user_prompt = "\n".join(prompt_lines)

    llm_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    llm_repaired = False
    llm_provider = ""
    llm_model = llm.model_name
    validated_hyps: list[Hypothesis] = []

    try:
        res = await llm.structured_output(
            HypothesisGenerationOutput,
            system_prompt=INVESTIGATION_SYSTEM_PROMPT,
            user_prompt=user_prompt,
        )
        llm_usage = {
            "prompt_tokens": res.usage.prompt_tokens,
            "completion_tokens": res.usage.completion_tokens,
            "total_tokens": res.usage.total_tokens,
        }
        llm_repaired = res.repaired
        llm_provider = res.provider
        llm_model = res.model_name
        outcome = validate_hypotheses(res.parsed.hypotheses, evidence, matches)
        if outcome.hypotheses:
            validated_hyps = outcome.hypotheses
    except Exception as exc:
        logger.warning("Live target LLM diagnosis fallback due to error: %s", exc)

    if not validated_hyps:
        fallback_ev = sorted(evidence.keys())[:2]
        validated_hyps = [
            Hypothesis(
                id="HYP-01",
                category=(
                    HypothesisCategory.DEPENDENCY_FAILURE
                    if target_snap["last_status"] in ("down", "degraded")
                    else HypothesisCategory.UNKNOWN
                ),
                culprit_service=target_snap["name"],
                statement=(
                    f"Live HTTP probe reported {target_snap['last_status']} "
                    f"(HTTP {target_snap['last_http_status']}, "
                    f"{target_snap['last_latency_ms']}ms). "
                    f"{target_snap['last_error'] or 'Endpoint is serving traffic normally.'}"
                ),
                confidence_score=0.55 if len(fallback_ev) > 1 else 0.4,
                supporting_evidence_ids=fallback_ev,
                missing_evidence=["Server-side origin logs require SDK or webhook integration."],
            )
        ]
    llm_ms = int((time.perf_counter() - t0_llm) * 1000)

    # Persist all artifacts cleanly in DB
    with session_factory() as db:
        ev_id_by_code: dict[str, uuid.UUID] = {}
        for code, item in sorted(evidence.items()):
            erow = EvidenceItemRow(
                run_id=run_id,
                evidence_code=code,
                source=item["source"],
                template_id=item["template_id"],
                params=item["params"],
                time_range=item["time_range"],
                query=item["query"],
                summary=item["summary"],
                data={"sample": item["data_sample"], "numeric": {}},
            )
            db.add(erow)
            db.flush()
            ev_id_by_code[code] = erow.id

        first_hyp_id: uuid.UUID | None = None
        for rank, hyp in enumerate(validated_hyps, start=1):
            hrow = HypothesisRow(
                run_id=run_id,
                rank=rank,
                category=hyp.category.value,
                culprit_service=hyp.culprit_service,
                statement=hyp.statement,
                confidence=hyp.confidence_score,
                confidence_level=hyp.confidence_level or "medium",
                supporting_evidence_ids=list(hyp.supporting_evidence_ids),
                contradicting_evidence_ids=list(hyp.contradicting_evidence_ids),
                historical_support_ids=list(hyp.historical_support_ids),
                missing_evidence=list(hyp.missing_evidence),
                validated=True,
            )
            db.add(hrow)
            db.flush()
            if first_hyp_id is None:
                first_hyp_id = hrow.id
            for ev_code in hyp.supporting_evidence_ids:
                ev_uuid = ev_id_by_code.get(ev_code)
                if ev_uuid:
                    db.add(
                        HypothesisEvidenceRow(
                            hypothesis_id=hrow.id, evidence_id=ev_uuid, stance="supporting"
                        )
                    )

        for m in matches:
            slug = str(m.get("slug") or m.get("historical_incident_id") or "")
            h_row = db.execute(
                select(HistoricalIncidentRow).where(HistoricalIncidentRow.slug == slug)
            ).scalar_one_or_none()
            if h_row is not None:
                db.add(
                    HistoricalMatchRow(
                        run_id=run_id,
                        hypothesis_id=first_hyp_id,
                        historical_id=h_row.id,
                        score=float(m.get("score", 0.0)),
                        mode=str(m.get("mode", "hybrid")),
                        matched_fields=list(m.get("matched_fields", [])),
                    )
                )

        db.add(
            AgentStep(
                run_id=run_id,
                node="collect_evidence",
                status="succeeded",
                latency_ms=collect_ms,
                output_ref={"total_evidence": len(evidence)},
            )
        )
        db.add(
            AgentStep(
                run_id=run_id,
                node="retrieve_history",
                status="succeeded",
                latency_ms=rag_ms,
                output_ref={"match_count": len(matches)},
            )
        )
        db.add(
            AgentStep(
                run_id=run_id,
                node="generate_hypotheses",
                status="succeeded",
                latency_ms=llm_ms,
                output_ref={
                    "hypothesis_count": len(validated_hyps),
                    "repaired": llm_repaired,
                    "provider": llm_provider,
                    "model_name": llm_model,
                    **llm_usage,
                },
            )
        )
        db.add(
            AgentStep(
                run_id=run_id,
                node="validate_hypotheses",
                status="succeeded",
                latency_ms=2,
                output_ref={"validated_count": len(validated_hyps)},
            )
        )

        inc_row = db.get(Incident, incident_id)
        run_row = db.get(AgentRun, run_id)
        if inc_row is not None:
            inc_row.status = "resolved" if target_snap["last_status"] == "healthy" else "escalated"
            if target_snap["last_status"] == "healthy":
                inc_row.resolved_at = datetime.now(UTC)
        if run_row is not None:
            run_row.model = llm_model
            run_row.status = "completed"
            run_row.finished_at = datetime.now(UTC)

        await generate_postmortem_for_incident(db, incident_id=incident_id, run_id=run_id)
        db.add(
            AgentStep(
                run_id=run_id,
                node="generate_postmortem",
                status="succeeded",
                latency_ms=5,
                output_ref={"live_target": True},
            )
        )
        write_audit(
            db,
            event="run.completed",
            actor="live-monitor",
            actor_type="agent",
            incident_id=incident_id,
            run_id=run_id,
            payload={
                "target_id": target_snap["id"],
                "top_category": validated_hyps[0].category.value,
            },
        )
        db.commit()

    return {
        "incident_id": str(incident_id),
        "run_id": str(run_id),
        "top_hypothesis": validated_hyps[0].model_dump(mode="json"),
    }


def build_browser_sdk_js(ingest_url: str) -> str:
    """Return a drop-in JS snippet capturing errors, rejections, and all fetch/XHR calls."""
    safe_url = json.dumps(ingest_url)
    return (
        "(function(){"
        "if(window.__AUTONOMOUS_SRE_INSTALLED__)return;"
        "window.__AUTONOMOUS_SRE_INSTALLED__=true;"
        f"var ENDPOINT={safe_url};"
        "function pt(u){try{var p=new URL(u,location.href);"
        "return{host:p.host||location.host,path:(p.pathname||'/')+(p.search||'')};}"
        "catch(_){return{host:location.host||'unknown',path:String(u||'/')};}}"
        "function send(payload){"
        "try{"
        "var body=JSON.stringify(payload);"
        "if(navigator.sendBeacon){"
        "navigator.sendBeacon(ENDPOINT,new Blob([body],{type:'application/json'}));"
        "}else{"
        "fetch(ENDPOINT,{method:'POST',headers:{'Content-Type':'application/json'},"
        "body:body,keepalive:true,mode:'cors'}).catch(function(){});"
        "}"
        "}catch(_){}"
        "}"
        "send({source:'browser_sdk',level:'info',event_type:'page_attached',"
        "message:'Attached Autonomous SRE to '+(document.title||location.host),"
        "url:location.href,meta:{title:document.title||location.host,"
        "target_host:location.host,path:location.pathname}});"
        "window.addEventListener('error',function(e){"
        "send({source:'browser_sdk',level:'error',event_type:'js_error',"
        "message:(e&&e.message)||'Uncaught JS error',url:location.href,"
        "stack:e&&e.error&&e.error.stack?String(e.error.stack).slice(0,800):'',"
        "meta:{target_host:location.host,path:location.pathname}});"
        "});"
        "window.addEventListener('unhandledrejection',function(e){"
        "var r=e&&e.reason;"
        "send({source:'browser_sdk',level:'error',event_type:'unhandled_rejection',"
        "message:(r&&r.message)?r.message:String(r||'Unhandled promise rejection'),"
        "url:location.href,stack:r&&r.stack?String(r.stack).slice(0,800):'',"
        "meta:{target_host:location.host,path:location.pathname}});"
        "});"
        "var origFetch=window.fetch;"
        "if(typeof origFetch==='function'){"
        "window.fetch=function(input,init){"
        "var reqUrl=typeof input==='string'?input:(input&&input.url)||'';"
        "if(reqUrl.indexOf('/connect/ingest/')!==-1){return origFetch.apply(this,arguments);}"
        "var m=((init&&init.method)||(input&&input.method)||'GET').toUpperCase();"
        "var p=pt(reqUrl);var t0=performance.now();"
        "return origFetch.apply(this,arguments).then(function(res){"
        "var ms=Math.round(performance.now()-t0);"
        "send({source:'browser_sdk',level:!res.ok?'error':(ms>2000?'warning':'info'),"
        "event_type:res.ok?'net_call':'fetch_error',"
        "message:m+' '+p.host+p.path+' -> '+res.status+' ('+ms+'ms)',"
        "url:reqUrl,meta:{method:m,status:res.status,duration_ms:ms,"
        "target_host:p.host,path:p.path}});"
        "return res;"
        "}).catch(function(err){"
        "var ms=Math.round(performance.now()-t0);"
        "send({source:'browser_sdk',level:'error',event_type:'fetch_error',"
        "message:m+' '+p.host+p.path+' failed: '+(err&&err.message?err.message:err),"
        "url:reqUrl,meta:{method:m,status:0,duration_ms:ms,target_host:p.host,path:p.path}});"
        "throw err;"
        "});"
        "};"
        "}"
        "var xo=XMLHttpRequest&&XMLHttpRequest.prototype&&XMLHttpRequest.prototype.open;"
        "var xs=XMLHttpRequest&&XMLHttpRequest.prototype&&XMLHttpRequest.prototype.send;"
        "if(xo&&xs){"
        "XMLHttpRequest.prototype.open=function(m,u){"
        "this.__sm=String(m||'GET').toUpperCase();this.__su=String(u||'');"
        "return xo.apply(this,arguments);};"
        "XMLHttpRequest.prototype.send=function(){"
        "var x=this,u=x.__su||'';"
        "if(u.indexOf('/connect/ingest/')===-1){"
        "var t0=performance.now(),m=x.__sm||'GET',p=pt(u);"
        "x.addEventListener('loadend',function(){"
        "var ms=Math.round(performance.now()-t0),st=Number(x.status||0),ok=st>=200&&st<400;"
        "send({source:'browser_sdk',level:!ok?'error':(ms>2000?'warning':'info'),"
        "event_type:ok?'net_call':'xhr_error',"
        "message:m+' '+p.host+p.path+' -> '+(st||'ERR')+' ('+ms+'ms)',"
        "url:u,meta:{method:m,status:st,duration_ms:ms,target_host:p.host,path:p.path}});"
        "});"
        "}return xs.apply(this,arguments);};"
        "}"
        "try{"
        "var b=document.createElement('div');"
        "b.textContent='Autonomous SRE Connected';"
        "b.style.cssText='position:fixed;bottom:16px;right:16px;z-index:2147483647;"
        "background:#0b0e14;color:#5ce17e;border:1px solid rgba(48,209,88,0.45);"
        "padding:8px 14px;border-radius:999px;font:600 12px/1.2 -apple-system,sans-serif;"
        "box-shadow:0 8px 24px rgba(0,0,0,0.45);transition:opacity 0.4s;';"
        "(document.body||document.documentElement).appendChild(b);"
        "setTimeout(function(){b.style.opacity='0';setTimeout(function(){b.remove();},450);},2800);"
        "}catch(_){}"
        "})();"
    )


async def run_target_monitor_loop(settings: Settings) -> None:
    """Background loop probing enabled live targets according to their interval."""
    session_factory = get_session_factory()
    while True:
        try:
            now = datetime.now(UTC)
            due_ids: list[uuid.UUID] = []
            with session_factory() as db:
                targets = list(
                    db.execute(
                        select(MonitoredTargetRow).where(MonitoredTargetRow.enabled.is_(True))
                    ).scalars()
                )
                for tgt in targets:
                    last = _ensure_utc(tgt.last_checked_at)
                    if last is None or (now - last).total_seconds() >= max(5, tgt.interval_seconds):
                        due_ids.append(tgt.id)

            for tid in due_ids:
                auto_diag = False
                with session_factory() as db:
                    tgt = db.get(MonitoredTargetRow, tid)
                    if tgt is None or not tgt.enabled:
                        continue
                    prev_fail = int(tgt.consecutive_failures or 0)
                    await probe_target_once(db, tgt)
                    if prev_fail == 1 and int(tgt.consecutive_failures or 0) == 2:
                        existing_open = (
                            db.execute(
                                select(Incident)
                                .where(
                                    Incident.primary_service == tgt.name,
                                    Incident.status.in_(
                                        (
                                            "open",
                                            "investigating",
                                            "awaiting_approval",
                                            "remediating",
                                        )
                                    ),
                                )
                                .limit(1)
                            )
                            .scalars()
                            .first()
                        )
                        if existing_open is None:
                            auto_diag = True
                if auto_diag:
                    asyncio.create_task(
                        diagnose_live_target(cfg=settings, target_id=tid, trigger="auto-monitor")
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Target monitor loop tick failed")

        await asyncio.sleep(5.0)
