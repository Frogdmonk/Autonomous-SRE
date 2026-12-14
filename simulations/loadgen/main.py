"""Realistic weighted e-commerce traffic generator across all 7 microservices."""

from __future__ import annotations

import asyncio
import logging
import os
import random

import httpx

from simulations.services.common.ecom_data import CATALOG_PRODUCTS, PROMO_CODES, SEED_CUSTOMERS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("loadgen")

ALL_SKUS = [p["sku"] for p in CATALOG_PRODUCTS]
CATEGORIES = sorted({p["category"] for p in CATALOG_PRODUCTS})
ACTIVE_PROMOS = [code for code, p in PROMO_CODES.items() if p["active"]]
SEARCH_TERMS = ["earbuds", "keyboard", "coffee", "merino", "charger", "yoga", "serum", "sre"]


async def _send_one(client: httpx.AsyncClient, base_url: str) -> None:
    roll = random.random()
    try:
        if roll < 0.14:
            q = random.choice(SEARCH_TERMS)
            await client.get(f"{base_url}/catalog/search", params={"q": q, "limit": 12})
        elif roll < 0.22:
            if random.random() < 0.5:
                await client.get(f"{base_url}/catalog/trending", params={"limit": 8})
            else:
                await client.get(f"{base_url}/catalog/recommendations/{random.choice(ALL_SKUS)}")
        elif roll < 0.34:
            await client.post(
                f"{base_url}/shipping/rates",
                json={
                    "region": random.choice(["US", "EU", "UK", "IN"]),
                    "weight_kg": round(random.uniform(0.5, 4.5), 2),
                    "subtotal_cents": random.choice([3500, 6200, 9800, 15900]),
                },
            )
        elif roll < 0.44:
            await client.get(f"{base_url}/carts", params={"limit": 10})
        elif roll < 0.52:
            await client.get(f"{base_url}/notifications", params={"limit": 12})
        elif roll < 0.60:
            await client.get(f"{base_url}/shipments", params={"limit": 12})
        elif roll < 0.90:
            cust = random.choice(SEED_CUSTOMERS)
            n_items = random.choice([1, 1, 2, 3])
            picked = random.sample(CATALOG_PRODUCTS, k=n_items)
            items = [{"sku": p["sku"], "quantity": random.choice([1, 1, 2])} for p in picked]
            promo = random.choice(ACTIVE_PROMOS) if random.random() < 0.28 else None
            await client.post(
                f"{base_url}/checkout",
                json={
                    "sku": items[0]["sku"],
                    "quantity": items[0]["quantity"],
                    "items": items,
                    "customer_id": cust["id"],
                    "region": cust["region"],
                    "payment_method": cust["default_payment_method"],
                    "promo_code": promo,
                },
            )
        elif roll < 0.96:
            await client.get(f"{base_url}/orders", params={"limit": 10})
        else:
            r = await client.get(f"{base_url}/orders", params={"limit": 5, "status": "confirmed"})
            if r.status_code == 200:
                ords = r.json().get("orders", [])
                if ords:
                    await client.post(f"{base_url}/orders/{ords[0]['order_id']}/refund")
    except Exception:
        pass


async def run_loadgen() -> None:
    base_url = os.environ.get("CHECKOUT_API_URL", "http://checkout-api:8101")
    rps = max(1.0, float(os.environ.get("LOADGEN_RPS", "5")))
    interval = 1.0 / rps
    logger.info(
        "Starting 7-service e-com loadgen against %s at %.1f rps", base_url, rps
    )

    async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
        while True:
            asyncio.create_task(_send_one(client, base_url))
            await asyncio.sleep(interval)


if __name__ == "__main__":
    asyncio.run(run_loadgen())
