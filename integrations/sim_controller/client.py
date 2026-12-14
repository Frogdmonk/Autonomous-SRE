"""Typed async HTTP client for sim-controller (allowlisted endpoints ONLY).

Exposes strictly named methods for registry actions. No generic request helper,
no caller-supplied URLs, bearer token authentication required.
"""

from __future__ import annotations

from typing import Any

import httpx


class SimControllerError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class SimControllerClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    async def _post(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, transport=self._transport, trust_env=False
            ) as client:
                resp = await client.post(
                    f"{self.base_url}{path}",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return dict(resp.json())
        except httpx.HTTPStatusError as exc:
            raise SimControllerError(
                f"sim-controller returned HTTP {exc.response.status_code}: {exc.response.text}",
                status_code=exc.response.status_code,
            ) from exc
        except Exception as exc:
            raise SimControllerError(f"sim-controller request failed: {exc}") from exc

    async def get_state(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, transport=self._transport, trust_env=False
            ) as client:
                resp = await client.get(f"{self.base_url}/state", headers=self._headers())
                resp.raise_for_status()
                return dict(resp.json())
        except httpx.HTTPStatusError as exc:
            raise SimControllerError(
                f"sim-controller state failed HTTP {exc.response.status_code}",
                status_code=exc.response.status_code,
            ) from exc
        except Exception as exc:
            raise SimControllerError(f"sim-controller unreachable: {exc}") from exc

    async def restart_service(self, service: str) -> dict[str, Any]:
        return await self._post(f"/services/{service}/restart")

    async def rollback_deployment(self, service: str, target_version: str) -> dict[str, Any]:
        return await self._post(
            f"/services/{service}/rollback",
            {"target_version": target_version},
        )

    async def scale_service(self, service: str, replicas: int) -> dict[str, Any]:
        return await self._post(
            f"/services/{service}/scale",
            {"replicas": replicas},
        )

    async def clear_cache(self, service: str) -> dict[str, Any]:
        return await self._post(f"/services/{service}/cache/clear")

    async def toggle_feature_flag(self, service: str, flag: str, enabled: bool) -> dict[str, Any]:
        return await self._post(
            f"/services/{service}/flags",
            {"flag": flag, "enabled": enabled},
        )

    async def trigger_scenario(self, name: str, variant: str | None = None) -> dict[str, Any]:
        payload = {"variant": variant} if variant else None
        return await self._post(f"/scenarios/{name}/trigger", payload)

    async def inject_fault(
        self,
        service: str,
        kind: str,
        params: dict[str, Any] | None = None,
        duration_seconds: int = 240,
    ) -> dict[str, Any]:
        return await self._post(
            "/faults/inject",
            {
                "service": service,
                "kind": kind,
                "params": params or {},
                "duration_seconds": duration_seconds,
            },
        )

    async def reset(self) -> dict[str, Any]:
        return await self._post("/reset")
