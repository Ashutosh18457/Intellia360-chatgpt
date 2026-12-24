"""Tests for provider-independent LLM interface, factory, Gemini provider, and Groq provider."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from google.genai.errors import APIError as GeminiAPIError
import groq
import httpx
import pytest

from app.config import Settings
from app.llm.base import (
    LLMAuthenticationError,
    LLMBlockedError,
    LLMConfigurationError,
    LLMInvalidOutputError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.llm.gemini_provider import GeminiLLMProvider
from app.llm.groq_provider import GroqLLMProvider
from app.llm.provider_factory import create_llm_provider


def _settings(**overrides) -> Settings:
    params = {
        "_env_file": None,
        "APP_ENV": "test",
        "LOG_LEVEL": "WARNING",
        "LLM_MAX_RETRIES": 1,
    }
    params.update(overrides)
    return Settings(**params)


def test_provider_factory_explicit_selection_and_missing_keys() -> None:
    g_cfg = _settings(LLM_PROVIDER="gemini", GEMINI_API_KEY="fake-gem-key")
    g_prov = create_llm_provider(g_cfg)
    assert isinstance(g_prov, GeminiLLMProvider)
    assert g_prov.provider_name == "gemini"
    assert g_prov.model_name == "gemini-3.5-flash-lite"

    q_cfg = _settings(LLM_PROVIDER="groq", GROQ_API_KEY="fake-groq-key")
    q_prov = create_llm_provider(q_cfg)
    assert isinstance(q_prov, GroqLLMProvider)
    assert q_prov.provider_name == "groq"
    assert q_prov.model_name == "llama-3.1-8b-instant"

    with pytest.raises(LLMConfigurationError) as exc_gem:
        create_llm_provider(_settings(LLM_PROVIDER="gemini", GEMINI_API_KEY=None, GROQ_API_KEY="present"))
    assert exc_gem.value.code == "GEMINI_API_KEY_MISSING"  # No fallback to Groq

    with pytest.raises(LLMConfigurationError) as exc_groq:
        create_llm_provider(_settings(LLM_PROVIDER="groq", GROQ_API_KEY=None, GEMINI_API_KEY="present"))
    assert exc_groq.value.code == "GROQ_API_KEY_MISSING"  # No fallback to Gemini


def test_gemini_provider_structured_output_blocked_and_error_mapping() -> None:
    mock_client = MagicMock()
    mock_client.models.count_tokens.return_value = SimpleNamespace(total_tokens=42)
    mock_client.models.generate_content.return_value = SimpleNamespace(
        text='{"status": "answered", "answer": "Use a common denominator [S1].", "citation_ids": ["S1"]}',
        prompt_feedback=None,
        candidates=[SimpleNamespace(finish_reason="STOP")],
        usage_metadata=SimpleNamespace(prompt_token_count=42, candidates_token_count=12, total_token_count=54),
    )

    provider = GeminiLLMProvider(settings=_settings(GEMINI_API_KEY="k"), client=mock_client)
    toks, src = provider.count_input_tokens(system_instruction="sys", user_message="user")
    assert toks == 42 and src == "gemini_native"

    res = provider.generate_structured(system_instruction="sys", user_message="user")
    assert res.provider == "gemini"
    assert res.parsed.status == "answered"
    assert res.parsed.citation_ids == ["S1"]
    assert res.usage.input_tokens == 42 and res.usage.output_tokens == 12

    # Blocked safety response raises LLMBlockedError
    mock_client.models.generate_content.return_value = SimpleNamespace(
        text="",
        prompt_feedback=None,
        candidates=[SimpleNamespace(finish_reason="SAFETY")],
    )
    with pytest.raises(LLMBlockedError):
        provider.generate_structured(system_instruction="sys", user_message="user")

    # 401/403 maps cleanly to non-retryable LLMAuthenticationError
    mock_client.models.generate_content.side_effect = GeminiAPIError(403, {"error": {"message": "bad key"}}, None)
    with pytest.raises(LLMAuthenticationError):
        provider.generate_structured(system_instruction="sys", user_message="user")

    # Timeout retries bounded times and raises LLMTimeoutError
    with patch("app.llm.gemini_provider.time.sleep"):
        mock_client.models.generate_content.side_effect = TimeoutError("timed out")
        with pytest.raises(LLMTimeoutError):
            provider.generate_structured(system_instruction="sys", user_message="user")
        assert mock_client.models.generate_content.call_count >= 2


def test_groq_provider_structured_output_malformed_json_and_errors() -> None:
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content='{"status": "answered", "answer": "3/4 + 1/2 = 5/4 [S1].", "citation_ids": ["S1"]}'
                )
            )
        ],
        usage=SimpleNamespace(prompt_tokens=60, completion_tokens=15, total_tokens=75),
    )

    provider = GroqLLMProvider(
        settings=_settings(LLM_PROVIDER="groq", GROQ_API_KEY="gsk_test"),
        client=mock_client,
    )
    toks, src = provider.count_input_tokens(system_instruction="sys rules", user_message="user question")
    assert toks >= 1 and src == "conservative_char_word_estimate"

    res = provider.generate_structured(system_instruction="sys", user_message="user")
    assert res.provider == "groq"
    assert res.parsed.status == "answered"
    assert res.usage.input_tokens == 60 and res.usage.output_tokens == 15

    # Malformed JSON triggers LLMInvalidOutputError
    mock_client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="not json at all"))],
        usage=None,
    )
    with pytest.raises(LLMInvalidOutputError):
        provider.generate_structured(system_instruction="sys", user_message="user")

    # Rate limit error retries then raises LLMRateLimitError (no fallback to Gemini)
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(429, request=req)
    with patch("app.llm.groq_provider.time.sleep"):
        mock_client.chat.completions.create.side_effect = groq.RateLimitError(
            "rate limit", response=resp, body=None
        )
        with pytest.raises(LLMRateLimitError):
            provider.generate_structured(system_instruction="sys", user_message="user")

    # Auth error raises LLMAuthenticationError without retrying
    auth_resp = httpx.Response(401, request=req)
    mock_client.chat.completions.create.side_effect = groq.AuthenticationError(
        "invalid key", response=auth_resp, body=None
    )
    mock_client.chat.completions.create.reset_mock()
    with pytest.raises(LLMAuthenticationError) as exc_auth:
        provider.generate_structured(system_instruction="sys", user_message="user")
    assert mock_client.chat.completions.create.call_count == 1
    assert exc_auth.value.retry_count == 0


def test_sdk_retry_multiplication_disabled_and_native_gemini_count_args() -> None:
    with patch("app.llm.gemini_provider.genai.Client") as mock_genai_client:
        mock_instance = MagicMock()
        mock_instance.models.count_tokens.return_value = SimpleNamespace(total_tokens=25)
        mock_genai_client.return_value = mock_instance

        provider = GeminiLLMProvider(settings=_settings(GEMINI_API_KEY="fake-gem-key"))
        provider.count_input_tokens(system_instruction="sys rule", user_message="student question")

        _, kwargs = mock_genai_client.call_args
        http_opts = kwargs["http_options"]
        assert http_opts.retry_options is not None
        assert http_opts.retry_options.attempts == 1  # No hidden SDK tenacity retries

        # count_tokens receives both system_instruction and user_message directly without CountTokensConfig ValueError
        ct_kwargs = mock_instance.models.count_tokens.call_args.kwargs
        assert ct_kwargs["contents"] == ["sys rule", "student question"]

    with patch("app.llm.groq_provider.Groq") as mock_groq_cls:
        groq_prov = GroqLLMProvider(settings=_settings(LLM_PROVIDER="groq", GROQ_API_KEY="gsk_test"))
        groq_prov._get_client()
        assert mock_groq_cls.call_args.kwargs["max_retries"] == 0
