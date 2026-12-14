"""Unit tests for production-grade e-commerce catalog, inventory, payments & saga."""

from __future__ import annotations

from fastapi.testclient import TestClient

from simulations.services.cart_service.app import create_cart_app
from simulations.services.catalog_search_service.app import create_catalog_search_app
from simulations.services.common.ecom_data import (
    CATALOG_PRODUCTS,
    PROMO_CODES,
    SEED_CUSTOMERS,
    calculate_order_totals,
)
from simulations.services.inventory_service.app import create_inventory_app
from simulations.services.notifications_service.app import create_notifications_app
from simulations.services.payments_service.app import create_payments_app
from simulations.services.shipping_service.app import create_shipping_app


def test_ecom_seed_catalog_customers_and_promos() -> None:
    assert len(CATALOG_PRODUCTS) == 60
    assert len(SEED_CUSTOMERS) == 25
    assert len(PROMO_CODES) == 8
    skus = {p["sku"] for p in CATALOG_PRODUCTS}
    assert {"SKU-100", "SKU-200", "SKU-300"}.issubset(skus)

    totals = calculate_order_totals(subtotal_cents=10000, region="US", promo_code="SAVE10")
    assert totals["discount_cents"] == 1000
    assert totals["applied_promo"] == "SAVE10"
    assert totals["shipping_cents"] == 0
    assert totals["total_cents"] > 9000


def test_inventory_multi_warehouse_reserve_and_release() -> None:
    client = TestClient(create_inventory_app())

    listing = client.get("/items?category=Electronics&limit=20").json()
    assert listing["total"] == 10
    assert len(listing["items"]) == 10

    before = client.get("/items/SKU-100").json()
    avail_before = before["available"]
    assert avail_before > 0
    assert before["warehouses"]["us-east-1"] > 0

    res = client.post(
        "/reserve",
        json={
            "items": [{"sku": "SKU-100", "quantity": 3}, {"sku": "SKU-200", "quantity": 2}],
            "region": "US",
            "order_id": "ORD-TEST-1",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["reserved"] == 5
    assert data["warehouse"] == "us-east-1"
    assert client.get("/items/SKU-100").json()["available"] == avail_before - 3

    rel = client.post(f"/reservations/{data['reservation_id']}/release")
    assert rel.status_code == 200
    assert rel.json()["status"] == "released"
    assert client.get("/items/SKU-100").json()["available"] == avail_before


def test_payments_idempotency_gateway_routing_and_refunds() -> None:
    client = TestClient(create_payments_app())

    stats_before = client.get("/stats").json()
    assert stats_before["total_charges"] == 35
    assert stats_before["gmv_cents"] > 0

    c1 = client.post(
        "/charge",
        json={
            "sku": "SKU-100",
            "amount_cents": 15000,
            "region": "EU",
            "payment_method": "visa_4242",
            "idempotency_key": "idem-unit-001",
        },
    ).json()
    c2 = client.post(
        "/charge",
        json={
            "sku": "SKU-100",
            "amount_cents": 15000,
            "region": "EU",
            "payment_method": "visa_4242",
            "idempotency_key": "idem-unit-001",
        },
    ).json()
    assert c1["charge_id"] == c2["charge_id"]
    assert c1["gateway"] == "adyen_eu"
    assert c1["fee_cents"] > 0

    ref = client.post("/refunds", json={"charge_id": c1["charge_id"], "reason": "test"}).json()
    assert ref["status"] == "refunded"


def test_catalog_search_trending_recommendations_and_fault() -> None:
    app = create_catalog_search_app()
    client = TestClient(app)

    res = client.get("/search", params={"q": "earbuds", "limit": 10})
    assert res.status_code == 200
    body = res.json()
    assert body["total"] >= 1
    assert any("Earbuds" in item["name"] for item in body["items"])

    trending = client.get("/trending", params={"limit": 5}).json()
    assert len(trending["items"]) == 5

    recs = client.get("/recommendations/SKU-100", params={"limit": 3}).json()
    assert len(recs["recommendations"]) == 3
    assert all(r["sku"] != "SKU-100" for r in recs["recommendations"])

    stats = client.get("/stats").json()
    assert stats["indexed_products"] == 60

    app.state.fault_state.set_fault("db_down", {}, duration_seconds=30)
    assert client.get("/search", params={"q": "keyboard"}).status_code == 503


def test_cart_service_pricing_sessions_and_error_fault() -> None:
    app = create_cart_app()
    client = TestClient(app)

    priced = client.post(
        "/carts/price",
        json={
            "items": [{"sku": "SKU-100", "quantity": 1}],
            "promo_code": "SAVE10",
            "region": "US",
        },
    )
    assert priced.status_code == 200
    pdata = priced.json()
    assert pdata["applied_promo"] == "SAVE10"
    assert pdata["discount_cents"] > 0

    created = client.post(
        "/carts",
        json={"customer_id": "cust_001", "items": [{"sku": "SKU-200", "quantity": 2}]},
    ).json()
    assert created["cart_id"].startswith("cart_")
    assert client.get("/stats").json()["active_carts"] >= 1

    app.state.fault_state.set_fault("error_rate", {"rate": 1.0}, duration_seconds=30)
    assert client.get("/carts").status_code == 500


def test_shipping_service_rates_labels_and_tracking() -> None:
    app = create_shipping_app()
    client = TestClient(app)

    rates = client.post(
        "/rates",
        json={"region": "US", "weight_kg": 1.5, "subtotal_cents": 8000},
    ).json()
    assert len(rates["quotes"]) >= 3
    assert rates["quotes"][0]["free_shipping_applied"] is True

    shp = client.post(
        "/shipments",
        json={
            "order_id": "ORD-TEST-SHP",
            "customer_name": "Maya Lin",
            "destination_region": "US",
            "carrier": "FedEx",
            "service_level": "2-Day Air",
            "weight_kg": 1.5,
        },
    ).json()
    assert shp["carrier"] == "FedEx"
    assert shp["tracking_number"].startswith("FDX-")

    trk = client.get(f"/track/{shp['tracking_number']}")
    assert trk.status_code == 200
    assert len(trk.json()["checkpoints"]) >= 1
    assert client.get("/stats").json()["total_shipments"] >= 21


def test_notifications_service_send_and_stats() -> None:
    app = create_notifications_app()
    client = TestClient(app)

    sent = client.post(
        "/send",
        json={
            "channel": "sms",
            "template": "shipment_dispatched",
            "recipient": "+1-555-0199",
            "order_id": "ORD-TEST-99",
            "subject": "Package shipped",
            "preview": "Out with FedEx",
        },
    )
    assert sent.status_code == 200
    assert sent.json()["provider"] == "Twilio"
    assert client.get("/notifications").json()["total"] >= 21
    assert client.get("/stats").json()["delivery_rate_pct"] == 100.0
