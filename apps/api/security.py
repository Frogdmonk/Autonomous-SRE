"""Cryptographic HS256 JWT operator identity & RBAC enforcement."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.config import Settings
from apps.api.errors import ApiError
from apps.api.models import OperatorUserRow

VALID_ROLES = ("viewer", "approver", "admin")


@dataclass(frozen=True)
class OperatorContext:
    username: str
    role: str
    tenant_id: str
    auth_method: str  # "jwt" | "header"


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode(data + pad)


def create_operator_jwt(
    *,
    username: str,
    role: str,
    secret: str,
    tenant_id: str = "default",
    ttl_minutes: int = 480,
) -> str:
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": username,
        "role": role,
        "tenant_id": tenant_id,
        "iat": now,
        "exp": now + max(1, ttl_minutes) * 60,
    }
    seg_hdr = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode())
    seg_pay = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    signing_input = f"{seg_hdr}.{seg_pay}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{seg_hdr}.{seg_pay}.{_b64url_encode(sig)}"


def verify_operator_jwt(token: str, *, secret: str) -> dict[str, Any]:
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise ApiError("INVALID_TOKEN", "Malformed JWT token", status_code=401)
    seg_hdr, seg_pay, seg_sig = parts
    signing_input = f"{seg_hdr}.{seg_pay}".encode("ascii")
    expected_sig = _b64url_encode(
        hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    )
    if not hmac.compare_digest(seg_sig, expected_sig):
        raise ApiError("INVALID_TOKEN", "Invalid JWT signature", status_code=401)
    try:
        payload = json.loads(_b64url_decode(seg_pay).decode("utf-8"))
    except Exception as exc:
        raise ApiError("INVALID_TOKEN", "Corrupt JWT payload", status_code=401) from exc
    exp = int(payload.get("exp") or 0)
    if exp <= int(time.time()):
        raise ApiError("TOKEN_EXPIRED", "Operator JWT has expired", status_code=401)
    return payload


def seed_default_operators(db: Session) -> int:
    existing = db.execute(select(OperatorUserRow.id).limit(1)).first()
    if existing is not None:
        return 0
    seeds = [
        OperatorUserRow(
            username="alice.sre",
            email="alice.sre@company.io",
            role="admin",
            tenant_id="platform",
            active=True,
        ),
        OperatorUserRow(
            username="bob.oncall",
            email="bob.oncall@company.io",
            role="approver",
            tenant_id="commerce",
            active=True,
        ),
        OperatorUserRow(
            username="carol.viewer",
            email="carol.viewer@company.io",
            role="viewer",
            tenant_id="commerce",
            active=True,
        ),
    ]
    db.add_all(seeds)
    db.commit()
    return len(seeds)


def resolve_operator_context(
    *,
    authorization: str | None,
    x_operator: str | None,
    db: Session,
    settings: Settings,
    required_roles: tuple[str, ...] = ("approver", "admin"),
) -> OperatorContext:
    """Resolve authenticated operator identity from Bearer JWT or X-Operator + RBAC table."""
    if authorization and authorization.strip().lower().startswith("bearer "):
        tok = authorization.strip()[7:].strip()
        if tok.count(".") == 2:
            claims = verify_operator_jwt(tok, secret=settings.auth_jwt_secret)
            role = str(claims.get("role") or "viewer")
            username = str(claims.get("sub") or "").strip()
            tenant_id = str(claims.get("tenant_id") or "default")
            if not username:
                raise ApiError("INVALID_TOKEN", "JWT missing subject claim", status_code=401)
            if role not in required_roles:
                raise ApiError(
                    "INSUFFICIENT_ROLE",
                    f"Operator role {role!r} is not permitted to perform this action "
                    f"(required: {', '.join(required_roles)})",
                    status_code=403,
                )
            return OperatorContext(
                username=username, role=role, tenant_id=tenant_id, auth_method="jwt"
            )

    if settings.rbac_strict_mode:
        raise ApiError(
            "AUTH_REQUIRED",
            "Signed Bearer JWT is required when RBAC_STRICT_MODE=true",
            status_code=401,
        )

    if not x_operator or not x_operator.strip():
        raise ApiError(
            "OPERATOR_HEADER_REQUIRED",
            "X-Operator header with non-empty operator identity is required",
            status_code=400,
        )

    username = x_operator.strip()
    user_row = db.execute(
        select(OperatorUserRow).where(OperatorUserRow.username == username)
    ).scalar_one_or_none()

    if user_row is not None:
        if not user_row.active:
            raise ApiError(
                "OPERATOR_DISABLED", f"Operator {username!r} is inactive", status_code=403
            )
        if user_row.role not in required_roles:
            raise ApiError(
                "INSUFFICIENT_ROLE",
                f"Operator {username!r} has role {user_row.role!r}, which cannot approve or "
                "execute remediations",
                status_code=403,
            )
        return OperatorContext(
            username=user_row.username,
            role=user_row.role,
            tenant_id=user_row.tenant_id,
            auth_method="header",
        )

    return OperatorContext(
        username=username, role="approver", tenant_id="default", auth_method="header"
    )
