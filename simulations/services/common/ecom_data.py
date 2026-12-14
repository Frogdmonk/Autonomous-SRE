"""Production-grade synthetic e-commerce catalog, customers, promos, and seed orders."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

WAREHOUSE_REGIONS = ("us-east-1", "us-west-2", "eu-central-1", "ap-south-1")

_CATEGORY_SEEDS: list[tuple[str, list[tuple[str, str, int, list[str]]]]] = [
    (
        "Electronics",
        [
            ("AeroBuds Pro ANC Earbuds", "SoundPulse", 14999, ["audio", "wireless", "anc"]),
            ("KeyChrono 75% Mechanical Keyboard", "KeyCraft", 12900, ["keyboard", "mechanical"]),
            ("Nova 4K USB-C Hub (9-in-1)", "PortFlow", 5999, ["usb-c", "dock"]),
            ("HyperCharge GaN 140W Adapter", "VoltCore", 7900, ["charger", "gan"]),
            ("LumenBar Monitor Light", "DeskGlow", 4999, ["lighting", "monitor"]),
            ("Precision Wireless Vertical Mouse", "ErgoPoint", 6499, ["mouse", "ergonomic"]),
            ("StreamCam 1080p60 HDR", "OptiLens", 9900, ["webcam", "streaming"]),
            ("PocketSSD NVMe 2TB", "FlashVault", 18900, ["storage", "ssd"]),
            ("SmartPlug Energy Monitor (4-Pack)", "GridWise", 3999, ["smart-home", "wifi"]),
            ("Portable E-Ink Reader 7\"", "LeafRead", 16900, ["ereader", "display"]),
        ],
    ),
    (
        "Apparel",
        [
            ("Merino Wool Crewneck Sweater", "NordThread", 8900, ["merino", "knitwear"]),
            ("All-Weather Commuter Parka", "StormLine", 19500, ["outerwear", "waterproof"]),
            ("Stretch Ripstop Chino Pant", "UrbanWeave", 7400, ["chinos", "everyday"]),
            ("Heavyweight Organic Cotton Tee", "PureLoom", 3200, ["cotton", "basics"]),
            ("TrailGrip Merino Hiking Socks (3-Pack)", "PeakStep", 2800, ["socks", "merino"]),
            ("Packable Down Vest", "AlpineForm", 11800, ["down", "layering"]),
            ("Breathable Performance Polo", "CivicFit", 5400, ["polo", "workwear"]),
            ("Selvedge Denim Overshirt", "IndigoMill", 10800, ["denim", "overshirt"]),
            ("Cashmere Ribbed Beanie", "NordThread", 4500, ["winter", "cashmere"]),
            ("UV-Shield Running Cap", "PaceWear", 2600, ["cap", "running"]),
        ],
    ),
    (
        "Home & Kitchen",
        [
            ("Precision Pour-Over Kettle", "BaristaLab", 11900, ["coffee", "kettle"]),
            ("Cast Iron Dutch Oven 5.5Qt", "HearthCraft", 13900, ["cookware", "cast-iron"]),
            ("Burr Coffee Grinder (40 Settings)", "BaristaLab", 15900, ["coffee", "grinder"]),
            ("HEPA H13 Air Purifier Mini", "PureBreeze", 12900, ["air", "hepa"]),
            ("Japanese High-Carbon Chef Knife 8\"", "KuroEdge", 14500, ["knife", "kitchen"]),
            ("Linen Duvet Cover Set (Queen)", "CalmHaven", 16500, ["bedding", "linen"]),
            ("Modular Bamboo Pantry Bins (6pc)", "TidyForm", 4800, ["organization", "bamboo"]),
            ("Double-Wall Espresso Glasses (4pk)", "VeroGlass", 3400, ["glassware", "espresso"]),
            ("Digital Instant-Read Meat Thermometer", "ThermoChef", 2999, ["thermometer", "grill"]),
            ("Stoneware Dinnerware Set (12pc)", "ClayStudio", 11200, ["ceramic", "dining"]),
        ],
    ),
    (
        "Fitness & Outdoor",
        [
            ("Insulated Titanium Flask 32oz", "SummitGear", 4400, ["hydration", "camping"]),
            ("Natural Cork Alignment Yoga Mat", "ZenGrip", 7800, ["yoga", "cork"]),
            ("Adjustable Cast Kettlebell (10-40lb)", "IronForm", 16900, ["strength", "weights"]),
            ("Ultralight Carbon Trekking Poles", "TrailPeak", 8900, ["hiking", "poles"]),
            ("Fabric Resistance Bands Set (5 Levels)", "KineticFit", 2900, ["mobility", "bands"]),
            ("Deep-Tissue Percussion Massager", "RecoverPro", 13900, ["recovery", "massage"]),
            ("Waterproof 28L Daypack", "RidgeLine", 11500, ["backpack", "travel"]),
            ("Rechargeable 1200lm Headlamp", "NightTrail", 4900, ["lighting", "trail"]),
            ("Speed Jump Rope (Aluminum Bearings)", "PaceLab", 2400, ["cardio", "boxing"]),
            ("Polarized Running Sunglasses", "AeroOptics", 5800, ["eyewear", "running"]),
        ],
    ),
    (
        "Beauty & Care",
        [
            ("Vitamin C 15% + Ferulic Serum", "DermaPure", 4600, ["skincare", "serum"]),
            ("Mineral SPF 50 Daily Fluid", "SunVeil", 3200, ["spf", "daily"]),
            ("Ionic Brushless Hair Dryer", "SilkAir", 15900, ["haircare", "ionic"]),
            ("Ceramide Barrier Night Cream", "DermaPure", 3800, ["moisturizer", "ceramide"]),
            ("Cedar & Vetiver EDP 50ml", "AtelierBotanica", 9400, ["fragrance", "botanical"]),
            ("Sonic Facial Cleansing Brush", "GlowTech", 6800, ["cleanser", "device"]),
            ("Magnesium Bath Flakes 2kg", "SoakHaus", 2400, ["bath", "relax"]),
            ("Rosehip Overnight Lip Mask", "VelvetBalm", 1900, ["lip", "overnight"]),
            ("Bamboo Charcoal Clarifying Bar", "EarthLather", 1600, ["soap", "charcoal"]),
            ("Silk Mulberry Pillowcase (Standard)", "CalmHaven", 4900, ["silk", "sleep"]),
        ],
    ),
    (
        "Books & Desk",
        [
            ("Designing Data-Intensive Guide", "TechPress", 4800, ["engineering", "systems"]),
            ("Aluminum Laptop Riser Stand", "DeskCraft", 4200, ["stand", "ergonomic"]),
            ("Wool Felt Desk Mat (Large)", "NordDesk", 3600, ["mat", "wool"]),
            ("Lay-Flat Dotted Grid Notebook (A5)", "PaperWorks", 2200, ["notebook", "stationery"]),
            ("Machined Brass Rollerball Pen", "FoundryPen", 5400, ["pen", "brass"]),
            ("Site Reliability Field Manual", "TechPress", 4400, ["sre", "operations"]),
            ("Magnetic Cable Organizer Bar", "TidyDesk", 1900, ["cables", "desk"]),
            ("Dual-Timer Pomodoro Desk Clock", "FocusTime", 3900, ["productivity", "timer"]),
            ("Leather Valet Catchall Tray", "HeritageCraft", 4600, ["leather", "tray"]),
            ("Noise-Dampening Acoustic Panels (6pk)", "StudioQuiet", 6900, ["acoustic", "office"]),
        ],
    ),
]


def _build_catalog() -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
    # Preserve legacy SKUs SKU-100, SKU-200, SKU-300 as top catalog items
    legacy_map = {0: "SKU-100", 1: "SKU-200", 2: "SKU-300"}
    extra_idx = 101
    flat_idx = 0
    for cat_name, items in _CATEGORY_SEEDS:
        for item_idx, (name, brand, price_cents, tags) in enumerate(items):
            if flat_idx in legacy_map:
                sku = legacy_map[flat_idx]
            else:
                sku = f"SKU-{extra_idx}"
                extra_idx += 1

            base_qty = 80 + ((flat_idx * 37 + item_idx * 13) % 240)
            warehouses = {
                "us-east-1": base_qty + 40,
                "us-west-2": base_qty + 15,
                "eu-central-1": max(18, base_qty - 20),
                "ap-south-1": max(12, base_qty - 35),
            }
            # Make 4 items intentionally close to reorder threshold for realistic ops visibility
            if flat_idx in (7, 19, 32, 47):
                warehouses = {
                    "us-east-1": 6,
                    "us-west-2": 4,
                    "eu-central-1": 3,
                    "ap-south-1": 2,
                }

            rating = round(4.1 + ((flat_idx * 7) % 9) * 0.1, 1)
            reviews = 24 + ((flat_idx * 53) % 480)
            products.append(
                {
                    "sku": sku,
                    "name": name,
                    "brand": brand,
                    "category": cat_name,
                    "price_cents": price_cents,
                    "compare_at_cents": int(price_cents * 1.2) if flat_idx % 3 == 0 else None,
                    "rating": rating,
                    "review_count": reviews,
                    "weight_grams": 180 + ((flat_idx * 95) % 2400),
                    "tags": tags,
                    "warehouses": warehouses,
                    "reorder_point": 25,
                }
            )
            flat_idx += 1
    return products


CATALOG_PRODUCTS: list[dict[str, Any]] = _build_catalog()
CATALOG_BY_SKU: dict[str, dict[str, Any]] = {p["sku"]: p for p in CATALOG_PRODUCTS}

_FIRST_NAMES = [
    "Aarav",
    "Maya",
    "Liam",
    "Sofia",
    "Noah",
    "Priya",
    "Lucas",
    "Elena",
    "Mateo",
    "Zara",
    "Ethan",
    "Ananya",
    "Oliver",
    "Chloe",
    "Kabir",
    "Hannah",
    "Julian",
    "Nora",
    "Rohan",
    "Clara",
    "Marcus",
    "Sana",
    "Daniel",
    "Eva",
    "Vikram",
]
_LAST_NAMES = [
    "Sharma",
    "Lin",
    "O'Connor",
    "Martinez",
    "Keller",
    "Nair",
    "Dubois",
    "Rossi",
    "Silva",
    "Patel",
    "Brooks",
    "Iyer",
    "Wright",
    "Kim",
    "Verma",
    "Mueller",
    "Hayes",
    "Tanaka",
    "Kapoor",
    "Lindqvist",
    "Reed",
    "Alvarez",
    "Bhatt",
    "Fischer",
    "Menon",
]
_REGIONS = ["US", "US", "EU", "IN", "UK"]
_METHODS = ["visa_4242", "mc_5555", "amex_3782", "upi_icici", "apple_pay"]
_TIERS = ["standard", "plus", "vip"]

SEED_CUSTOMERS: list[dict[str, Any]] = [
    {
        "id": f"cust_{i + 1:03d}",
        "name": f"{_FIRST_NAMES[i]} {_LAST_NAMES[i]}",
        "email": (
            f"{_FIRST_NAMES[i].lower()}."
            f"{_LAST_NAMES[i].lower().replace(chr(39), '')}@example.com"
        ),
        "tier": _TIERS[i % 3],
        "region": _REGIONS[i % len(_REGIONS)],
        "default_payment_method": _METHODS[i % len(_METHODS)],
        "lifetime_orders": 2 + ((i * 3) % 19),
        "lifetime_spend_cents": (2 + ((i * 3) % 19)) * 7400,
    }
    for i in range(25)
]
CUSTOMER_BY_ID: dict[str, dict[str, Any]] = {c["id"]: c for c in SEED_CUSTOMERS}

PROMO_CODES: dict[str, dict[str, Any]] = {
    "SAVE10": {"code": "SAVE10", "type": "percent", "value": 10, "min_cents": 0, "active": True},
    "WELCOME15": {
        "code": "WELCOME15",
        "type": "percent",
        "value": 15,
        "min_cents": 2500,
        "active": True,
    },
    "VIP20": {"code": "VIP20", "type": "percent", "value": 20, "min_cents": 10000, "active": True},
    "FREESHIP": {
        "code": "FREESHIP",
        "type": "free_shipping",
        "value": 0,
        "min_cents": 0,
        "active": True,
    },
    "FLASH25": {
        "code": "FLASH25",
        "type": "percent",
        "value": 25,
        "min_cents": 5000,
        "active": True,
    },
    "HOLIDAY30": {
        "code": "HOLIDAY30",
        "type": "percent",
        "value": 30,
        "min_cents": 15000,
        "active": True,
    },
    "BUNDLE12": {
        "code": "BUNDLE12",
        "type": "percent",
        "value": 12,
        "min_cents": 4000,
        "active": True,
    },
    "EXPIRED50": {
        "code": "EXPIRED50",
        "type": "percent",
        "value": 50,
        "min_cents": 0,
        "active": False,
    },
}


def region_to_warehouse(region: str) -> str:
    reg = region.upper()
    if reg == "EU" or reg == "UK":
        return "eu-central-1"
    if reg == "IN" or reg == "AP":
        return "ap-south-1"
    if reg == "US-WEST":
        return "us-west-2"
    return "us-east-1"


def region_to_gateway(region: str, payment_method: str = "") -> str:
    if payment_method.startswith("upi"):
        return "razorpay_in"
    reg = region.upper()
    if reg in ("EU", "UK"):
        return "adyen_eu"
    if reg in ("IN", "AP"):
        return "razorpay_in"
    return "stripe_us"


def calculate_order_totals(
    *,
    subtotal_cents: int,
    region: str,
    promo_code: str | None = None,
    free_shipping_threshold_cents: int = 7500,
) -> dict[str, Any]:
    discount_cents = 0
    free_shipping = subtotal_cents >= free_shipping_threshold_cents
    applied_promo: str | None = None

    if promo_code:
        promo = PROMO_CODES.get(promo_code.strip().upper())
        if promo and promo["active"] and subtotal_cents >= promo["min_cents"]:
            applied_promo = promo["code"]
            if promo["type"] == "percent":
                discount_cents = int(round(subtotal_cents * promo["value"] / 100.0))
            elif promo["type"] == "free_shipping":
                free_shipping = True

    discounted = max(0, subtotal_cents - discount_cents)
    tax_rate = {"US": 0.0825, "EU": 0.19, "UK": 0.20, "IN": 0.18}.get(region.upper(), 0.08)
    tax_cents = int(round(discounted * tax_rate))
    shipping_cents = 0 if free_shipping else (799 if region.upper() == "US" else 1299)
    total_cents = discounted + tax_cents + shipping_cents
    return {
        "subtotal_cents": subtotal_cents,
        "discount_cents": discount_cents,
        "tax_cents": tax_cents,
        "shipping_cents": shipping_cents,
        "total_cents": total_cents,
        "applied_promo": applied_promo,
    }


def compute_fraud_score(*, amount_cents: int, payment_method: str, region: str) -> int:
    score = 4
    if amount_cents > 25000:
        score += 18
    elif amount_cents > 12000:
        score += 8
    if payment_method == "amex_3782":
        score += 5
    if region.upper() not in ("US", "EU", "UK", "IN"):
        score += 15
    return min(95, score)


def generate_seed_orders(count: int = 35) -> list[dict[str, Any]]:
    """Generate deterministic baseline e-commerce orders & matching charges."""
    now = datetime.now(UTC)
    orders: list[dict[str, Any]] = []
    promos = [None, None, "SAVE10", None, "WELCOME15", "FREESHIP"]
    for i in range(count):
        cust = SEED_CUSTOMERS[i % len(SEED_CUSTOMERS)]
        p1 = CATALOG_PRODUCTS[(i * 3) % len(CATALOG_PRODUCTS)]
        items = [
            {
                "sku": p1["sku"],
                "name": p1["name"],
                "quantity": 1 + (i % 2),
                "unit_price_cents": p1["price_cents"],
            }
        ]
        if i % 3 == 0:
            p2 = CATALOG_PRODUCTS[(i * 5 + 7) % len(CATALOG_PRODUCTS)]
            items.append(
                {
                    "sku": p2["sku"],
                    "name": p2["name"],
                    "quantity": 1,
                    "unit_price_cents": p2["price_cents"],
                }
            )
        subtotal = sum(it["unit_price_cents"] * it["quantity"] for it in items)
        promo = promos[i % len(promos)]
        totals = calculate_order_totals(
            subtotal_cents=subtotal, region=cust["region"], promo_code=promo
        )
        created = (now - timedelta(minutes=(count - i) * 3 + 2)).isoformat()
        order_id = f"ORD-{90001 + i}"
        charge_id = f"chg_seed_{i + 1:04d}"
        gateway = region_to_gateway(cust["region"], cust["default_payment_method"])
        fraud = compute_fraud_score(
            amount_cents=totals["total_cents"],
            payment_method=cust["default_payment_method"],
            region=cust["region"],
        )
        status = "refunded" if i == 9 else "confirmed"
        orders.append(
            {
                "order_id": order_id,
                "customer_id": cust["id"],
                "customer_name": cust["name"],
                "customer_tier": cust["tier"],
                "region": cust["region"],
                "warehouse": region_to_warehouse(cust["region"]),
                "payment_method": cust["default_payment_method"],
                "gateway": gateway,
                "fraud_score": fraud,
                "items": items,
                **totals,
                "status": status,
                "tracking_number": f"TRK-{840100 + i}",
                "reservation_id": f"res_seed_{i + 1:04d}",
                "charge_id": charge_id,
                "created_at": created,
            }
        )
    return orders
