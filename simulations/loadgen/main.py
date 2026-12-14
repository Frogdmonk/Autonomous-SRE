"""Steady synthetic traffic generator targeting checkout-api."""

from __future__ import annotations

import asyncio
import logging
import os
import random

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("loadgen")

SKUS = ["SKU-100", "SKU-200", "SKU-300"]


async def _send_one(client: httpx.AsyncClient, base_url: str) -> None:
    sku = random.choice(SKUS)
    try:
        if random.random() < 0.7:
            await client.post(
                f"{base_url}/checkout",
                json={"sku": sku, "quantity": 1, "amount_cents": random.choice([999, 2499, 4999])},
            )
        else:
            await client.get(f"{base_url}/catalog", params={"sku": sku})
    except Exception:
        pass


async def run_loadgen() -> None:
    base_url = os.environ.get("CHECKOUT_API_URL", "http://checkout-api:8101")
    rps = max(1.0, float(os.environ.get("LOADGEN_RPS", "10")))
    interval = 1.0 / rps
    logger.info("Starting loadgen against %s at %.1f rps", base_url, rps)

    async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
        while True:
            asyncio.create_task(_send_one(client, base_url))
            await asyncio.sleep(interval)


if __name__ == "__main__":
    asyncio.run(run_loadgen())
