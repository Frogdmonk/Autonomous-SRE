"""Unit tests for the multi-provider LLM wrapper (Groq primary + Gemini fallback)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest
from pydantic import BaseModel

from apps.api.logging_config import _redact
from integrations.groq.client import (
    GroqClient,
    GroqConfigError,
    GroqTimeoutError,
    StructuredOutputError,
)


class SampleSchema(BaseModel):
    category: str
    score: float


@dataclass
class FakeMessage:
    content: Any
    usage_metadata: dict[str, int] | None = None


class ScriptedChatModel:
    def __init__(
        self,
        responses: list[Any],
        *,
        delay_seconds: float = 0.0,
        raise_error: Exception | None = None,
    ) -> None:
        self._responses = list(responses)
        self._delay = delay_seconds
        self._raise_error = raise_error
        self.calls: list[Any] = []

    async def ainvoke(self, messages: list[Any]) -> FakeMessage:
        self.calls.append(messages)
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        if self._raise_error is not None:
            raise self._raise_error
        text = self._responses.pop(0) if self._responses else "{}"
        return FakeMessage(
            content=text,
            usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        )


def test_groq_client_fails_fast_without_key_or_model() -> None:
    with pytest.raises(GroqConfigError):
        GroqClient(api_key="", model="llama-test")
    with pytest.raises(GroqConfigError):
        GroqClient(api_key="gsk_fake", model="")
    with pytest.raises(GroqConfigError):
        GroqClient(provider="gemini", gemini_api_key="")


@pytest.mark.asyncio
async def test_groq_structured_output_valid_and_repaired() -> None:
    good = GroqClient(chat_model=ScriptedChatModel(['{"category": "slow_query", "score": 0.85}']))
    res = await good.structured_output(SampleSchema, system_prompt="sys", user_prompt="user")
    assert res.parsed.category == "slow_query"
    assert res.repaired is False
    assert res.usage.total_tokens == 15

    repaired_model = ScriptedChatModel(
        ['{"category": "slow_query"}', '{"category": "slow_query", "score": 0.7}']
    )
    repaired = GroqClient(chat_model=repaired_model)
    res2 = await repaired.structured_output(SampleSchema, system_prompt="sys", user_prompt="user")
    assert res2.parsed.score == 0.7
    assert res2.repaired is True
    assert len(repaired_model.calls) == 2


@pytest.mark.asyncio
async def test_groq_structured_output_invalid_twice_raises() -> None:
    bad = GroqClient(chat_model=ScriptedChatModel(["not json", "still not json"]))
    with pytest.raises(StructuredOutputError):
        await bad.structured_output(SampleSchema, system_prompt="sys", user_prompt="user")


@pytest.mark.asyncio
async def test_groq_timeout_raises_structured_error() -> None:
    slow = GroqClient(
        chat_model=ScriptedChatModel(['{"category":"a","score":1.0}'], delay_seconds=0.5),
        timeout_seconds=0.05,
        max_retries=1,
    )
    with pytest.raises(GroqTimeoutError):
        await slow.structured_output(SampleSchema, system_prompt="sys", user_prompt="user")


@pytest.mark.asyncio
async def test_automatic_fallback_from_groq_to_gemini_on_failure() -> None:
    failing_groq = ScriptedChatModel([], raise_error=RuntimeError("429 rate limit exceeded"))
    working_gemini = ScriptedChatModel(
        [[{"type": "text", "text": '{"category": "bad_deployment", "score": 0.91}'}]]
    )
    client = GroqClient(
        chat_model=failing_groq,
        fallback_chat_model=working_gemini,
        model="llama-3.3-70b-versatile",
        fallback_model_name="gemini:gemini-2.5-flash",
        max_retries=1,
    )
    res = await client.structured_output(SampleSchema, system_prompt="sys", user_prompt="user")
    assert res.parsed.category == "bad_deployment"
    assert res.provider == "gemini"
    assert res.model_name == "gemini:gemini-2.5-flash"
    assert client.active_provider == "gemini"
    assert client.model_name == "gemini:gemini-2.5-flash"


def test_gemini_direct_selection_when_groq_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = ScriptedChatModel(['{"category": "slow_query", "score": 0.8}'])
    captured: dict[str, Any] = {}

    def fake_factory(*, api_key: str, model: str, temperature: float, timeout_seconds: float):
        captured.update({"api_key": api_key, "model": model})
        return sentinel

    monkeypatch.setattr("integrations.groq.client.create_gemini_chat_model", fake_factory)

    client = GroqClient(
        api_key="",
        model="",
        gemini_api_key="fake-gemini-key",
        gemini_model="gemini-2.5-flash",
        provider="auto",
    )
    assert client.active_provider == "gemini"
    assert client.model_name == "gemini:gemini-2.5-flash"
    assert captured["model"] == "gemini-2.5-flash"


def test_gemini_api_key_redacted_in_logs() -> None:
    redacted = _redact({"gemini_api_key": "AIza-secret", "groq_api_key": "gsk_secret", "ok": 1})
    assert redacted["gemini_api_key"] == "[REDACTED]"
    assert redacted["groq_api_key"] == "[REDACTED]"
    assert redacted["ok"] == 1
