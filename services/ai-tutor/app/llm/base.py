"""Abstract provider-independent LLM interface, normalized exceptions, and JSON output parser."""

from abc import ABC, abstractmethod
import json
import re

from pydantic import ValidationError

from app.schemas.llm import (
    LLMProviderName,
    LLMProviderResponse,
    StructuredLLMOutput,
    TokenCountSource,
)

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


class LLMError(Exception):
    """Normalized exception hierarchy across Gemini and Groq LLM providers."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        retry_count: int = 0,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.retry_count = retry_count


class LLMConfigurationError(LLMError):
    """Raised when the selected LLM provider or model configuration is missing or invalid."""


class LLMAuthenticationError(LLMError):
    """Raised when provider API credentials fail authentication/authorization."""


class LLMRateLimitError(LLMError):
    """Raised when provider API rate limits are exhausted."""


class LLMTimeoutError(LLMError):
    """Raised when a provider generation or token-count request times out."""


class LLMBlockedError(LLMError):
    """Raised when the upstream provider blocks a prompt or output for safety/policy reasons."""


class LLMInvalidOutputError(LLMError):
    """Raised when a provider returns empty or malformed structured JSON output."""


class LLMAPIError(LLMError):
    """Raised for transient or non-retryable upstream provider API errors."""


def sanitize_upstream_error(exc: Exception) -> str:
    """Redact potential API key prefixes from upstream SDK exception messages."""
    raw = str(exc).strip() or exc.__class__.__name__
    for prefix in ("AIza", "gsk_"):
        if prefix in raw:
            raw = raw.replace(prefix, "[REDACTED]")
    return raw[:300]


def parse_structured_llm_output(raw_text: str) -> StructuredLLMOutput:
    """Strictly parse structured JSON LLM output matching StructuredLLMOutput."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise LLMInvalidOutputError(
            code="EMPTY_MODEL_OUTPUT",
            message="Model returned an empty response.",
            retryable=False,
        )

    cleaned = raw_text.strip()
    fence_match = _JSON_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMInvalidOutputError(
            code="MALFORMED_MODEL_JSON",
            message="Model returned malformed JSON that did not match the expected response schema.",
            retryable=False,
        ) from exc

    if not isinstance(payload, dict):
        raise LLMInvalidOutputError(
            code="INVALID_MODEL_JSON_TYPE",
            message="Model JSON response must be an object.",
            retryable=False,
        )

    try:
        return StructuredLLMOutput.model_validate(payload)
    except ValidationError as exc:
        raise LLMInvalidOutputError(
            code="INVALID_MODEL_SCHEMA",
            message=f"Model JSON output failed strict schema validation: {exc.error_count()} issue(s).",
            retryable=False,
        ) from exc


class LLMProvider(ABC):
    """Provider-independent contract implemented by GeminiLLMProvider and GroqLLMProvider."""

    @property
    @abstractmethod
    def provider_name(self) -> LLMProviderName:
        """Configured provider identifier ('gemini' or 'groq')."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Exact configured model identifier used for generation."""

    @property
    @abstractmethod
    def max_context_window_tokens(self) -> int:
        """Maximum context window capacity assumed for this provider/model."""

    @property
    @abstractmethod
    def supports_native_token_count(self) -> bool:
        """Whether the provider offers native exact input token counting."""

    @abstractmethod
    def count_input_tokens(
        self,
        *,
        system_instruction: str,
        user_message: str,
    ) -> tuple[int, TokenCountSource]:
        """Return (estimated_or_exact_tokens, token_count_source)."""

    @abstractmethod
    def generate_structured(
        self,
        *,
        system_instruction: str,
        user_message: str,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_seconds: float | None = None,
    ) -> LLMProviderResponse:
        """Generate a validated structured response using separated system and user inputs."""
