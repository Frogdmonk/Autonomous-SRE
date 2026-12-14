"""Shared types, validation enums, and structured errors for telemetry adapters."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class KnownService(StrEnum):
    CHECKOUT_API = "checkout-api"
    PAYMENTS_SERVICE = "payments-service"
    INVENTORY_SERVICE = "inventory-service"
    CATALOG_SEARCH_SERVICE = "catalog-search-service"
    CART_SERVICE = "cart-service"
    SHIPPING_SERVICE = "shipping-service"
    NOTIFICATIONS_SERVICE = "notifications-service"
    SIM_DB = "sim-db"


TimeWindow = Literal["5m", "15m", "30m"]

WINDOW_SECONDS: dict[TimeWindow, int] = {
    "5m": 300,
    "15m": 900,
    "30m": 1800,
}

MAX_RESULTS_LIMIT = 20


class TelemetryError(Exception):
    """Base structured telemetry adapter error."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class TelemetryUnavailable(TelemetryError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("TELEMETRY_UNAVAILABLE", message, details)


class TelemetryQueryRejected(TelemetryError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("TELEMETRY_QUERY_REJECTED", message, details)


class TelemetryTimeout(TelemetryError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("TELEMETRY_TIMEOUT", message, details)


class TimeRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: datetime
    end: datetime
    window: TimeWindow


class TelemetryResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["metrics", "logs", "traces", "status"]
    template_id: str
    service: KnownService
    query: str
    time_range: TimeRange
    numeric_summary: dict[str, float | int | str | None] = Field(default_factory=dict)
    summary: str
    sample: list[dict[str, Any]] = Field(default_factory=list)
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def validate_service(service: str | KnownService) -> KnownService:
    try:
        return KnownService(service)
    except ValueError as exc:
        raise TelemetryQueryRejected(
            f"Unknown service: {service!r}",
            {"allowed_services": [s.value for s in KnownService]},
        ) from exc


def validate_window(window: str) -> TimeWindow:
    if window not in WINDOW_SECONDS:
        raise TelemetryQueryRejected(
            f"Invalid window: {window!r}",
            {"allowed_windows": list(WINDOW_SECONDS.keys())},
        )
    return window  # type: ignore[return-value]


def validate_limit(limit: int) -> int:
    if limit < 1 or limit > MAX_RESULTS_LIMIT:
        raise TelemetryQueryRejected(
            f"Limit {limit} outside allowed range 1..{MAX_RESULTS_LIMIT}",
            {"max_limit": MAX_RESULTS_LIMIT},
        )
    return limit
