#!/usr/bin/env bash
set -euo pipefail

DAY="${1:-1}"
mkdir -p docs/progress
LOG_FILE="docs/progress/day${DAY}.log"

{
  echo "=========================================="
  echo "Autonomous SRE Agent - Day ${DAY} Verification"
  echo "Timestamp (UTC): $(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  echo "Git SHA: $(git rev-parse --short HEAD 2>/dev/null || echo 'uncommitted')"
  echo "=========================================="
  echo ""
  echo "--- Lint (ruff) ---"
  uv run ruff check .
  uv run ruff format --check .
  echo ""
  echo "--- Tests (pytest) ---"
  uv run pytest -v
  echo ""
  echo "--- Docker Compose config validation ---"
  docker compose config -q && echo "docker compose config: OK"
  echo ""
  echo "--- Secrets check ---"
  if [ -n "$(git ls-files .env 2>/dev/null || true)" ]; then
    echo "ERROR: .env is tracked in git!"
    exit 1
  else
    echo ".env not tracked: OK"
  fi

  if [ "${DAY}" = "1" ] && curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    echo ""
    echo "--- Day 1 Live Checks ---"
    curl -fsS http://127.0.0.1:8000/health && echo ""
    curl -fsS http://127.0.0.1:8000/ready && echo ""
  fi

  if [ "${DAY}" = "5" ]; then
    echo ""
    echo "--- Day 5 Security Negative Tests ---"
    uv run pytest tests/security -v
  fi

  echo ""
  echo "Day ${DAY} verification completed successfully."
} 2>&1 | tee "${LOG_FILE}"
