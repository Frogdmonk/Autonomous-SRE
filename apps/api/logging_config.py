"""Structured JSON logging with per-request correlation ID."""

from __future__ import annotations

import contextvars
import json
import logging
import sys
import threading
import traceback
from datetime import UTC, datetime
from typing import Any

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_REDACTED_KEYS = frozenset(
    {
        "groq_api_key",
        "gemini_api_key",
        "google_api_key",
        "langfuse_secret_key",
        "sim_controller_token",
        "api_dev_token",
        "vobiz_auth_id",
        "vobiz_auth_token",
        "authorization",
        "password",
    }
)


def _redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: "[REDACTED]" if k.lower() in _REDACTED_KEYS else _redact(v) for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact(item) for item in obj]
    return obj


class JsonFormatter(logging.Formatter):
    def __init__(self, service_name: str = "api") -> None:
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "request_id": request_id_ctx.get(),
            "msg": record.getMessage(),
        }
        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, dict):
            payload.update(_redact(extra_fields))
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class VobizCriticalLogHandler(logging.Handler):
    """Non-blocking, recursion-safe handler triggering Vobiz calls on CRITICAL/FATAL logs."""

    def __init__(self, service_name: str = "api") -> None:
        super().__init__(level=logging.CRITICAL)
        self.service_name = service_name

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.levelno < logging.CRITICAL:
                return
            if record.name.startswith("alerting"):
                return
            extra_fields = getattr(record, "extra_fields", None)
            if isinstance(extra_fields, dict) and extra_fields.get("skip_vobiz"):
                return

            from alerting.vobizCaller import _in_vobiz_call, triggerCriticalCall

            if _in_vobiz_call.get():
                return

            msg = record.getMessage()
            stack_top = ""
            if record.exc_info and record.exc_info[2] is not None:
                frames = traceback.extract_tb(record.exc_info[2])
                if frames:
                    last = frames[-1]
                    stack_top = f"{last.filename}:{last.lineno}:{last.name}"
            elif record.pathname:
                stack_top = f"{record.pathname}:{record.lineno}:{record.funcName}"

            t = threading.Thread(
                target=triggerCriticalCall,
                args=(msg,),
                kwargs={"service": self.service_name, "stackTopFrame": stack_top},
                daemon=True,
                name="vobiz-critical-alert",
            )
            t.start()
        except Exception:
            # Never throw back into the application logger path
            pass


def configure_logging(level: str = "INFO", service_name: str = "api") -> None:
    root = logging.getLogger()
    root.setLevel(level.upper())
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service_name=service_name))
    vobiz_handler = VobizCriticalLogHandler(service_name=service_name)
    root.handlers = [handler, vobiz_handler]
