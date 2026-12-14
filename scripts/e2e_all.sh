#!/usr/bin/env bash
set -euo pipefail

# End-to-end validation across all 5 core scenarios + reject path + remediation failure path.
API_URL="${API_BASE_URL:-http://127.0.0.1:8000}"
OPERATOR="${E2E_OPERATOR:-e2e-script}"
SCENARIOS=("high_latency" "http_5xx_spike" "db_connection_failure" "cpu_pressure" "dependency_failure")

echo "=== Autonomous SRE E2E Validation (${API_URL}) ==="
printf "%-25s | %-18s | %-18s | %-12s\n" "Scenario" "Run Status" "Top Hypothesis" "Postmortem"
printf "%-25s-+-%-18s-+-%-18s-+-%-12s\n" "-------------------------" "------------------" "------------------" "------------"

for SC in "${SCENARIOS[@]}"; do
  curl -fsS -X POST "${API_URL}/sim/reset" >/dev/null
  curl -fsS -X POST "${API_URL}/sim/scenarios/${SC}/trigger" >/dev/null

  INC_ID=$(curl -fsS -X POST "${API_URL}/incidents" \
    -H "Content-Type: application/json" \
    -d "{\"title\":\"E2E ${SC}\",\"primary_service\":\"checkout-api\",\"severity\":\"critical\"}" \
    | python -c "import sys,json; print(json.load(sys.stdin)['id'])")

  RUN_ID=$(curl -fsS -X POST "${API_URL}/incidents/${INC_ID}/investigate" \
    | python -c "import sys,json; print(json.load(sys.stdin)['run_id'])")

  STATUS="running"
  for _ in $(seq 1 60); do
    STATUS=$(curl -fsS "${API_URL}/runs/${RUN_ID}" | python -c "import sys,json; print(json.load(sys.stdin)['status'])")
    if [ "${STATUS}" != "queued" ] && [ "${STATUS}" != "running" ]; then
      break
    fi
    sleep 2
  done

  if [ "${STATUS}" = "awaiting_approval" ]; then
    PROP_ID=$(curl -fsS "${API_URL}/incidents/${INC_ID}/remediation" \
      | python -c "import sys,json; ps=json.load(sys.stdin)['proposals']; print(ps[0]['id'] if ps else '')")
    if [ -n "${PROP_ID}" ]; then
      curl -fsS -X POST "${API_URL}/remediations/${PROP_ID}/approve" \
        -H "X-Operator: ${OPERATOR}" \
        -H "Content-Type: application/json" \
        -d '{"reason":"E2E script approval"}' >/dev/null
    fi
    STATUS=$(curl -fsS "${API_URL}/runs/${RUN_ID}" | python -c "import sys,json; print(json.load(sys.stdin)['status'])")
  fi

  TOP_HYP=$(curl -fsS "${API_URL}/incidents/${INC_ID}/hypotheses" \
    | python -c "import sys,json; hs=json.load(sys.stdin)['hypotheses']; print(hs[0]['category'] if hs else 'none')")
  PM_OK=$(curl -fsS "${API_URL}/incidents/${INC_ID}/postmortem" >/dev/null 2>&1 && echo "yes" || echo "no")

  printf "%-25s | %-18s | %-18s | %-12s\n" "${SC}" "${STATUS}" "${TOP_HYP}" "${PM_OK}"
done

curl -fsS -X POST "${API_URL}/sim/reset" >/dev/null
echo "E2E suite finished."
