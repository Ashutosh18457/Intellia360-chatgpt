"""Provider-independent embedding interface and Gemini Embedding API implementation."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
import math
import re
import threading
import time
from typing import Any

from google import genai
from google.genai import types
from google.genai.errors import APIError
import httpx
import numpy as np

from app.config import Settings, get_settings


class EmbeddingError(Exception):
    """Base exception for embedding configuration, validation, and API failures."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class EmbeddingConfigurationError(EmbeddingError):
    """Raised when embedding provider settings or credentials are missing/invalid."""


class EmbeddingValidationError(EmbeddingError):
    """Raised when input text or output vectors fail validation."""


class EmbeddingRateLimitError(EmbeddingError):
    """Raised when upstream embedding API rate limits are exhausted."""


class EmbeddingTimeoutError(EmbeddingError):
    """Raised when an embedding API call times out."""


class EmbeddingAPIError(EmbeddingError):
    """Raised on upstream embedding API failures."""


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute cosine similarity between two equal-length finite vectors."""
    if len(vec_a) != len(vec_b) or len(vec_a) == 0:
        raise EmbeddingValidationError(
            code="DIMENSION_MISMATCH",
            message="Vectors must be non-empty and of identical length.",
        )
    a = np.asarray(vec_a, dtype=np.float64)
    b = np.asarray(vec_b, dtype=np.float64)
    if not (np.isfinite(a).all() and np.isfinite(b).all()):
        raise EmbeddingValidationError(
            code="NON_FINITE_VECTOR",
            message="Cannot compute similarity for non-finite vectors.",
        )
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0.0:
        raise EmbeddingValidationError(
            code="ZERO_NORM_VECTOR",
            message="Cannot compute cosine similarity for zero-norm vector.",
        )
    return float(np.dot(a, b) / denom)


class EmbeddingProvider(ABC):
    """Provider-independent contract for document and query embeddings."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Identifier of the active embedding provider (e.g. 'gemini')."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Identifier of the active embedding model (e.g. 'gemini-embedding-001')."""

    @property
    @abstractmethod
    def dimension(self) -> int:
        """Configured output embedding vector dimensionality."""

    @abstractmethod
    def embed_document(self, text: str, *, title: str | None = None) -> list[float]:
        """Generate a normalized embedding optimized for document retrieval storage."""

    @abstractmethod
    def embed_documents(
        self,
        texts: Sequence[str],
        *,
        batch_size: int | None = None,
        title: str | None = None,
    ) -> list[list[float]]:
        """Generate normalized document embeddings for a batch of texts."""

    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """Generate a normalized embedding optimized for search queries."""


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Gemini Embedding API provider using the official google-genai SDK."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        client: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._model = self.settings.GEMINI_EMBEDDING_MODEL
        self._dimension = self.settings.EMBEDDING_DIMENSION
        self._batch_size = self.settings.EMBEDDING_BATCH_SIZE
        self._timeout_seconds = self.settings.EMBEDDING_TIMEOUT_SECONDS
        self._max_retries = self.settings.EMBEDDING_MAX_RETRIES
        self._max_input_tokens = self.settings.GEMINI_EMBEDDING_MAX_INPUT_TOKENS
        self._injected_client = client
        self._injected_client: Any | None = client
        self._client: Any | None = client
        self._clients_by_timeout_ms: dict[int, Any] = {}
        self._client_lock = threading.Lock()
        self._query_cache: dict[tuple[str, int, str], tuple[float, list[float]]] = {}
        self._query_cache_lock = threading.Lock()

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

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
                raise EmbeddingConfigurationError(
                    code="GEMINI_API_KEY_MISSING",
                    message=(
                        "GEMINI_API_KEY is not configured. Set GEMINI_API_KEY in your local "
                        "services/ai-tutor/.env file or environment before calling Gemini embeddings."
                    ),
                )
            client_instance = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(
                    timeout=timeout_ms,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
            self._clients_by_timeout_ms[timeout_ms] = client_instance
            if timeout_seconds is None:
                self._client = client_instance
            return client_instance

    def _rate_limit_delay(self, exc: Exception, attempt: int) -> float:
        msg = str(exc)
        match = re.search(r"retry\s+in\s+(\d+(?:\.\d+)?)\s*s", msg, re.IGNORECASE)
        if match:
            try:
                parsed = float(match.group(1))
                if 0.5 <= parsed <= 90.0:
                    return min(parsed + 2.0, 75.0)
            except ValueError:
                pass
        return min(32.0 * (attempt + 1), 65.0)

    def count_tokens(
        self,
        text: str,
        *,
        allow_quota_window_backoff: bool = False,
    ) -> int:
        """Count tokens natively via the Gemini API (bounded retries; interactive stays fast)."""
        client = self._get_client()
        started = time.perf_counter()
        max_call_duration = (
            max(self._timeout_seconds * 4.5, 135.0)
            if allow_quota_window_backoff
            else max(self._timeout_seconds, self._timeout_seconds * min(self._max_retries + 1, 2))
        )
        for attempt in range(self._max_retries + 1):
            try:
                response = client.models.count_tokens(
                    model=self._model,
                    contents=text,
                )
                return int(getattr(response, "total_tokens", 0) or 0)
            except (TimeoutError, httpx.TimeoutException) as exc:
                backoff = min(2.0 ** attempt, 4.0)
                if attempt < self._max_retries and (time.perf_counter() - started) + backoff < max_call_duration:
                    time.sleep(backoff)
                    continue
                raise EmbeddingTimeoutError(
                    code="EMBEDDING_TIMEOUT",
                    message=f"Gemini count_tokens request timed out after {self._timeout_seconds}s.",
                ) from exc
            except APIError as exc:
                status_code = getattr(exc, "code", None)
                if status_code in (401, 403):
                    raise EmbeddingAPIError(
                        code="EMBEDDING_API_ERROR",
                        message=f"Gemini count_tokens authentication failed (HTTP {status_code}).",
                    ) from exc
                if status_code == 429:
                    backoff = (
                        self._rate_limit_delay(exc, attempt)
                        if allow_quota_window_backoff
                        else min(2.0 ** attempt, 4.0)
                    )
                    if attempt < self._max_retries and (time.perf_counter() - started) + backoff < max_call_duration:
                        time.sleep(backoff)
                        continue
                    raise EmbeddingRateLimitError(
                        code="EMBEDDING_RATE_LIMITED",
                        message="Gemini API rate limit exceeded during token count (HTTP 429).",
                    ) from exc
                raise EmbeddingAPIError(
                    code="EMBEDDING_API_ERROR",
                    message=f"Gemini count_tokens failed (HTTP {status_code or 'unknown'}).",
                ) from exc
        raise EmbeddingAPIError(
            code="EMBEDDING_API_ERROR",
            message="Gemini count_tokens failed after retries.",
        )

    def _validate_text(self, text: str) -> str:
        if not isinstance(text, str):
            raise EmbeddingValidationError(
                code="INVALID_INPUT_TYPE",
                message="Embedding input must be a string.",
            )
        cleaned = text.strip()
        if not cleaned:
            raise EmbeddingValidationError(
                code="EMPTY_INPUT",
                message="Embedding input text must not be empty.",
            )
        # Fast local pre-guard (independent of MiniLM): words >= tokens for standard prose,
        # and characters/3 gives a conservative upper check for dense expressions.
        word_count = len(cleaned.split())
        if word_count > self._max_input_tokens:
            raise EmbeddingValidationError(
                code="INPUT_TOO_LONG",
                message=(
                    f"Input length ({word_count} words) exceeds Gemini embedding limit "
                    f"({self._max_input_tokens} tokens)."
                ),
            )
        # Near the boundary (or for dense symbolic/math text), verify exact Gemini native token count.
        if word_count >= int(self._max_input_tokens * 0.25) or len(cleaned) >= self._max_input_tokens * 2:
            native_tokens = self.count_tokens(cleaned)
            if native_tokens > self._max_input_tokens:
                raise EmbeddingValidationError(
                    code="INPUT_TOO_LONG",
                    message=(
                        f"Input length ({native_tokens} Gemini tokens) exceeds limit "
                        f"({self._max_input_tokens} tokens)."
                    ),
                )
        return cleaned

    def _normalize_and_validate_vector(self, values: Sequence[float]) -> list[float]:
        if len(values) != self._dimension:
            raise EmbeddingValidationError(
                code="INVALID_OUTPUT_DIMENSION",
                message=(
                    f"Expected {self._dimension}-dimensional embedding from '{self._model}', "
                    f"received {len(values)}."
                ),
            )
        arr = np.asarray(values, dtype=np.float64)
        if not np.isfinite(arr).all():
            raise EmbeddingValidationError(
                code="NON_FINITE_VECTOR",
                message="Gemini embedding response contained NaN or Inf values.",
            )
        norm = float(np.linalg.norm(arr))
        if not math.isfinite(norm) or norm == 0.0:
            raise EmbeddingValidationError(
                code="ZERO_NORM_VECTOR",
                message="Gemini embedding response produced a zero-norm vector.",
            )
        # gemini-embedding-001 requires manual L2 normalization when output_dimensionality < 3072.
        normalized = arr / norm
        return [float(x) for x in normalized.tolist()]

    def _call_with_retries(
        self,
        *,
        contents: list[str],
        task_type: str,
        title: str | None = None,
        allow_quota_window_backoff: bool = False,
        timeout_seconds: float | None = None,
        max_retries_override: int | None = None,
    ) -> list[list[float]]:
        if timeout_seconds is not None and timeout_seconds <= 0:
            raise EmbeddingTimeoutError(
                code="EMBEDDING_TIMEOUT",
                message="Embedding deadline exhausted before calling Gemini API.",
            )
        client = self._get_client(timeout_seconds=timeout_seconds)
        config_kwargs: dict[str, Any] = {
            "task_type": task_type,
            "output_dimensionality": self._dimension,
        }
        if title and task_type == "RETRIEVAL_DOCUMENT":
            config_kwargs["title"] = title.strip()[:256]

        config = types.EmbedContentConfig(**config_kwargs)

        effective_timeout = timeout_seconds if timeout_seconds is not None else self._timeout_seconds
        effective_max_retries = (
            self._max_retries if max_retries_override is None else min(self._max_retries, max_retries_override)
        )
        started = time.perf_counter()
        max_call_duration = (
            max(effective_timeout * 4.5, 135.0)
            if allow_quota_window_backoff
            else effective_timeout
            if timeout_seconds is not None
            else max(effective_timeout, effective_timeout * min(effective_max_retries + 1, 2))
        )
        last_exc: Exception | None = None
        for attempt in range(effective_max_retries + 1):
            try:
                response = client.models.embed_content(
                    model=self._model,
                    contents=contents,
                    config=config,
                )
                embeddings = getattr(response, "embeddings", None) or []
                if len(embeddings) != len(contents):
                    raise EmbeddingAPIError(
                        code="EMBEDDING_COUNT_MISMATCH",
                        message=(
                            f"Expected {len(contents)} embedding(s) from Gemini, "
                            f"received {len(embeddings)}."
                        ),
                    )
                return [
                    self._normalize_and_validate_vector(getattr(item, "values", []) or [])
                    for item in embeddings
                ]
            except EmbeddingError:
                raise
            except (TimeoutError, httpx.TimeoutException) as exc:
                last_exc = exc
                backoff = min(2.0 ** attempt, 4.0)
                if attempt < effective_max_retries and (time.perf_counter() - started) + backoff < max_call_duration:
                    time.sleep(backoff)
                    continue
                raise EmbeddingTimeoutError(
                    code="EMBEDDING_TIMEOUT",
                    message=f"Gemini embedding request timed out after {effective_timeout}s.",
                ) from exc
            except APIError as exc:
                last_exc = exc
                status_code = getattr(exc, "code", None)
                if status_code in (401, 403):
                    raise EmbeddingAPIError(
                        code="EMBEDDING_API_ERROR",
                        message=f"Gemini embedding authentication failed (HTTP {status_code}).",
                    ) from exc
                if status_code == 429:
                    backoff = (
                        self._rate_limit_delay(exc, attempt)
                        if allow_quota_window_backoff
                        else min(2.0 ** attempt, 4.0)
                    )
                    if attempt < effective_max_retries and (time.perf_counter() - started) + backoff < max_call_duration:
                        time.sleep(backoff)
                        continue
                    raise EmbeddingRateLimitError(
                        code="EMBEDDING_RATE_LIMITED",
                        message="Gemini embedding API rate limit exceeded (HTTP 429).",
                    ) from exc
                if isinstance(status_code, int) and status_code >= 500:
                    backoff = min(2.0 ** attempt, 4.0)
                    if attempt < effective_max_retries and (time.perf_counter() - started) + backoff < max_call_duration:
                        time.sleep(backoff)
                        continue
                    raise EmbeddingAPIError(
                        code="EMBEDDING_UPSTREAM_UNAVAILABLE",
                        message=f"Gemini embedding service error (HTTP {status_code}).",
                    ) from exc
                raise EmbeddingAPIError(
                    code="EMBEDDING_API_ERROR",
                    message=f"Gemini embedding request failed (HTTP {status_code or 'unknown'}).",
                ) from exc
            except Exception as exc:
                raise EmbeddingAPIError(
                    code="EMBEDDING_API_ERROR",
                    message=f"Unexpected error calling Gemini embedding API: {type(exc).__name__}",
                ) from exc

        raise EmbeddingAPIError(
            code="EMBEDDING_API_ERROR",
            message=f"Gemini embedding request failed after retries: {last_exc}",
        )

    def embed_document(self, text: str, *, title: str | None = None) -> list[float]:
        validated = self._validate_text(text)
        return self._call_with_retries(
            contents=[validated],
            task_type="RETRIEVAL_DOCUMENT",
            title=title,
            allow_quota_window_backoff=False,
        )[0]

    def embed_documents(
        self,
        texts: Sequence[str],
        *,
        batch_size: int | None = None,
        title: str | None = None,
        allow_quota_window_backoff: bool = True,
    ) -> list[list[float]]:
        if not texts:
            raise EmbeddingValidationError(
                code="EMPTY_BATCH",
                message="Document batch must contain at least one text.",
            )
        effective_batch = batch_size if batch_size is not None else self._batch_size
        if effective_batch < 1:
            raise EmbeddingValidationError(
                code="INVALID_BATCH_SIZE",
                message="batch_size must be >= 1.",
            )

        validated = [self._validate_text(item) for item in texts]
        results: list[list[float]] = []
        for start in range(0, len(validated), effective_batch):
            slice_texts = validated[start : start + effective_batch]
            results.extend(
                self._call_with_retries(
                    contents=slice_texts,
                    task_type="RETRIEVAL_DOCUMENT",
                    title=title,
                    allow_quota_window_backoff=allow_quota_window_backoff,
                )
            )
        return results

    def embed_query(self, text: str, *, timeout_seconds: float | None = None) -> list[float]:
        """Embed a single interactive student query with safe TTL caching for live traffic."""
        validated = self._validate_text(text)
        cache_key = (self._model, self._dimension, validated)
        now = time.monotonic()
        if self._injected_client is None:
            with self._query_cache_lock:
                cached = self._query_cache.get(cache_key)
                if cached is not None and (now - cached[0]) < 600.0:
                    return list(cached[1])

        vec = self._call_with_retries(
            contents=[validated],
            task_type="RETRIEVAL_QUERY",
            allow_quota_window_backoff=False,
            timeout_seconds=timeout_seconds,
            max_retries_override=1 if timeout_seconds is not None else None,
        )[0]
        if self._injected_client is None:
            with self._query_cache_lock:
                if len(self._query_cache) >= 256:
                    oldest_key = next(iter(self._query_cache))
                    self._query_cache.pop(oldest_key, None)
                self._query_cache[cache_key] = (time.monotonic(), list(vec))
        return vec


def create_embedding_provider(settings: Settings | None = None) -> EmbeddingProvider:
    """Instantiate the configured embedding provider with no automatic fallback."""
    active = settings or get_settings()
    if active.EMBEDDING_PROVIDER == "gemini":
        return GeminiEmbeddingProvider(settings=active)
    raise EmbeddingConfigurationError(
        code="UNSUPPORTED_EMBEDDING_PROVIDER",
        message=f"Unsupported embedding provider '{active.EMBEDDING_PROVIDER}'.",
    )

