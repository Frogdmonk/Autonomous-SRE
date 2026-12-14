"""Deterministic sub-millisecond PII & secret redaction before outbound LLM API calls."""

from __future__ import annotations

import ipaddress
import re
import threading
from dataclasses import dataclass, field

_EMAIL_RE = re.compile(r"\b[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_JWT_RE = re.compile(
    r"(?:Bearer\s+)?\beyJ[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}\b"
)
_API_KEY_RE = re.compile(
    r"\b(?:gsk_[a-zA-Z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|"
    r"sk-(?:proj-)?[a-zA-Z0-9_-]{16,}|ghp_[a-zA-Z0-9]{20,}|AKIA[0-9A-Z]{16})\b"
)
_INLINE_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|secret|api_key|apikey|access_token|auth_token|private_key)"
    r"(\s*[:=]\s*)(['\"]?)([^\s'\",;]{4,})\3"
)
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\d)"
)
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

_STATS_LOCK = threading.Lock()
_CUMULATIVE_STATS: dict[str, int] = {
    "calls_scrubbed": 0,
    "total_redactions": 0,
    "emails": 0,
    "cards": 0,
    "ssns": 0,
    "jwts": 0,
    "api_keys": 0,
    "secrets": 0,
    "phones": 0,
    "public_ips": 0,
}


@dataclass(frozen=True)
class RedactionReport:
    redacted_text: str
    total_redactions: int
    counts_by_type: dict[str, int] = field(default_factory=dict)


def _passes_luhn(digits: str) -> bool:
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _is_public_ipv4(ip_str: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(ip_str)
    except ValueError:
        return False
    if addr.is_loopback or addr.is_private or addr.is_link_local or addr.is_multicast:
        return False
    if ip_str == "0.0.0.0":
        return False
    return True


def redact_pii(text: str, *, track_stats: bool = True) -> RedactionReport:
    """Scrub PII, payment cards, JWTs, API keys, secrets, and public IPs from text."""
    if not text:
        return RedactionReport(redacted_text="", total_redactions=0, counts_by_type={})

    counts: dict[str, int] = {
        "emails": 0,
        "cards": 0,
        "ssns": 0,
        "jwts": 0,
        "api_keys": 0,
        "secrets": 0,
        "phones": 0,
        "public_ips": 0,
    }

    out = text

    def _sub_jwt(_m: re.Match[str]) -> str:
        counts["jwts"] += 1
        return "[REDACTED_JWT]"

    out = _JWT_RE.sub(_sub_jwt, out)

    def _sub_api_key(_m: re.Match[str]) -> str:
        counts["api_keys"] += 1
        return "[REDACTED_API_KEY]"

    out = _API_KEY_RE.sub(_sub_api_key, out)

    def _sub_secret(m: re.Match[str]) -> str:
        counts["secrets"] += 1
        return f"{m.group(1)}{m.group(2)}[REDACTED_SECRET]"

    out = _INLINE_SECRET_RE.sub(_sub_secret, out)

    def _sub_email(_m: re.Match[str]) -> str:
        counts["emails"] += 1
        return "[REDACTED_EMAIL]"

    out = _EMAIL_RE.sub(_sub_email, out)

    def _sub_ssn(_m: re.Match[str]) -> str:
        counts["ssns"] += 1
        return "[REDACTED_SSN]"

    out = _SSN_RE.sub(_sub_ssn, out)

    def _sub_card(m: re.Match[str]) -> str:
        raw = m.group(0)
        digits = re.sub(r"[ -]", "", raw)
        if _passes_luhn(digits):
            counts["cards"] += 1
            return "[REDACTED_CARD]"
        return raw

    out = _CARD_CANDIDATE_RE.sub(_sub_card, out)

    def _sub_phone(_m: re.Match[str]) -> str:
        counts["phones"] += 1
        return "[REDACTED_PHONE]"

    out = _PHONE_RE.sub(_sub_phone, out)

    def _sub_ip(m: re.Match[str]) -> str:
        ip_s = m.group(0)
        if _is_public_ipv4(ip_s):
            counts["public_ips"] += 1
            return "[REDACTED_IP]"
        return ip_s

    out = _IPV4_RE.sub(_sub_ip, out)

    nonzero = {k: v for k, v in counts.items() if v > 0}
    total = sum(counts.values())

    if track_stats:
        with _STATS_LOCK:
            _CUMULATIVE_STATS["calls_scrubbed"] += 1
            _CUMULATIVE_STATS["total_redactions"] += total
            for k, v in counts.items():
                _CUMULATIVE_STATS[k] += v

    return RedactionReport(redacted_text=out, total_redactions=total, counts_by_type=nonzero)


def get_redaction_stats() -> dict[str, int]:
    with _STATS_LOCK:
        return dict(_CUMULATIVE_STATS)


def reset_redaction_stats() -> None:
    with _STATS_LOCK:
        for k in _CUMULATIVE_STATS:
            _CUMULATIVE_STATS[k] = 0
