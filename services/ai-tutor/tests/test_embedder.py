"""Unit, mocked error-handling, and real Gemini Embedding API tests."""

import math
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from google.genai.errors import APIError
import numpy as np
import pytest

from app.config import Settings, get_settings
from app.rag.embedder import (
    EmbeddingAPIError,
    EmbeddingConfigurationError,
    EmbeddingProvider,
    EmbeddingRateLimitError,
    EmbeddingTimeoutError,
    EmbeddingValidationError,
    GeminiEmbeddingProvider,
    cosine_similarity,
    create_embedding_provider,
)


def _test_settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="test",
        EMBEDDING_MAX_RETRIES=1,
        **overrides,
    )


def _mock_client_returning(vectors: list[list[float]]) -> MagicMock:
    client = MagicMock()
    client.models.embed_content.return_value = SimpleNamespace(
        embeddings=[SimpleNamespace(values=vec) for vec in vectors]
    )
    return client


# ── Interface & Configuration Tests ────────────────────────────────────────────


def test_factory_returns_gemini_provider_implementing_interface() -> None:
    provider = create_embedding_provider(_test_settings())
    assert isinstance(provider, EmbeddingProvider)
    assert provider.provider_name == "gemini"
    assert provider.model_name == "gemini-embedding-001"
    assert provider.dimension == 768


def test_missing_api_key_fails_closed() -> None:
    provider = GeminiEmbeddingProvider(settings=_test_settings(GEMINI_API_KEY=None))
    with pytest.raises(EmbeddingConfigurationError) as exc_info:
        provider.embed_query("What is 1/2 + 1/4?")
    assert exc_info.value.code == "GEMINI_API_KEY_MISSING"


@pytest.mark.parametrize("bad_input", ["", "   \n\t  "])
def test_rejects_empty_inputs(bad_input: str) -> None:
    provider = GeminiEmbeddingProvider(settings=_test_settings(), client=MagicMock())
    with pytest.raises(EmbeddingValidationError) as exc_info:
        provider.embed_query(bad_input)
    assert exc_info.value.code == "EMPTY_INPUT"

    with pytest.raises(EmbeddingValidationError) as exc_doc:
        provider.embed_document(bad_input)
    assert exc_doc.value.code == "EMPTY_INPUT"


def test_rejects_empty_batch_and_oversized_input() -> None:
    provider = GeminiEmbeddingProvider(settings=_test_settings(), client=MagicMock())
    with pytest.raises(EmbeddingValidationError) as exc_batch:
        provider.embed_documents([])
    assert exc_batch.value.code == "EMPTY_BATCH"

    oversized = " ".join(["fraction"] * 2200)
    with pytest.raises(EmbeddingValidationError) as exc_long:
        provider.embed_document(oversized)
    assert exc_long.value.code == "INPUT_TOO_LONG"


def test_boundary_input_uses_native_gemini_count_tokens() -> None:
    mock_client = MagicMock()
    mock_client.models.count_tokens.return_value = SimpleNamespace(total_tokens=2055)
    provider = GeminiEmbeddingProvider(settings=_test_settings(), client=mock_client)

    boundary_text = " ".join(["algebra"] * 1300)
    with pytest.raises(EmbeddingValidationError) as exc_info:
        provider.embed_document(boundary_text)
    assert exc_info.value.code == "INPUT_TOO_LONG"
    mock_client.models.count_tokens.assert_called_once()
    mock_client.models.embed_content.assert_not_called()


# ── Mocked SDK Task Types, Normalization, Error & Retry Tests ──────────────────


def test_document_and_query_task_types_and_l2_normalization() -> None:
    # Unnormalized 768-d vector (all 2.0) -> provider must L2-normalize to unit norm.
    raw_vec = [2.0] * 768
    mock_client = _mock_client_returning([raw_vec])
    provider = GeminiEmbeddingProvider(settings=_test_settings(), client=mock_client)

    doc_vec = provider.embed_document("Fractions have a numerator and denominator.", title="Fractions")
    call_kwargs = mock_client.models.embed_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-embedding-001"
    assert call_kwargs["config"].task_type == "RETRIEVAL_DOCUMENT"
    assert call_kwargs["config"].output_dimensionality == 768
    assert call_kwargs["config"].title == "Fractions"
    assert len(doc_vec) == 768
    assert abs(float(np.linalg.norm(doc_vec)) - 1.0) < 1e-6

    query_vec = provider.embed_query("What is a numerator?")
    q_kwargs = mock_client.models.embed_content.call_args.kwargs
    assert q_kwargs["config"].task_type == "RETRIEVAL_QUERY"
    assert q_kwargs["config"].output_dimensionality == 768
    assert abs(float(np.linalg.norm(query_vec)) - 1.0) < 1e-6


def test_rejects_dimension_mismatch_and_non_finite_api_output() -> None:
    bad_dim_client = _mock_client_returning([[1.0] * 128])
    provider = GeminiEmbeddingProvider(settings=_test_settings(), client=bad_dim_client)
    with pytest.raises(EmbeddingValidationError) as exc_dim:
        provider.embed_query("test")
    assert exc_dim.value.code == "INVALID_OUTPUT_DIMENSION"

    nan_vec = [1.0] * 767 + [float("nan")]
    nan_client = _mock_client_returning([nan_vec])
    provider_nan = GeminiEmbeddingProvider(settings=_test_settings(), client=nan_client)
    with pytest.raises(EmbeddingValidationError) as exc_nan:
        provider_nan.embed_query("test")
    assert exc_nan.value.code == "NON_FINITE_VECTOR"


def test_handles_rate_limit_timeout_and_api_errors() -> None:
    # Rate limit (429) retries then raises EmbeddingRateLimitError.
    rl_client = MagicMock()
    rl_client.models.embed_content.side_effect = APIError(
        429, {"error": {"message": "Quota exceeded"}}
    )
    provider_rl = GeminiEmbeddingProvider(settings=_test_settings(), client=rl_client)
    with patch("app.rag.embedder.time.sleep", return_value=None):
        with pytest.raises(EmbeddingRateLimitError) as exc_rl:
            provider_rl.embed_query("What is 2+2?")
    assert exc_rl.value.code == "EMBEDDING_RATE_LIMITED"
    assert rl_client.models.embed_content.call_count == 2

    # Timeout retries then raises EmbeddingTimeoutError.
    to_client = MagicMock()
    to_client.models.embed_content.side_effect = TimeoutError("timed out")
    provider_to = GeminiEmbeddingProvider(settings=_test_settings(), client=to_client)
    with patch("app.rag.embedder.time.sleep", return_value=None):
        with pytest.raises(EmbeddingTimeoutError) as exc_to:
            provider_to.embed_query("What is 2+2?")
    assert exc_to.value.code == "EMBEDDING_TIMEOUT"
    assert to_client.models.embed_content.call_count == 2

    # 401/403 client error fails immediately without retries.
    auth_client = MagicMock()
    auth_client.models.embed_content.side_effect = APIError(
        403, {"error": {"message": "Forbidden"}}
    )
    provider_auth = GeminiEmbeddingProvider(settings=_test_settings(), client=auth_client)
    with pytest.raises(EmbeddingAPIError) as exc_auth:
        provider_auth.embed_query("What is 2+2?")
    assert exc_auth.value.code == "EMBEDDING_API_ERROR"
    assert auth_client.models.embed_content.call_count == 1


# ── Real Gemini Embedding API Integration Test ─────────────────────────────────


def test_real_gemini_embedding_api_dimensions_norm_and_similarity() -> None:
    """
    Real Gemini Embedding API integration test using synthetic educational sentences.

    Requires GEMINI_API_KEY in services/ai-tutor/.env or process environment.
    """
    live_settings = get_settings()
    if not live_settings.GEMINI_API_KEY or not live_settings.GEMINI_API_KEY.get_secret_value().strip():
        pytest.skip("GEMINI_API_KEY is not configured; skipping live Gemini Embedding API test.")

    provider = create_embedding_provider(live_settings)
    query_vec = provider.embed_query("How do you add two fractions that have the same denominator?")
    doc_vecs = provider.embed_documents(
        [
            "To add fractions with like denominators, add the numerators and keep the denominator.",
            "Photosynthesis is the process plants use to turn sunlight into glucose.",
        ],
        title="Synthetic Math vs Biology",
    )

    assert len(query_vec) == live_settings.EMBEDDING_DIMENSION
    assert all(math.isfinite(x) for x in query_vec)
    assert abs(float(np.linalg.norm(query_vec)) - 1.0) < 1e-3

    for vec in doc_vecs:
        assert len(vec) == live_settings.EMBEDDING_DIMENSION
        assert all(math.isfinite(x) for x in vec)
        assert abs(float(np.linalg.norm(vec)) - 1.0) < 1e-3

    sim_math = cosine_similarity(query_vec, doc_vecs[0])
    sim_bio = cosine_similarity(query_vec, doc_vecs[1])
    assert sim_math > sim_bio

    # Verify Gemini native count_tokens works independently of MiniLM tokenizer.
    native_count = provider.count_tokens("Find 3/4 + 1/2 = 1.25")
    assert native_count > 0
    over_limit_by_native = " ".join(["x+y=z"] * 750)  # 750 words, >2048 Gemini tokens due to symbols
    assert provider.count_tokens(over_limit_by_native) > live_settings.GEMINI_EMBEDDING_MAX_INPUT_TOKENS
    with pytest.raises(EmbeddingValidationError) as exc_native_limit:
        provider.embed_document(over_limit_by_native)
    assert exc_native_limit.value.code == "INPUT_TOO_LONG"

