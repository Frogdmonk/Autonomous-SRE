"""Pluggable infrastructure remediation backends (SimController & Kubernetes Apps/v1 API)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

import httpx

from integrations.sim_controller.client import SimControllerClient, SimControllerError


@runtime_checkable
class RemediationBackend(Protocol):
    async def get_state(self) -> dict[str, Any]: ...
    async def restart_service(self, service: str) -> dict[str, Any]: ...
    async def rollback_deployment(self, service: str, target_version: str) -> dict[str, Any]: ...
    async def scale_service(self, service: str, replicas: int) -> dict[str, Any]: ...
    async def clear_cache(self, service: str) -> dict[str, Any]: ...
    async def toggle_feature_flag(
        self, service: str, flag: str, enabled: bool
    ) -> dict[str, Any]: ...


class SimControllerBackend:
    """Default adapter delegating allowlisted actions to simulated infrastructure."""

    def __init__(self, client: SimControllerClient) -> None:
        self._client = client

    async def get_state(self) -> dict[str, Any]:
        return await self._client.get_state()

    async def restart_service(self, service: str) -> dict[str, Any]:
        res = await self._client.restart_service(service)
        return {"backend": "sim_controller", **res}

    async def rollback_deployment(self, service: str, target_version: str) -> dict[str, Any]:
        res = await self._client.rollback_deployment(service, target_version)
        return {"backend": "sim_controller", **res}

    async def scale_service(self, service: str, replicas: int) -> dict[str, Any]:
        res = await self._client.scale_service(service, replicas)
        return {"backend": "sim_controller", **res}

    async def clear_cache(self, service: str) -> dict[str, Any]:
        res = await self._client.clear_cache(service)
        return {"backend": "sim_controller", **res}

    async def toggle_feature_flag(self, service: str, flag: str, enabled: bool) -> dict[str, Any]:
        res = await self._client.toggle_feature_flag(service, flag, enabled)
        return {"backend": "sim_controller", **res}


def build_k8s_patch_spec(
    *,
    action_type: str,
    target_service: str,
    params: dict[str, Any] | None = None,
    namespace: str = "production",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Build exact Kubernetes Apps/v1 or Core/v1 API request & strategic merge patch."""
    p = dict(params or {})
    now_iso = datetime.now(UTC).isoformat()
    qs = "?dryRun=All" if dry_run else ""

    if action_type == "restart_service":
        path = f"/apis/apps/v1/namespaces/{namespace}/deployments/{target_service}{qs}"
        method = "PATCH"
        payload = {
            "spec": {
                "template": {
                    "metadata": {
                        "annotations": {"kubectl.kubernetes.io/restartedAt": now_iso}
                    }
                }
            }
        }
    elif action_type == "scale_service":
        replicas = max(1, min(5, int(p.get("replicas", 2))))
        path = f"/apis/apps/v1/namespaces/{namespace}/deployments/{target_service}/scale{qs}"
        method = "PATCH"
        payload = {"spec": {"replicas": replicas}}
    elif action_type == "rollback_deployment":
        ver = str(p.get("target_version", "v1.3.9"))
        path = f"/apis/apps/v1/namespaces/{namespace}/deployments/{target_service}{qs}"
        method = "PATCH"
        payload = {
            "metadata": {
                "annotations": {
                    "kubernetes.io/change-cause": f"Autonomous SRE rollback to {ver}"
                }
            },
            "spec": {
                "template": {
                    "spec": {
                        "containers": [
                            {
                                "name": target_service,
                                "image": f"ghcr.io/ecommerce/{target_service}:{ver}",
                            }
                        ]
                    }
                }
            },
        }
    elif action_type == "toggle_feature_flag":
        flag = str(p.get("flag", "strict_timeout_mode"))
        enabled = bool(p.get("enabled", True))
        path = f"/api/v1/namespaces/{namespace}/configmaps/{target_service}-flags{qs}"
        method = "PATCH"
        payload = {"data": {flag: "true" if enabled else "false"}}
    elif action_type == "clear_cache":
        path = f"/apis/apps/v1/namespaces/{namespace}/deployments/{target_service}{qs}"
        method = "PATCH"
        payload = {
            "spec": {
                "template": {
                    "metadata": {
                        "annotations": {"autonomous-sre.io/cache-epoch": now_iso}
                    }
                }
            }
        }
    else:
        path = f"/apis/apps/v1/namespaces/{namespace}/deployments/{target_service}"
        method = "GET"
        payload = {}

    return {
        "api_version": "apps/v1",
        "kind": "Deployment" if "/deployments/" in path else "ConfigMap",
        "namespace": namespace,
        "dry_run": dry_run,
        "method": method,
        "path": path,
        "content_type": "application/strategic-merge-patch+json",
        "payload": payload,
    }


class KubernetesBackend:
    """Real Kubernetes REST API executor with dry-run support and Strategic Merge Patches."""

    def __init__(
        self,
        *,
        api_server: str = "",
        bearer_token: str = "",
        namespace: str = "production",
        dry_run: bool = True,
        verify_ssl: bool = True,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_server = api_server.rstrip("/")
        self.bearer_token = bearer_token
        self.namespace = namespace
        self.dry_run = dry_run
        self.verify_ssl = verify_ssl
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def _headers(self, *, patch: bool = True) -> dict[str, str]:
        hdrs: dict[str, str] = {"Accept": "application/json"}
        if patch:
            hdrs["Content-Type"] = "application/strategic-merge-patch+json"
        if self.bearer_token:
            hdrs["Authorization"] = f"Bearer {self.bearer_token}"
        return hdrs

    async def _apply_spec(self, spec: dict[str, Any]) -> dict[str, Any]:
        if not self.api_server and self.transport is None:
            if not self.dry_run:
                raise SimControllerError(
                    "K8S_API_SERVER must be configured when K8S_DRY_RUN=false"
                )
            return {
                "backend": "kubernetes",
                "mode": "dry_run_preview",
                "status": "dry_run_ok",
                **spec,
            }

        base = self.api_server or "https://kubernetes.default.svc"
        url = f"{base}{spec['path']}"
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                verify=self.verify_ssl,
                transport=self.transport,
                trust_env=False,
            ) as client:
                if spec["method"] == "GET":
                    resp = await client.get(url, headers=self._headers(patch=False))
                else:
                    resp = await client.patch(
                        url, json=spec["payload"], headers=self._headers(patch=True)
                    )
            if resp.status_code >= 400:
                raise SimControllerError(
                    f"Kubernetes API returned HTTP {resp.status_code}: {resp.text[:250]}",
                    status_code=resp.status_code,
                )
            k8s_obj = resp.json() if resp.content else {}
            return {
                "backend": "kubernetes",
                "mode": "dry_run_server" if self.dry_run else "live_apply",
                "status": "applied",
                "path": spec["path"],
                "namespace": self.namespace,
                "k8s_response": k8s_obj,
            }
        except SimControllerError:
            raise
        except httpx.HTTPError as exc:
            raise SimControllerError(f"Kubernetes API request failed: {exc}") from exc

    async def get_state(self) -> dict[str, Any]:
        if not self.api_server and self.transport is None:
            return {"backend": "kubernetes", "namespace": self.namespace, "services": {}}
        base = self.api_server or "https://kubernetes.default.svc"
        url = f"{base}/apis/apps/v1/namespaces/{self.namespace}/deployments"
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                verify=self.verify_ssl,
                transport=self.transport,
                trust_env=False,
            ) as client:
                resp = await client.get(url, headers=self._headers(patch=False))
            resp.raise_for_status()
            data = resp.json()
            services: dict[str, Any] = {}
            for item in data.get("items", []):
                name = item.get("metadata", {}).get("name")
                if name:
                    spec = item.get("spec", {})
                    status = item.get("status", {})
                    services[name] = {
                        "replicas": spec.get("replicas", 1),
                        "ready_replicas": status.get("readyReplicas", 0),
                    }
            return {"backend": "kubernetes", "namespace": self.namespace, "services": services}
        except httpx.HTTPError as exc:
            raise SimControllerError(f"Kubernetes get_state failed: {exc}") from exc

    async def restart_service(self, service: str) -> dict[str, Any]:
        return await self._apply_spec(
            build_k8s_patch_spec(
                action_type="restart_service",
                target_service=service,
                namespace=self.namespace,
                dry_run=self.dry_run,
            )
        )

    async def rollback_deployment(self, service: str, target_version: str) -> dict[str, Any]:
        return await self._apply_spec(
            build_k8s_patch_spec(
                action_type="rollback_deployment",
                target_service=service,
                params={"target_version": target_version},
                namespace=self.namespace,
                dry_run=self.dry_run,
            )
        )

    async def scale_service(self, service: str, replicas: int) -> dict[str, Any]:
        return await self._apply_spec(
            build_k8s_patch_spec(
                action_type="scale_service",
                target_service=service,
                params={"replicas": replicas},
                namespace=self.namespace,
                dry_run=self.dry_run,
            )
        )

    async def clear_cache(self, service: str) -> dict[str, Any]:
        return await self._apply_spec(
            build_k8s_patch_spec(
                action_type="clear_cache",
                target_service=service,
                namespace=self.namespace,
                dry_run=self.dry_run,
            )
        )

    async def toggle_feature_flag(self, service: str, flag: str, enabled: bool) -> dict[str, Any]:
        return await self._apply_spec(
            build_k8s_patch_spec(
                action_type="toggle_feature_flag",
                target_service=service,
                params={"flag": flag, "enabled": enabled},
                namespace=self.namespace,
                dry_run=self.dry_run,
            )
        )
