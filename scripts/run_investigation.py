"""CLI runner to execute one live investigation run against the local API and print the report."""

from __future__ import annotations

import argparse
import json
import sys
import time

import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description="Run an investigation via the platform API")
    parser.add_argument("incident_id", help="UUID of the incident to investigate")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", default="", help="Optional JSON output path")
    parser.add_argument("--poll-timeout", type=int, default=120)
    args = parser.parse_args()

    base = args.api_url.rstrip("/")
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(f"{base}/incidents/{args.incident_id}/investigate")
        resp.raise_for_status()
        run_id = resp.json()["run_id"]
        print(f"Started investigation run_id={run_id} for incident={args.incident_id}")

        deadline = time.monotonic() + args.poll_timeout
        run_data = {}
        while time.monotonic() < deadline:
            r = client.get(f"{base}/runs/{run_id}")
            r.raise_for_status()
            run_data = r.json()
            if run_data["status"] in (
                "awaiting_approval",
                "completed",
                "failed",
                "escalated",
                "rejected",
            ):
                break
            time.sleep(2.0)

        evidence = client.get(f"{base}/incidents/{args.incident_id}/evidence").json()
        hyps = client.get(f"{base}/incidents/{args.incident_id}/hypotheses").json()
        similar = client.get(f"{base}/incidents/{args.incident_id}/similar").json()
        steps = client.get(f"{base}/runs/{run_id}/steps").json()

    bundle = {
        "run": run_data,
        "steps": steps.get("steps", []),
        "evidence": evidence.get("evidence", []),
        "hypotheses": hyps.get("hypotheses", []),
        "similar": similar.get("matches", []),
    }
    text = json.dumps(bundle, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(f"Saved report to {args.output}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
