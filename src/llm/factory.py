"""Picks a provider from config. One place to add a third one later."""
from __future__ import annotations

from ..config import Settings
from .base import LLMError, LLMProvider
from .gemini import GeminiProvider
from .groq import GroqProvider


def build_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "gemini":
        if not settings.google_api_key:
            raise LLMError("GOOGLE_API_KEY is not set.")
        return GeminiProvider(settings.google_api_key, settings.gemini_model,
                              settings.request_timeout)
    if settings.llm_provider == "groq":
        if not settings.groq_api_key:
            raise LLMError("GROQ_API_KEY is not set.")
        return GroqProvider(settings.groq_api_key, settings.groq_model,
                            settings.request_timeout)
    raise LLMError(f"Unknown LLM provider '{settings.llm_provider}'. "
                   f"Use 'gemini' or 'groq'.")
