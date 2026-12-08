"""Explicit LLM provider factory with zero automatic fallback between providers."""

from app.config import Settings, get_settings
from app.llm.base import LLMConfigurationError, LLMProvider
from app.llm.gemini_provider import GeminiLLMProvider
from app.llm.groq_provider import GroqLLMProvider


def create_llm_provider(settings: Settings | None = None) -> LLMProvider:
    """
    Instantiate strictly the provider configured via `LLM_PROVIDER`.

    Never falls back from Gemini to Groq or from Groq to Gemini, and validates
    credential presence cleanly without calling external APIs during creation.
    """
    active = settings or get_settings()
    if active.LLM_PROVIDER == "gemini":
        key = (
            active.GEMINI_API_KEY.get_secret_value().strip()
            if active.GEMINI_API_KEY is not None
            else ""
        )
        if not key:
            raise LLMConfigurationError(
                code="GEMINI_API_KEY_MISSING",
                message="GEMINI_API_KEY is not configured for selected LLM_PROVIDER=gemini.",
            )
        return GeminiLLMProvider(settings=active)

    if active.LLM_PROVIDER == "groq":
        key = (
            active.GROQ_API_KEY.get_secret_value().strip()
            if active.GROQ_API_KEY is not None
            else ""
        )
        if not key:
            raise LLMConfigurationError(
                code="GROQ_API_KEY_MISSING",
                message="GROQ_API_KEY is not configured for selected LLM_PROVIDER=groq.",
            )
        return GroqLLMProvider(settings=active)

    raise LLMConfigurationError(
        code="UNSUPPORTED_LLM_PROVIDER",
        message=f"Unsupported LLM_PROVIDER '{active.LLM_PROVIDER}'.",
    )
