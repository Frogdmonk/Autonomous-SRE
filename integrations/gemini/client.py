"""Google Gemini chat model factory using langchain-google-genai."""

from __future__ import annotations

from typing import Any

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


class GeminiConfigError(Exception):
    """Raised when GEMINI_API_KEY is missing."""


def create_gemini_chat_model(
    *,
    api_key: str,
    model: str = DEFAULT_GEMINI_MODEL,
    temperature: float = 0.1,
    timeout_seconds: float = 30.0,
) -> Any:
    if not api_key or not api_key.strip():
        raise GeminiConfigError("GEMINI_API_KEY is required for Gemini API inference")
    model_name = (model or DEFAULT_GEMINI_MODEL).strip()
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        google_api_key=api_key.strip(),
        model=model_name,
        temperature=temperature,
        timeout=timeout_seconds,
        max_retries=0,
    )
