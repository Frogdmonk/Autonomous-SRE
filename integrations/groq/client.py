"""Async multi-provider LLM client (Groq primary + automatic Gemini fallback).

Behaviour for `provider="auto"` (default):
- If both Groq (GROQ_API_KEY + GROQ_MODEL) and Gemini (GEMINI_API_KEY) are set:
  uses Groq first and automatically falls back to Gemini if Groq errors or times out.
- If only Groq is set: uses Groq.
- If Groq is not set and GEMINI_API_KEY is set: uses Gemini directly.
- If neither is set: fails fast with GroqConfigError.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypeVar

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from pydantic import BaseModel, ValidationError
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

from agents.security.pii_redactor import redact_pii
from integrations.gemini.client import DEFAULT_GEMINI_MODEL, create_gemini_chat_model

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
LLMProvider = Literal["auto", "groq", "gemini"]


class GroqClientError(Exception):
    """Base error raised by the LLM client wrapper."""


class GroqConfigError(GroqClientError):
    """Raised immediately if no valid LLM provider credentials/model are configured."""


class GroqTimeoutError(GroqClientError):
    """Raised when an LLM call exceeds the per-call timeout."""


class StructuredOutputError(GroqClientError):
    """Raised when LLM output fails Pydantic validation even after one repair retry."""


class AsyncChatModelProtocol(Protocol):
    async def ainvoke(self, messages: list[BaseMessage]) -> Any: ...


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class StructuredResult[T: BaseModel]:
    parsed: T
    raw_text: str
    repaired: bool = False
    usage: TokenUsage = field(default_factory=TokenUsage)
    provider: str = ""
    model_name: str = ""
    pii_redacted_count: int = 0


def _is_transient_error(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return (
        "ratelimit" in name
        or "resourceexhausted" in name
        or "429" in msg
        or "500" in msg
        or "502" in msg
        or "503" in msg
        or "504" in msg
        or "temporarily unavailable" in msg
    )


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
            else:
                parts.append(json.dumps(item))
        return "".join(parts)
    return json.dumps(content)


def _extract_json_block(text: str) -> str:
    stripped = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", stripped, flags=re.DOTALL)
    if fence:
        return fence.group(1)
    first_brace = stripped.find("{")
    last_brace = stripped.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        return stripped[first_brace : last_brace + 1]
    return stripped


def _extract_usage(response: Any) -> TokenUsage:
    meta = getattr(response, "usage_metadata", None) or {}
    if isinstance(meta, dict) and meta:
        return TokenUsage(
            prompt_tokens=int(meta.get("input_tokens", meta.get("prompt_tokens", 0)) or 0),
            completion_tokens=int(meta.get("output_tokens", meta.get("completion_tokens", 0)) or 0),
            total_tokens=int(meta.get("total_tokens", 0) or 0),
        )
    resp_meta = getattr(response, "response_metadata", None) or {}
    token_usage = resp_meta.get("token_usage", {}) if isinstance(resp_meta, dict) else {}
    return TokenUsage(
        prompt_tokens=int(token_usage.get("prompt_tokens", 0) or 0),
        completion_tokens=int(token_usage.get("completion_tokens", 0) or 0),
        total_tokens=int(token_usage.get("total_tokens", 0) or 0),
    )


class GroqClient:
    """Async LLM wrapper supporting Groq primary with automatic Gemini API fallback."""

    def __init__(
        self,
        *,
        api_key: str = "",
        model: str = "",
        gemini_api_key: str = "",
        gemini_model: str = DEFAULT_GEMINI_MODEL,
        provider: str = "auto",
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
        temperature: float = 0.1,
        min_interval_seconds: float = 0.0,
        redact_pii_enabled: bool = True,
        chat_model: AsyncChatModelProtocol | None = None,
        fallback_chat_model: AsyncChatModelProtocol | None = None,
        fallback_model_name: str = "",
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.min_interval_seconds = min_interval_seconds
        self.redact_pii_enabled = redact_pii_enabled
        self._lock = asyncio.Lock()
        self._last_call_ts = 0.0
        self.active_provider: str = "fake"

        # Test injection path (zero network)
        if chat_model is not None:
            self._primary_model: AsyncChatModelProtocol = chat_model
            self._primary_provider = "groq" if provider != "gemini" else "gemini"
            self._primary_model_name = model or "fake-chat-model"
            self._fallback_model: AsyncChatModelProtocol | None = fallback_chat_model
            self._fallback_provider: str | None = (
                "gemini" if fallback_chat_model is not None else None
            )
            self._fallback_model_name: str = (
                fallback_model_name or gemini_model or DEFAULT_GEMINI_MODEL
            )
            self.model_name = self._primary_model_name
            self.active_provider = self._primary_provider
            return

        mode = (provider or "auto").strip().lower()
        if mode not in ("auto", "groq", "gemini"):
            raise GroqConfigError(
                f"Invalid LLM_PROVIDER {provider!r}; expected one of: auto, groq, gemini"
            )

        has_groq_key = bool(api_key and api_key.strip())
        has_groq_model = bool(model and model.strip())
        has_groq = has_groq_key and has_groq_model
        has_gemini = bool(gemini_api_key and gemini_api_key.strip())
        resolved_gemini_model = (gemini_model or DEFAULT_GEMINI_MODEL).strip()

        if mode == "groq":
            if not has_groq_key:
                raise GroqConfigError("GROQ_API_KEY is required when LLM_PROVIDER=groq")
            if not has_groq_model:
                raise GroqConfigError("GROQ_MODEL is required when LLM_PROVIDER=groq")
            self._primary_model = ChatGroq(
                api_key=api_key.strip(),
                model=model.strip(),
                temperature=temperature,
                timeout=timeout_seconds,
                max_retries=0,
            )
            self._primary_provider = "groq"
            self._primary_model_name = model.strip()
            self._fallback_model = None
            self._fallback_provider = None
            self._fallback_model_name = ""
        elif mode == "gemini":
            if not has_gemini:
                raise GroqConfigError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini")
            self._primary_model = create_gemini_chat_model(
                api_key=gemini_api_key,
                model=resolved_gemini_model,
                temperature=temperature,
                timeout_seconds=timeout_seconds,
            )
            self._primary_provider = "gemini"
            self._primary_model_name = f"gemini:{resolved_gemini_model}"
            self._fallback_model = None
            self._fallback_provider = None
            self._fallback_model_name = ""
        else:
            # mode == "auto": Groq primary + Gemini fallback (or Gemini direct if Groq unset)
            if has_groq:
                self._primary_model = ChatGroq(
                    api_key=api_key.strip(),
                    model=model.strip(),
                    temperature=temperature,
                    timeout=timeout_seconds,
                    max_retries=0,
                )
                self._primary_provider = "groq"
                self._primary_model_name = model.strip()
                if has_gemini:
                    self._fallback_model = create_gemini_chat_model(
                        api_key=gemini_api_key,
                        model=resolved_gemini_model,
                        temperature=temperature,
                        timeout_seconds=timeout_seconds,
                    )
                    self._fallback_provider = "gemini"
                    self._fallback_model_name = f"gemini:{resolved_gemini_model}"
                else:
                    self._fallback_model = None
                    self._fallback_provider = None
                    self._fallback_model_name = ""
            elif has_gemini:
                self._primary_model = create_gemini_chat_model(
                    api_key=gemini_api_key,
                    model=resolved_gemini_model,
                    temperature=temperature,
                    timeout_seconds=timeout_seconds,
                )
                self._primary_provider = "gemini"
                self._primary_model_name = f"gemini:{resolved_gemini_model}"
                self._fallback_model = None
                self._fallback_provider = None
                self._fallback_model_name = ""
            else:
                if has_groq_key and not has_groq_model:
                    raise GroqConfigError(
                        "GROQ_MODEL is required when GROQ_API_KEY is set (or set GEMINI_API_KEY)"
                    )
                raise GroqConfigError(
                    "No LLM configured: set GROQ_API_KEY + GROQ_MODEL, or GEMINI_API_KEY"
                )

        self.model_name = self._primary_model_name
        self.active_provider = self._primary_provider

    async def _invoke_model(
        self,
        model: AsyncChatModelProtocol,
        provider_label: str,
        model_label: str,
        messages: list[BaseMessage],
    ) -> tuple[str, TokenUsage]:
        async with self._lock:
            if self.min_interval_seconds > 0:
                now = asyncio.get_running_loop().time()
                wait_for = self.min_interval_seconds - (now - self._last_call_ts)
                if wait_for > 0:
                    await asyncio.sleep(wait_for)
                self._last_call_ts = asyncio.get_running_loop().time()

        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(max(1, self.max_retries)),
                wait=wait_exponential_jitter(multiplier=0.5, max=8.0),
                retry=retry_if_exception(_is_transient_error),
                reraise=True,
            ):
                with attempt:
                    resp = await asyncio.wait_for(
                        model.ainvoke(messages),
                        timeout=self.timeout_seconds,
                    )
                    content = _content_to_text(getattr(resp, "content", str(resp)))
                    self.active_provider = provider_label
                    self.model_name = model_label
                    return content, _extract_usage(resp)
        except TimeoutError as exc:
            raise GroqTimeoutError(
                f"{provider_label} call timed out after {self.timeout_seconds}s"
            ) from exc
        except Exception as exc:
            raise GroqClientError(f"{provider_label} invocation failed: {exc}") from exc
        raise GroqClientError(f"{provider_label} invocation failed unexpectedly")

    async def _invoke_once(self, messages: list[BaseMessage]) -> tuple[str, TokenUsage]:
        try:
            return await self._invoke_model(
                self._primary_model,
                self._primary_provider,
                self._primary_model_name,
                messages,
            )
        except Exception as primary_exc:
            if self._fallback_model is None or self._fallback_provider is None:
                raise
            logger.warning(
                "Primary LLM provider %s (%s) failed (%s); falling back to %s (%s)",
                self._primary_provider,
                self._primary_model_name,
                type(primary_exc).__name__,
                self._fallback_provider,
                self._fallback_model_name,
            )
            return await self._invoke_model(
                self._fallback_model,
                self._fallback_provider,
                self._fallback_model_name,
                messages,
            )

    def _scrub_prompt(self, text: str) -> tuple[str, int]:
        if not self.redact_pii_enabled or not text:
            return text, 0
        report = redact_pii(text)
        if report.total_redactions > 0:
            logger.warning(
                "Pre-LLM PII scrubber redacted %d sensitive item(s): %s",
                report.total_redactions,
                report.counts_by_type,
            )
        return report.redacted_text, report.total_redactions

    async def complete_text(self, system_prompt: str, user_prompt: str) -> tuple[str, TokenUsage]:
        sys_clean, _ = self._scrub_prompt(system_prompt)
        usr_clean, _ = self._scrub_prompt(user_prompt)
        return await self._invoke_once(
            [SystemMessage(content=sys_clean), HumanMessage(content=usr_clean)]
        )

    async def _structured_for_model(
        self,
        schema: type[T],
        *,
        model: AsyncChatModelProtocol,
        provider_label: str,
        model_label: str,
        messages: list[BaseMessage],
    ) -> StructuredResult[T]:
        raw_text, usage = await self._invoke_model(model, provider_label, model_label, messages)
        try:
            parsed = schema.model_validate_json(_extract_json_block(raw_text))
            return StructuredResult(
                parsed=parsed,
                raw_text=raw_text,
                repaired=False,
                usage=usage,
                provider=provider_label,
                model_name=model_label,
            )
        except (ValidationError, ValueError) as first_err:
            repair_prompt = (
                "Your previous response did not match the required JSON schema.\n"
                f"Validation error:\n{first_err}\n\n"
                "Return ONLY corrected valid JSON conforming strictly to the schema."
            )
            repair_messages = [
                *messages,
                HumanMessage(content=f"Previous invalid output:\n{raw_text}\n\n{repair_prompt}"),
            ]
            repaired_text, repair_usage = await self._invoke_model(
                model, provider_label, model_label, repair_messages
            )
            total_usage = TokenUsage(
                prompt_tokens=usage.prompt_tokens + repair_usage.prompt_tokens,
                completion_tokens=usage.completion_tokens + repair_usage.completion_tokens,
                total_tokens=usage.total_tokens + repair_usage.total_tokens,
            )
            try:
                parsed = schema.model_validate_json(_extract_json_block(repaired_text))
                return StructuredResult(
                    parsed=parsed,
                    raw_text=repaired_text,
                    repaired=True,
                    usage=total_usage,
                    provider=provider_label,
                    model_name=model_label,
                )
            except (ValidationError, ValueError) as second_err:
                raise StructuredOutputError(
                    f"Output from {provider_label} failed validation after 1 repair retry: "
                    f"{second_err}"
                ) from second_err

    async def structured_output(
        self,
        schema: type[T],
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> StructuredResult[T]:
        sys_clean, n1 = self._scrub_prompt(system_prompt)
        usr_clean, n2 = self._scrub_prompt(user_prompt)
        total_scrubbed = n1 + n2
        schema_json = json.dumps(schema.model_json_schema(), indent=2)
        sys_msg = SystemMessage(
            content=(
                f"{sys_clean}\n\n"
                "Respond ONLY with valid JSON matching this JSON Schema (no markdown prose):\n"
                f"{schema_json}"
            )
        )
        messages: list[BaseMessage] = [sys_msg, HumanMessage(content=usr_clean)]

        try:
            res = await self._structured_for_model(
                schema,
                model=self._primary_model,
                provider_label=self._primary_provider,
                model_label=self._primary_model_name,
                messages=messages,
            )
            res.pii_redacted_count = total_scrubbed
            return res
        except Exception as primary_exc:
            if self._fallback_model is None or self._fallback_provider is None:
                raise
            logger.warning(
                "Primary LLM structured_output on %s failed (%s); falling back to %s (%s)",
                self._primary_provider,
                type(primary_exc).__name__,
                self._fallback_provider,
                self._fallback_model_name,
            )
            res = await self._structured_for_model(
                schema,
                model=self._fallback_model,
                provider_label=self._fallback_provider,
                model_label=self._fallback_model_name,
                messages=messages,
            )
            res.pii_redacted_count = total_scrubbed
            return res
