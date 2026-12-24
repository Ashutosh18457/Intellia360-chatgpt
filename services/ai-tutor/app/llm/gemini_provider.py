"""Gemini LLM provider using the official google-genai Python SDK."""

import threading
import time
from typing import Any, Literal

from google import genai
from google.genai import types
from google.genai.errors import APIError
import httpx
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.llm.base import (
    LLMAPIError,
    LLMAuthenticationError,
    LLMBlockedError,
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
    StructuredLLMOutput,
    TokenCountSource,
)

_BLOCKED_FINISH_REASONS = {
    "SAFETY",
    "RECITATION",
    "BLOCKLIST",
    "PROHIBITED_CONTENT",
    "SPII",
    "IMAGE_SAFETY",
}


class _GeminiResponseSchema(BaseModel):
    """Gemini-compatible OpenAPI schema subset (avoids additionalProperties=false HTTP 400)."""

    status: Literal["answered", "insufficient_context", "refused"]
    answer: str
    citation_ids: list[str]


class GeminiLLMProvider(LLMProvider):
    """Gemini text generation provider via google-genai with structured JSON schema support."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        client: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._model = self.settings.GEMINI_LLM_MODEL.strip()
        if not self._model or "embedding" in self._model.lower():
            raise LLMConfigurationError(
                code="INVALID_GEMINI_LLM_MODEL",
                message="GEMINI_LLM_MODEL must specify a Gemini text generation model.",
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
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def max_context_window_tokens(self) -> int:
        return 1048576

    @property
    def supports_native_token_count(self) -> bool:
        return True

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
                self.settings.GEMINI_API_KEY.get_secret_value().strip()
                if self.settings.GEMINI_API_KEY is not None
                else ""
            )
            if not api_key:
                raise LLMConfigurationError(
                    code="GEMINI_API_KEY_MISSING",
                    message=(
                        "GEMINI_API_KEY is not configured. Set GEMINI_API_KEY in local "
                        "services/ai-tutor/.env or environment variables."
                    ),
                )
            client_instance = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    timeout=timeout_ms,
                    retry_options=types.HttpRetryOptions(attempts=1),  # Retries managed uniformly below (no SDK multiplication)
                ),
            )
            self._clients_by_timeout_ms[timeout_ms] = client_instance
            if timeout_seconds is None:
                self._client = client_instance
                self._client_timeout_seconds = effective_timeout
            return client_instance

    def list_available_generation_models(self) -> list[str]:
        """Inspect available Gemini models supporting generateContent."""
        client = self._get_client()
        models: list[str] = []
        for item in client.models.list():
            actions = getattr(item, "supported_actions", None) or []
            name = str(getattr(item, "name", "") or "")
            if "generateContent" in actions and "gemini" in name.lower():
                models.append(name.removeprefix("models/"))
        return models

    def count_input_tokens(
        self,
        *,
        system_instruction: str,
        user_message: str,
        timeout_seconds: float | None = None,
    ) -> tuple[int, TokenCountSource]:
        """
        Count Gemini input tokens using the official Gemini Developer API.

        Includes both `system_instruction` and `user_message` (verified metadata, context,
        citations, student question). Structured `response_schema` parameters are not supported
        by `count_tokens` in the Gemini Developer API and are accounted for separately via
        `schema_overhead_tokens` in `token_budget.py`.
        """
        if timeout_seconds is not None and timeout_seconds <= 0:
            raise LLMTimeoutError(
                code="LLM_TIMEOUT",
                message="Request deadline expired before counting Gemini input tokens.",
                retryable=False,
            )
        client = self._get_client(timeout_seconds=timeout_seconds)
        try:
            response = client.models.count_tokens(
                model=self._model,
                contents=[system_instruction, user_message],
            )
            total = int(getattr(response, "total_tokens", 0) or 0)
            return max(1, total), "gemini_native"
        except LLMError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise LLMTimeoutError(
                code="LLM_TIMEOUT",
                message="Gemini count_tokens request timed out.",
                retryable=True,
            ) from exc
        except APIError as exc:
            raise self._map_api_error(exc) from exc
        except Exception as exc:
            raise LLMAPIError(
                code="LLM_TOKEN_COUNT_ERROR",
                message=f"Gemini count_tokens failed: {type(exc).__name__}.",
                retryable=True,
            ) from exc

    @staticmethod
    def _map_api_error(exc: APIError) -> LLMError:
        status_code = getattr(exc, "code", None)
        if status_code in (401, 403):
            return LLMAuthenticationError(
                code="LLM_AUTHENTICATION_FAILED",
                message=f"Gemini authentication failed (HTTP {status_code}).",
                retryable=False,
            )
        if status_code == 429:
            return LLMRateLimitError(
                code="LLM_RATE_LIMITED",
                message="Gemini generation API rate limit exceeded (HTTP 429).",
                retryable=True,
            )
        if isinstance(status_code, int) and status_code >= 500:
            return LLMAPIError(
                code="LLM_UPSTREAM_UNAVAILABLE",
                message=f"Gemini upstream service error (HTTP {status_code}).",
                retryable=True,
            )
        return LLMAPIError(
            code="LLM_API_ERROR",
            message=f"Gemini API error (HTTP {status_code or 'unknown'}).",
            retryable=False,
        )

    @staticmethod
    def _check_blocked_response(response: Any) -> None:
        prompt_feedback = getattr(response, "prompt_feedback", None)
        block_reason = getattr(prompt_feedback, "block_reason", None)
        if block_reason:
            raise LLMBlockedError(
                code="LLM_PROMPT_BLOCKED",
                message=f"Gemini blocked the prompt ({getattr(block_reason, 'name', block_reason)}).",
                retryable=False,
            )

        candidates = getattr(response, "candidates", None) or []
        if candidates:
            finish_reason = getattr(candidates[0], "finish_reason", None)
            finish_name = str(getattr(finish_reason, "name", finish_reason or "")).upper()
            if finish_name in _BLOCKED_FINISH_REASONS:
                raise LLMBlockedError(
                    code="LLM_RESPONSE_BLOCKED",
                    message=f"Gemini blocked the generated output ({finish_name}).",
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
                message="Request deadline expired before calling Gemini generation.",
                retryable=False,
            )
        client = self._get_client(timeout_seconds=effective_timeout)
        effective_temp = self._temperature if temperature is None else temperature
        effective_max_out = (
            self._max_output_tokens if max_output_tokens is None else max_output_tokens
        )
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=effective_temp,
            max_output_tokens=effective_max_out,
            response_mime_type="application/json",
            response_schema=_GeminiResponseSchema,
        )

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
                response = client.models.generate_content(
                    model=self._model,
                    contents=user_message,
                    config=config,
                )
                self._check_blocked_response(response)
                raw_text = getattr(response, "text", None) or ""
                parsed = parse_structured_llm_output(raw_text)

                usage_meta = getattr(response, "usage_metadata", None)
                prompt_tok = getattr(usage_meta, "prompt_token_count", None)
                out_tok = getattr(usage_meta, "candidates_token_count", None)
                total_tok = getattr(usage_meta, "total_token_count", None)

                return LLMProviderResponse(
                    provider="gemini",
                    model=self._model,
                    raw_text=raw_text,
                    parsed=parsed,
                    usage=LLMTokenUsage(
                        input_tokens=int(prompt_tok) if prompt_tok is not None else None,
                        output_tokens=int(out_tok) if out_tok is not None else None,
                        total_tokens=int(total_tok) if total_tok is not None else None,
                    ),
                    token_count_source="gemini_native",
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
            except (TimeoutError, httpx.TimeoutException) as exc:
                err = LLMTimeoutError(
                    code="LLM_TIMEOUT",
                    message=f"Gemini request timed out after {effective_timeout}s.",
                    retryable=True,
                    retry_count=retries_used,
                )
                if attempt < effective_max_retries:
                    backoff = min(2.0 ** attempt, 4.0)
                    if (time.perf_counter() - started) + backoff + 0.5 < max_call_duration:
                        retries_used += 1
                        last_exc = err
                        time.sleep(backoff)
                        continue
                raise err from exc
            except APIError as exc:
                mapped = self._map_api_error(exc)
                mapped.retry_count = retries_used
                if mapped.retryable and attempt < effective_max_retries:
                    backoff = min(2.0 ** attempt, 4.0)
                    if (time.perf_counter() - started) + backoff + 0.5 < max_call_duration:
                        retries_used += 1
                        last_exc = mapped
                        time.sleep(backoff)
                        continue
                raise mapped from exc
            except Exception as exc:
                raise LLMAPIError(
                    code="LLM_UNEXPECTED_ERROR",
                    message=f"Unexpected Gemini generation error: {type(exc).__name__}.",
                    retryable=False,
                    retry_count=retries_used,
                ) from exc

        assert last_exc is not None
        last_exc.retry_count = retries_used
        raise last_exc
