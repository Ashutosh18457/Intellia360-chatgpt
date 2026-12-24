"""Tests for Pydantic Settings defaults and validation rules."""

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_default_architecture_settings() -> None:
    settings = Settings(_env_file=None)

    assert settings.APP_NAME == "Intellia AI Tutor"
    assert settings.APP_VERSION == "0.1.0"
    assert settings.APP_PORT == 8000
    assert settings.EMBEDDING_PROVIDER == "gemini"
    assert settings.GEMINI_EMBEDDING_MODEL == "gemini-embedding-001"
    assert settings.EMBEDDING_DIMENSION == 768
    assert settings.EMBEDDING_BATCH_SIZE == 32
    assert settings.GEMINI_EMBEDDING_MAX_INPUT_TOKENS == 2048
    assert settings.QDRANT_MODE == "local"
    assert settings.QDRANT_LOCAL_PATH == "./data/qdrant"
    assert settings.DOCUMENT_REGISTRY_PATH == "./data/registry/documents.db"
    assert settings.TOKENIZER_MODEL == "sentence-transformers/all-MiniLM-L6-v2"
    assert settings.CHUNK_SIZE == 200
    assert settings.CHUNK_OVERLAP == 40
    assert settings.CONVERSATION_MAX_PAIRS == 3
    assert settings.RETRIEVAL_CANDIDATE_K == 20
    assert settings.RETRIEVAL_TOP_K == 5
    assert settings.RETRIEVAL_MIN_SCORE == 0.65
    assert settings.RETRIEVAL_MAX_CONTEXT_TOKENS == 2000
    assert settings.RETRIEVAL_MAX_QUERY_CHARS == 2000
    assert settings.RETRIEVAL_MAX_QUERY_TOKENS == 512
    assert settings.LLM_PROVIDER == "gemini"
    assert settings.GEMINI_LLM_MODEL == "gemini-3.5-flash-lite"
    assert settings.GROQ_LLM_MODEL == "llama-3.1-8b-instant"
    assert settings.LLM_TEMPERATURE == 0.2
    assert settings.LLM_MAX_OUTPUT_TOKENS == 1024
    assert settings.LLM_TIMEOUT_SECONDS == 30.0
    assert settings.LLM_MAX_RETRIES == 2
    assert settings.LLM_MAX_CORRECTIVE_ATTEMPTS == 1
    assert settings.AI_SERVICE_SHARED_SECRET is None
    assert settings.GEMINI_API_KEY is None
    assert settings.GROQ_API_KEY is None
    assert settings.QDRANT_API_KEY is None


def test_environment_variable_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("APP_PORT", "8123")
    monkeypatch.setenv("CHUNK_SIZE", "180")
    monkeypatch.setenv("CHUNK_OVERLAP", "30")
    monkeypatch.setenv("CONVERSATION_MAX_PAIRS", "3")
    monkeypatch.setenv("AI_SERVICE_SHARED_SECRET", "super-secret-value-for-test")

    settings = Settings(_env_file=None)

    assert settings.APP_ENV == "staging"
    assert settings.APP_PORT == 8123
    assert settings.CHUNK_SIZE == 180
    assert settings.CHUNK_OVERLAP == 30
    assert settings.AI_SERVICE_SHARED_SECRET is not None
    assert "super-secret-value-for-test" not in repr(settings.AI_SERVICE_SHARED_SECRET)


def test_rejects_overlap_greater_or_equal_chunk_size() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, CHUNK_SIZE=200, CHUNK_OVERLAP=200)


def test_rejects_chunk_size_above_embedding_limit() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, CHUNK_SIZE=300, CHUNK_OVERLAP=40)


def test_rejects_invalid_port() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, APP_PORT=70000)


def test_rejects_embedding_model_for_gemini_llm_generation() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, GEMINI_LLM_MODEL="gemini-embedding-001")
