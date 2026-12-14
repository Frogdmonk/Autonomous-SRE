"""End-to-end evaluation harness over up to 25 simulated scenarios.

Ground truth is loaded exclusively via `load_eval_scenarios()` and is NEVER exposed to the agent.
Auto-approval uses the explicit `eval-harness` operator identity and is disclosed in every report.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from apps.api.config import get_settings
from evaluation.scoring import ScenarioScore, aggregate_scores, score_scenario_run
from simulations.scenarios.loader import EvalScenarioCase, load_eval_scenarios

CORE_SCENARIO_NAMES = (
    "high_latency",
    "http_5xx_spike",
    "db_connection_failure",
    "cpu_pressure",
    "dependency_failure",
)

DEFAULT_REPORT_MD = Path(__file__).resolve().parents[1] / "docs" / "case_study" / "evaluation.md"
DEFAULT_RESULTS_DIR = Path(__file__).resolve().parent / "results"


def _git_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL, text=True
        ).strip()
    except Exception:
        return "uncommitted"


def _render_eval_markdown(
    *,
    metadata: dict[str, Any],
    summary: dict[str, Any],
    rows: list[dict[str, Any]],
) -> str:
    lines = [
        "# End-to-End Evaluation Report",
        "",
        "## Setup",
        "",
        f"- **Date (UTC)**: {metadata['timestamp_utc']}",
        f"- **Git commit SHA**: `{metadata['commit_sha']}`",
        f"- **LLM model**: `{metadata['model']}`",
        f"- **Embedding model**: `{metadata['embedding_model']}`",
        f"- **Scenarios evaluated (`n`)**: {summary.get('n', 0)}",
        f"- **Approval operator**: `{metadata['operator']}` "
        "(auto-approved by harness for unattended measurement; disclosed)",
        "",
        "## Aggregate Results",
        "",
        "| Metric | Value | n | Notes |",
        "| --- | --- | --- | --- |",
        f"| Root-cause top-1 accuracy (category + culprit) | "
        f"{summary.get('root_cause_top1_exact', 0)}/{summary.get('n', 0)} "
        f"({summary.get('root_cause_top1_accuracy', 0.0):.1%}) | {summary.get('n', 0)} | "
        "Deterministic exact match |",
        f"| Citation validity | {summary.get('citation_validity_rate', 0.0):.1%} | "
        f"{summary.get('n', 0)} | Gate: 100% |",
        f"| Mean key-signal recall | {summary.get('mean_key_signal_recall', 0.0):.1%} | "
        f"{summary.get('n', 0)} | Share of ground-truth signals cited |",
        f"| Tool execution success rate | {summary.get('mean_tool_success_rate', 0.0):.1%} | "
        f"{summary.get('n', 0)} | From persisted agent_steps |",
        f"| Recovery verification correctness | "
        f"{summary.get('recovery_verified_correct', 0)}/{summary.get('recovery_verified_n', 0)} | "
        f"{summary.get('recovery_verified_n', 0)} | Effective vs ineffective fixes |",
        f"| Investigation completion rate | {summary.get('completion_rate', 0.0):.1%} | "
        f"{summary.get('n', 0)} | Reached validated report |",
        f"| Investigation latency (median / P95) | "
        f"{summary.get('investigation_latency_median_s')}s / "
        f"{summary.get('investigation_latency_p95_s')}s | {summary.get('n', 0)} | "
        "Start to proposal ready (excludes human wait) |",
        f"| End-to-end latency (median / P95) | "
        f"{summary.get('e2e_latency_median_s')}s / {summary.get('e2e_latency_p95_s')}s | "
        f"{summary.get('n', 0)} | Includes verification polling |",
        "",
        "## Per-Scenario Results",
        "",
        "| Scenario / Variant | Ground Truth | Top Hypothesis | Correct? | Verified? | Lat (s) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append(
            f"| `{r['scenario_name']}:{r['variant_name']}` | "
            f"`{r['ground_truth_category']}` / `{r['ground_truth_service']}` | "
            f"`{r['top_category']}` / `{r['top_service']}` | "
            f"{'yes' if r['top1_exact_match'] else 'no'} | "
            f"{r['recovery_correct'] if r['recovery_correct'] is not None else 'n/a'} | "
            f"{r['investigation_latency_s']} |"
        )

    failures = [r for r in rows if r.get("failure_reason")]
    lines.extend(["", "## Failures", ""])
    if failures:
        for f in failures:
            lines.append(f"- `{f['scenario_name']}:{f['variant_name']}`: {f['failure_reason']}")
    else:
        lines.append("- None recorded in this run.")

    lines.extend(
        [
            "",
            "## Limitations",
            "",
            "- All scenarios, telemetry, history, and remediations are "
            "**synthetic and self-authored**.",
            "- Sample size `n` is small; metrics validate prototype behaviour, "
            "not production SRE accuracy.",
            "- Root-cause categories are restricted to a fixed 6-value enum.",
            "- Approvals in harness runs are automated under operator `eval-harness`.",
            "- Results depend on Groq model behaviour and rate limits at the time of execution.",
        ]
    )
    return "\n".join(lines) + "\n"


def _run_one_case(
    client: httpx.Client,
    api_url: str,
    case: EvalScenarioCase,
    *,
    operator: str,
    baseline_wait_s: float,
    poll_timeout_s: float,
) -> tuple[ScenarioScore, dict[str, Any]]:
    # 1. Reset simulation & wait briefly for baseline
    client.post(f"{api_url}/sim/reset").raise_for_status()
    if baseline_wait_s > 0:
        time.sleep(baseline_wait_s)

    # 2. Trigger scenario variant and wait briefly for telemetry scrape/logs
    client.post(
        f"{api_url}/sim/scenarios/{case.scenario_name}/trigger",
        json={"variant": case.variant_name},
    ).raise_for_status()
    time.sleep(4.0)

    # 3. Open or locate incident
    t_start = time.monotonic()
    primary_svc = case.fault_steps[0].service if case.fault_steps else "checkout-api"
    inc = client.post(
        f"{api_url}/incidents",
        json={
            "title": f"Eval scenario {case.scenario_name} ({case.variant_name})",
            "primary_service": primary_svc,
            "severity": "critical" if case.expected_alerts else "warning",
        },
    ).json()
    inc_id = inc["id"]

    # 4. Run investigation
    inv = client.post(f"{api_url}/incidents/{inc_id}/investigate").json()
    run_id = inv["run_id"]

    deadline = time.monotonic() + poll_timeout_s
    run_data: dict[str, Any] = {}
    while time.monotonic() < deadline:
        run_data = client.get(f"{api_url}/runs/{run_id}").json()
        if run_data.get("status") in (
            "awaiting_approval",
            "completed",
            "failed",
            "escalated",
            "rejected",
        ):
            break
        time.sleep(2.0)

    inv_latency = round(time.monotonic() - t_start, 3)

    # 5. Auto-approve as disclosed `eval-harness` operator if awaiting approval
    if run_data.get("status") == "awaiting_approval":
        props = client.get(f"{api_url}/incidents/{inc_id}/remediation").json().get("proposals", [])
        awaiting = [p for p in props if p.get("status") == "awaiting_approval"]
        if awaiting:
            client.post(
                f"{api_url}/remediations/{awaiting[0]['id']}/approve",
                headers={"X-Operator": operator},
                json={"reason": "Automated evaluation harness approval"},
            )
            run_data = client.get(f"{api_url}/runs/{run_id}").json()

    e2e_latency = round(time.monotonic() - t_start, 3)

    hyps = client.get(f"{api_url}/incidents/{inc_id}/hypotheses").json().get("hypotheses", [])
    evidence = client.get(f"{api_url}/incidents/{inc_id}/evidence").json().get("evidence", [])
    steps = client.get(f"{api_url}/runs/{run_id}/steps").json().get("steps", [])
    execs = client.get(f"{api_url}/incidents/{inc_id}/executions").json().get("executions", [])

    executed = execs[0] if execs else None
    verification = executed.get("verification") if executed else None

    score = score_scenario_run(
        case,
        hypotheses=hyps,
        evidence=evidence,
        steps=steps,
        executed_action=executed,
        verification=verification,
        run_status=str(run_data.get("status", "failed")),
        investigation_latency_s=inv_latency,
        e2e_latency_s=e2e_latency,
    )
    top = hyps[0] if hyps else {}
    row = {
        "scenario_name": case.scenario_name,
        "variant_name": case.variant_name,
        "incident_id": inc_id,
        "run_id": run_id,
        "ground_truth_category": case.ground_truth.root_cause_category,
        "ground_truth_service": case.ground_truth.culprit_service,
        "top_category": top.get("category", "none"),
        "top_service": top.get("culprit_service", "none"),
        "top1_exact_match": score.top1_exact_match,
        "citation_valid": score.citation_valid,
        "key_signal_recall": score.key_signal_recall,
        "tool_success_rate": score.tool_success_rate,
        "recovery_correct": score.recovery_correct,
        "completed": score.completed,
        "investigation_latency_s": score.investigation_latency_s,
        "e2e_latency_s": score.e2e_latency_s,
        "failure_reason": score.failure_reason,
    }
    return score, row


def main() -> int:
    parser = argparse.ArgumentParser(description="Autonomous SRE 25-scenario evaluation harness")
    parser.add_argument(
        "--api-url", default=os.environ.get("API_BASE_URL", "http://127.0.0.1:8000")
    )
    parser.add_argument("--limit", type=int, default=25, help="Max scenarios to execute (e.g. 5)")
    parser.add_argument(
        "--core-only",
        action="store_true",
        help="Run the 5 core failure-category base scenarios (1 per category)",
    )
    parser.add_argument("--throttle-seconds", type=float, default=2.0)
    parser.add_argument("--baseline-wait", type=float, default=5.0)
    parser.add_argument("--poll-timeout", type=float, default=180.0)
    parser.add_argument("--resume", action="store_true", help="Resume from checkpoint JSON")
    args = parser.parse_args()

    cfg = get_settings()
    operator = os.environ.get("EVAL_OPERATOR", "eval-harness")
    results_dir = Path(os.environ.get("EVAL_RESULTS_DIR", str(DEFAULT_RESULTS_DIR)))
    results_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = results_dir / "eval_checkpoint.json"

    cases = load_eval_scenarios()
    if args.core_only:
        by_name = {
            c.scenario_name: c
            for c in cases
            if c.scenario_name in CORE_SCENARIO_NAMES and c.variant_name == "base"
        }
        cases = [by_name[name] for name in CORE_SCENARIO_NAMES if name in by_name]
    cases = cases[: args.limit]
    rows: list[dict[str, Any]] = []
    done_keys: set[str] = set()
    if args.resume and checkpoint_path.exists():
        rows = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        done_keys = {f"{r['scenario_name']}:{r['variant_name']}" for r in rows}

    scores: list[ScenarioScore] = []
    headers = {"X-API-Token": cfg.api_dev_token}
    with httpx.Client(timeout=90.0, trust_env=False, headers=headers) as client:
        for case in cases:
            key = f"{case.scenario_name}:{case.variant_name}"
            if key in done_keys:
                continue
            print(f"[eval] Running {key} ...")
            score, row = _run_one_case(
                client,
                args.api_url.rstrip("/"),
                case,
                operator=operator,
                baseline_wait_s=args.baseline_wait,
                poll_timeout_s=args.poll_timeout,
            )
            scores.append(score)
            rows.append(row)
            checkpoint_path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
            if args.throttle_seconds > 0:
                time.sleep(args.throttle_seconds)

    summary = aggregate_scores(scores)
    metadata = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "commit_sha": _git_sha(),
        "model": cfg.groq_model or cfg.gemini_model or "unset",
        "embedding_model": cfg.embedding_model,
        "operator": operator,
    }
    payload = {"metadata": metadata, "summary": summary, "rows": rows}
    payload_text = json.dumps(payload, indent=2) + "\n"
    (results_dir / "latest_eval.json").write_text(payload_text, encoding="utf-8")
    (results_dir / "e2e_eval_summary.json").write_text(payload_text, encoding="utf-8")
    DEFAULT_REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_REPORT_MD.write_text(
        _render_eval_markdown(metadata=metadata, summary=summary, rows=rows),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
