"""Groq LLM provider using the official groq Python SDK."""

import threading
import time
from typing import Any

import groq
from groq import Groq
import httpx

from app.config import Settings, get_settings
from app.llm.base import (
    LLMAPIError,
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMError,
    LLMProvider,
    LLMRateLimitError,
    LLMTimeoutError,
    parse_structured_llm_output,
)
from app.schemas.llm import (
    LLMProviderName,
    LLMProviderResponse,
    LLMTokenUsage,
    TokenCountSource,
)


class GroqLLMProvider(LLMProvider):
    """Groq text generation provider using official chat completions JSON mode."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        client: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._model = self.settings.GROQ_LLM_MODEL.strip()
        if not self._model:
            raise LLMConfigurationError(
                code="INVALID_GROQ_LLM_MODEL",
                message="GROQ_LLM_MODEL must specify a valid Groq generation model.",
            )
        self._temperature = self.settings.LLM_TEMPERATURE
        self._max_output_tokens = self.settings.LLM_MAX_OUTPUT_TOKENS
        self._timeout_seconds = self.settings.LLM_TIMEOUT_SECONDS
        self._max_retries = self.settings.LLM_MAX_RETRIES
        self._injected_client: Any | None = client
        self._client: Any | None = client
        self._client_timeout_seconds: float | None = None
        self._clients_by_timeout_ms: dict[int, Any] = {}
        self._client_lock = threading.Lock()

    @property
    def provider_name(self) -> LLMProviderName:
        return "groq"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def max_context_window_tokens(self) -> int:
        return 131072

    @property
    def supports_native_token_count(self) -> bool:
        return False

    def _get_client(self, timeout_seconds: float | None = None) -> Any:
        if self._injected_client is not None:
            return self._injected_client
        effective_timeout = timeout_seconds if timeout_seconds is not None else self._timeout_seconds
        timeout_ms = max(1000, int(effective_timeout * 1000))
        with self._client_lock:
            if timeout_seconds is None and self._client is not None:
                return self._client
            cached = self._clients_by_timeout_ms.get(timeout_ms)
            if cached is not None:
                return cached
            api_key = (
                self.settings.GROQ_API_KEY.get_secret_value().strip()
                if self.settings.GROQ_API_KEY is not None
                else ""
            )
            if not api_key:
                raise LLMConfigurationError(
                    code="GROQ_API_KEY_MISSING",
                    message=(
                        "GROQ_API_KEY is not configured. Set GROQ_API_KEY in local "
                        "services/ai-tutor/.env or environment variables before selecting LLM_PROVIDER=groq."
                    ),
                )
            client_instance = Groq(
                api_key=api_key,
                timeout=timeout_ms / 1000.0,
                max_retries=0,  # Retries managed uniformly below for consistent telemetry
            )
            self._clients_by_timeout_ms[timeout_ms] = client_instance
            if timeout_seconds is None:
                self._client = client_instance
                self._client_timeout_seconds = effective_timeout
            return client_instance

    def count_input_tokens(
        self,
        *,
        system_instruction: str,
        user_message: str,
    ) -> tuple[int, TokenCountSource]:
        """
        Compute a documented conservative upper-bound token estimate for Groq.

        Groq does not expose a native pre-call token-counting API endpoint; estimates
        use max(words * 1.45, chars / 3.0) + chat framing margin and are explicitly
        tagged as `conservative_char_word_estimate`.
        """
        combined = f"{system_instruction}\n{user_message}"
        words_est = int(len(combined.split()) * 1.45)
        chars_est = int(len(combined) / 3.0)
        framing_overhead = 48
        return max(1, max(words_est, chars_est) + framing_overhead), "conservative_char_word_estimate"

    @staticmethod
    def _map_groq_error(exc: Exception) -> LLMError:
        if isinstance(exc, (groq.AuthenticationError, groq.PermissionDeniedError)):
            return LLMAuthenticationError(
                code="LLM_AUTHENTICATION_FAILED",
                message="Groq authentication or authorization failed.",
                retryable=False,
            )
        if isinstance(exc, groq.RateLimitError):
            return LLMRateLimitError(
                code="LLM_RATE_LIMITED",
                message="Groq API rate limit exceeded (HTTP 429).",
                retryable=True,
            )
        if isinstance(exc, (groq.APITimeoutError, TimeoutError, httpx.TimeoutException)):
            return LLMTimeoutError(
                code="LLM_TIMEOUT",
                message="Groq generation request timed out.",
                retryable=True,
            )
        if isinstance(exc, (groq.InternalServerError, groq.APIConnectionError)):
            return LLMAPIError(
                code="LLM_UPSTREAM_UNAVAILABLE",
                message=f"Groq upstream connection/server error ({type(exc).__name__}).",
                retryable=True,
            )
        if isinstance(exc, groq.APIStatusError):
            code = getattr(exc, "status_code", None)
            retryable = bool(isinstance(code, int) and (code == 429 or code >= 500))
            return LLMAPIError(
                code="LLM_API_ERROR",
                message=f"Groq API error (HTTP {code or 'unknown'}).",
                retryable=retryable,
            )
        return LLMAPIError(
            code="LLM_UNEXPECTED_ERROR",
            message=f"Unexpected Groq generation error: {type(exc).__name__}.",
            retryable=False,
        )

    def generate_structured(
        self,
        *,
        system_instruction: str,
        user_message: str,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
    ) -> LLMProviderResponse:
        effective_timeout = timeout_seconds if timeout_seconds is not None else self._timeout_seconds
        if effective_timeout <= 0:
            raise LLMTimeoutError(
                code="LLM_TIMEOUT",
                message="Request deadline expired before calling Groq generation.",
                retryable=False,
            )
        client = self._get_client(timeout_seconds=effective_timeout)
        effective_temp = self._temperature if temperature is None else temperature
        effective_max_out = (
            self._max_output_tokens if max_output_tokens is None else max_output_tokens
        )
        messages = [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_message},
        ]

        effective_max_retries = (
            self._max_retries if max_retries is None else min(self._max_retries, max_retries)
        )
        max_call_duration = (
            effective_timeout
            if timeout_seconds is not None
            else max(effective_timeout, effective_timeout * min(effective_max_retries + 1, 2))
        )
        started = time.perf_counter()
        last_exc: LLMError | None = None
        retries_used = 0

        for attempt in range(effective_max_retries + 1):
            try:
                completion = client.chat.completions.create(
                    model=self._model,
                    messages=messages,
                    temperature=effective_temp,
                    max_completion_tokens=effective_max_out,
                    response_format={"type": "json_object"},
                )
                choices = getattr(completion, "choices", None) or []
                message_obj = getattr(choices[0], "message", None) if choices else None
                raw_text = (getattr(message_obj, "content", None) or "") if message_obj else ""
                parsed = parse_structured_llm_output(raw_text)

                usage = getattr(completion, "usage", None)
                prompt_tok = getattr(usage, "prompt_tokens", None)
                out_tok = getattr(usage, "completion_tokens", None)
                total_tok = getattr(usage, "total_tokens", None)

                return LLMProviderResponse(
                    provider="groq",
                    model=self._model,
                    raw_text=raw_text,
                    parsed=parsed,
                    usage=LLMTokenUsage(
                        input_tokens=int(prompt_tok) if prompt_tok is not None else None,
                        output_tokens=int(out_tok) if out_tok is not None else None,
                        total_tokens=int(total_tok) if total_tok is not None else None,
                    ),
                    token_count_source="conservative_char_word_estimate",
                    provider_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    retry_count=retries_used,
                )
            except LLMError as exc:
                if exc.retryable and attempt < effective_max_retries:
                    backoff = min(2.0 ** attempt, 4.0)
                    if (time.perf_counter() - started) + backoff + 0.5 < max_call_duration:
                        retries_used += 1
                        last_exc = exc
                        time.sleep(backoff)
                        continue
                exc.retry_count = retries_used
                raise
            except Exception as exc:
                mapped = self._map_groq_error(exc)
                mapped.retry_count = retries_used
                if mapped.retryable and attempt < effective_max_retries:
                    backoff = min(2.0 ** attempt, 4.0)
                    if (time.perf_counter() - started) + backoff + 0.5 < max_call_duration:
                        retries_used += 1
                        last_exc = mapped
                        time.sleep(backoff)
                        continue
                raise mapped from exc

        assert last_exc is not None
        last_exc.retry_count = retries_used
        raise last_exc
