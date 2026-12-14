"""One-command local stack launcher (no Docker Desktop required).

Runs all 7 e-commerce microservices, sim-controller, local Prometheus/Loki/Tempo collector,
loadgen, FastAPI platform API (with SQLite + cached fastembed RAG + live detector), and
the Next.js operator dashboard on 127.0.0.1.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    python_exe = sys.executable
    base_env = dict(os.environ)
    base_env.update(
        {
            "CHECKOUT_API_URL": "http://127.0.0.1:8101",
            "PAYMENTS_SERVICE_URL": "http://127.0.0.1:8102",
            "INVENTORY_SERVICE_URL": "http://127.0.0.1:8103",
            "CATALOG_SEARCH_URL": "http://127.0.0.1:8104",
            "CART_SERVICE_URL": "http://127.0.0.1:8105",
            "SHIPPING_SERVICE_URL": "http://127.0.0.1:8106",
            "NOTIFICATIONS_SERVICE_URL": "http://127.0.0.1:8107",
            "SIM_CONTROLLER_URL": "http://127.0.0.1:8110",
            "SIM_CONTROLLER_TOKEN": base_env.get("SIM_CONTROLLER_TOKEN", "change-me-locally"),
            "LOKI_PUSH_URL": "http://127.0.0.1:9090/loki/api/v1/push",
            "PROMETHEUS_URL": "http://127.0.0.1:9090",
            "LOKI_URL": "http://127.0.0.1:9090",
            "TEMPO_URL": "http://127.0.0.1:9090",
            "DATABASE_URL": "sqlite:///./local_dev.db",
            "EMBEDDING_CACHE_DIR": str(ROOT / ".models"),
            "DETECTOR_ENABLED": "false",
            "TARGET_MONITOR_ENABLED": "true",
            "DETECTOR_POLL_INTERVAL_SECONDS": "5",
            "VERIFY_SETTLE_SECONDS": "4",
            "VERIFY_POLL_SECONDS": "2",
            "VERIFY_TIMEOUT_SECONDS": "30",
            "LOADGEN_RPS": "5",
            "API_BASE_URL": "http://127.0.0.1:8000",
            "API_DEV_TOKEN": base_env.get("API_DEV_TOKEN", "change-me-locally"),
            "HF_HUB_DISABLE_XET": "1",
        }
    )

    specs: list[tuple[str, list[str], Path]] = [
        (
            "payments-service",
            [
                python_exe,
                "-m",
                "uvicorn",
                "simulations.services.payments_service.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8102",
                "--log-level",
                "warning",
            ],
            ROOT,
        ),
        (
            "inventory-service",
            [
                python_exe,
                "-m",
                "uvicorn",
                "simulations.services.inventory_service.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8103",
                "--log-level",
                "warning",
            ],
            ROOT,
        ),
        (
            "catalog-search-service",
            [
                python_exe,
                "-m",
                "uvicorn",
                "simulations.services.catalog_search_service.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8104",
                "--log-level",
                "warning",
            ],
            ROOT,
        ),
        (
            "cart-service",
            [
                python_exe,
                "-m",
                "uvicorn",
                "simulations.services.cart_service.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8105",
                "--log-level",
                "warning",
            ],
            ROOT,
        ),
        (
            "shipping-service",
            [
                python_exe,
                "-m",
                "uvicorn",
                "simulations.services.shipping_service.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8106",
                "--log-level",
                "warning",
            ],
            ROOT,
        ),
        (
            "notifications-service",
            [
                python_exe,
                "-m",
                "uvicorn",
                "simulations.services.notifications_service.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8107",
                "--log-level",
                "warning",
            ],
            ROOT,
        ),
        (
            "checkout-api",
            [
                python_exe,
                "-m",
                "uvicorn",
                "simulations.services.checkout_api.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8101",
                "--log-level",
                "warning",
            ],
            ROOT,
        ),
        (
            "sim-controller",
            [
                python_exe,
                "-m",
                "uvicorn",
                "simulations.controller.app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8110",
                "--log-level",
                "warning",
            ],
            ROOT,
        ),
        (
            "local-obs",
            [
                python_exe,
                "-m",
                "uvicorn",
                "simulations.local_obs.server:app",
                "--host",
                "127.0.0.1",
                "--port",
                "9090",
                "--log-level",
                "warning",
            ],
            ROOT,
        ),
        (
            "api",
            [
                python_exe,
                "-m",
                "uvicorn",
                "apps.api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
                "--log-level",
                "info",
            ],
            ROOT,
        ),
    ]

    procs: list[tuple[str, subprocess.Popen[bytes]]] = []
    try:
        for name, cmd, cwd in specs:
            print(f"[local-stack] Starting {name}...", flush=True)
            procs.append((name, subprocess.Popen(cmd, cwd=cwd, env=base_env)))
        time.sleep(3.0)

        print("[local-stack] Starting loadgen (5 rps)...", flush=True)
        procs.append(
            (
                "loadgen",
                subprocess.Popen(
                    [python_exe, "-m", "simulations.loadgen.main"],
                    cwd=ROOT,
                    env=base_env,
                ),
            )
        )

        pnpm_cmd = "pnpm.cmd" if os.name == "nt" else "pnpm"
        print("[local-stack] Starting Next.js dashboard on http://127.0.0.1:3000 ...", flush=True)
        procs.append(
            (
                "frontend",
                subprocess.Popen(
                    [pnpm_cmd, "exec", "next", "start", "-H", "127.0.0.1", "-p", "3000"],
                    cwd=ROOT / "apps" / "frontend",
                    env=base_env,
                ),
            )
        )

        print(
            "[local-stack] ALL 12 PROCESSES STARTED:\n"
            "  Dashboard:      http://127.0.0.1:3000\n"
            "  Platform API:   http://127.0.0.1:8000/docs\n"
            "  Local Obs API:  http://127.0.0.1:9090/api/v1/alerts\n"
            "  sim-controller: http://127.0.0.1:8110/health\n"
            "  Microservices:  checkout :8101 | payments :8102 | inventory :8103 | "
            "catalog-search :8104 | cart :8105 | shipping :8106 | notifications :8107",
            flush=True,
        )
        while True:
            time.sleep(2.0)
            for name, p in procs:
                if p.poll() is not None:
                    print(
                        f"[local-stack] Process {name} exited with code {p.returncode}", flush=True
                    )
    except KeyboardInterrupt:
        pass
    finally:
        for _, p in procs:
            try:
                p.send_signal(signal.SIGTERM)
            except Exception:
                pass
        for _, p in procs:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
