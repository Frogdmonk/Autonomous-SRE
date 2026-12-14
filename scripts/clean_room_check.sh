#!/usr/bin/env bash
set -euo pipefail

# Clean-room validation: starts from fresh volumes using ONLY documented README steps.
# Requires GROQ_API_KEY and GROQ_MODEL in shell environment for live LLM calls.

WORKDIR="$(mktemp -d)"
trap 'rm -rf "${WORKDIR}"' EXIT

echo "=== Clean-room validation in ${WORKDIR} ==="
git clone --local . "${WORKDIR}/repo"
cd "${WORKDIR}/repo"

cp .env.example .env
if [ -n "${GROQ_API_KEY:-}" ]; then
  sed -i "s|^GROQ_API_KEY=.*|GROQ_API_KEY=${GROQ_API_KEY}|" .env
fi
if [ -n "${GROQ_MODEL:-}" ]; then
  sed -i "s|^GROQ_MODEL=.*|GROQ_MODEL=${GROQ_MODEL}|" .env
fi

docker compose down -v
docker compose up -d --build

echo "Waiting for API readiness..."
for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/ready >/dev/null 2>&1; then
    break
  fi
  sleep 3
done

curl -fsS http://127.0.0.1:8000/health && echo ""
curl -fsS http://127.0.0.1:8000/ready && echo ""
curl -fsS http://127.0.0.1:9090/-/healthy && echo "prometheus ok"
curl -fsS http://127.0.0.1:3100/ready && echo "loki ok"
curl -fsS http://127.0.0.1:3200/ready && echo "tempo ok"
curl -fsS http://127.0.0.1:3001/api/health && echo ""
curl -fsS http://127.0.0.1:3000 >/dev/null && echo "frontend ok"

docker compose exec -T api python -m memory.ingest
echo "Clean-room validation PASSED."
