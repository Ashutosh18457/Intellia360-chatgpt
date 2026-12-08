"""Environment-based configuration using Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.schemas.knowledge import DatasetTier

_SERVICE_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables or a local .env file."""

    model_config = SettingsConfigDict(
        env_file=str(_SERVICE_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # Application & server
    APP_NAME: str = Field(default="Intellia AI Tutor", min_length=1)
    APP_VERSION: str = Field(default="0.1.0", min_length=1)
    APP_ENV: Literal["development", "staging", "production", "test"] = "development"
    APP_HOST: str = Field(default="127.0.0.1", min_length=1)
    APP_PORT: int = Field(default=8000, ge=1, le=65535)
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # Internal service-to-service HMAC-SHA256 authentication
    AI_SERVICE_SHARED_SECRET: SecretStr | None = None
    AI_SERVICE_SHARED_SECRET_PREVIOUS: SecretStr | None = None
    AI_SERVICE_SHARED_SECRET_MIN_LENGTH: int = Field(default=32, ge=16, le=256)
    INTERNAL_AUTH_MAX_AGE_SECONDS: int = Field(default=300, ge=1, le=3600)
    INTERNAL_AUTH_CLOCK_SKEW_SECONDS: int = Field(default=30, ge=0, le=300)
    AI_SERVICE_NONCE_MAX_ENTRIES: int = Field(default=10_000, ge=10, le=1_000_000)
    MAX_INTERNAL_REQUEST_BYTES: int = Field(default=32_768, ge=1024, le=1_048_576)

    # Interactive Tutor API runtime bounds & dataset environment policy (Phase 7.2)
    AI_TUTOR_REQUEST_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0.0, le=120.0)
    AI_TUTOR_EMBEDDING_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0.0, le=60.0)
    AI_TUTOR_GENERATION_TIMEOUT_SECONDS: float = Field(default=18.0, gt=0.0, le=90.0)
    AI_TUTOR_MAX_CONCURRENT_REQUESTS: int = Field(default=4, ge=1, le=64)
    AI_TUTOR_MAX_QUEUED_REQUESTS: int = Field(default=4, ge=0, le=64)
    ALLOW_NON_PRODUCTION_DATASETS: bool | None = Field(default=None)

    # Phase 6 LLM configuration (provider-independent; explicit selection, no auto fallback)
    LLM_PROVIDER: Literal["gemini", "groq"] = "gemini"
    GEMINI_LLM_MODEL: str = Field(default="gemini-3.5-flash-lite", min_length=1)
    GROQ_API_KEY: SecretStr | None = None
    GROQ_LLM_MODEL: str = Field(default="llama-3.1-8b-instant", min_length=1)
    GROQ_MODEL: str = Field(default="llama-3.1-8b-instant", min_length=1)
    LLM_TEMPERATURE: float = Field(default=0.2, ge=0.0, le=1.0)
    LLM_MAX_OUTPUT_TOKENS: int = Field(default=1024, ge=64, le=8192)
    LLM_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0.0, le=120.0)
    LLM_MAX_RETRIES: int = Field(default=2, ge=0, le=5)
    LLM_MAX_INPUT_TOKENS: int = Field(default=8192, ge=512, le=1048576)
    LLM_MAX_RESPONSE_CHARS: int = Field(default=8000, ge=256, le=32000)
    LLM_MAX_CORRECTIVE_ATTEMPTS: int = Field(default=1, ge=0, le=1)

    # Embedding provider configuration (Phase 3: Gemini Embedding API)
    EMBEDDING_PROVIDER: Literal["gemini"] = "gemini"
    GEMINI_API_KEY: SecretStr | None = None
    GEMINI_EMBEDDING_MODEL: str = Field(default="gemini-embedding-001", min_length=1)
    EMBEDDING_DIMENSION: int = Field(default=768, ge=128, le=3072)
    EMBEDDING_BATCH_SIZE: int = Field(default=32, ge=1, le=100)
    EMBEDDING_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0.0, le=120.0)
    EMBEDDING_MAX_RETRIES: int = Field(default=2, ge=0, le=5)
    GEMINI_EMBEDDING_MAX_INPUT_TOKENS: int = Field(default=2048, ge=1, le=8192)

    # Qdrant vector database configuration (local persistent mode for dev; server mode for AWS)
    QDRANT_MODE: Literal["local", "server"] = "local"
    QDRANT_LOCAL_PATH: str = Field(default="./data/qdrant", min_length=1)
    QDRANT_URL: str = Field(default="http://127.0.0.1:6333", min_length=1)
    QDRANT_API_KEY: SecretStr | None = None
    QDRANT_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0.0, le=120.0)

    # Phase 4 persistent local SQLite document registry (replaceable with PostgreSQL/MongoDB)
    DOCUMENT_REGISTRY_PATH: str = Field(
        default="./data/registry/documents.db",
        min_length=1,
    )

    # Phase 2 tokenizer-aware chunking defaults (200 tokens <= 2048 Gemini input limit)
    TOKENIZER_MODEL: str = Field(
        default="sentence-transformers/all-MiniLM-L6-v2",
        min_length=1,
    )
    TOKENIZER_REVISION: str = Field(
        default="1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
        min_length=7,
    )
    MODEL_MAX_SEQUENCE_LENGTH: int = Field(default=256, ge=16, le=512)
    CHUNK_SIZE: int = Field(default=200, ge=1, le=256)
    CHUNK_OVERLAP: int = Field(default=40, ge=0, le=255)
    MAX_DOCUMENT_SIZE_BYTES: int = Field(
        default=10 * 1024 * 1024,
        ge=1024,
        le=100 * 1024 * 1024,
    )
    CONVERSATION_MAX_PAIRS: int = Field(default=3, ge=0, le=20)

    # Phase 5 grade-isolated retrieval defaults (uncalibrated provisional values)
    RETRIEVAL_CANDIDATE_K: int = Field(default=20, ge=1, le=100)
    RETRIEVAL_TOP_K: int = Field(default=5, ge=1, le=20)
    RETRIEVAL_MIN_SCORE: float = Field(default=0.65, ge=0.0, le=1.0)
    RETRIEVAL_MAX_CONTEXT_TOKENS: int = Field(default=2000, ge=100, le=32000)
    RETRIEVAL_MAX_QUERY_CHARS: int = Field(default=2000, ge=10, le=10000)
    RETRIEVAL_MAX_QUERY_TOKENS: int = Field(default=512, ge=16, le=2048)

    @model_validator(mode="after")
    def validate_chunking_and_retrieval_bounds(self) -> "Settings":
        """Ensure chunking and retrieval bounds are consistent and within model limits."""
        if self.CHUNK_SIZE > self.MODEL_MAX_SEQUENCE_LENGTH:
            raise ValueError(
                "CHUNK_SIZE must not exceed MODEL_MAX_SEQUENCE_LENGTH."
            )
        if self.CHUNK_OVERLAP >= self.CHUNK_SIZE:
            raise ValueError("CHUNK_OVERLAP must be strictly less than CHUNK_SIZE.")
        if self.RETRIEVAL_TOP_K > self.RETRIEVAL_CANDIDATE_K:
            raise ValueError(
                "RETRIEVAL_TOP_K must not exceed RETRIEVAL_CANDIDATE_K."
            )
        if self.RETRIEVAL_MAX_QUERY_TOKENS > self.GEMINI_EMBEDDING_MAX_INPUT_TOKENS:
            raise ValueError(
                "RETRIEVAL_MAX_QUERY_TOKENS must not exceed GEMINI_EMBEDDING_MAX_INPUT_TOKENS."
            )
        if self.GEMINI_LLM_MODEL.strip() == self.GEMINI_EMBEDDING_MODEL.strip() or "embedding" in self.GEMINI_LLM_MODEL.lower():
            raise ValueError(
                "GEMINI_LLM_MODEL must be a text generation model, not an embedding model."
            )
        # Keep legacy GROQ_MODEL synchronized if overridden when GROQ_LLM_MODEL retains default.
        if self.GROQ_LLM_MODEL == "llama-3.1-8b-instant" and self.GROQ_MODEL != "llama-3.1-8b-instant":
            self.GROQ_LLM_MODEL = self.GROQ_MODEL
        if self.APP_ENV == "production" and self.ALLOW_NON_PRODUCTION_DATASETS is True:
            raise ValueError(
                "ALLOW_NON_PRODUCTION_DATASETS cannot be enabled when APP_ENV='production'."
            )
        return self

    @property
    def allow_non_production_datasets_effective(self) -> bool:
        """Whether non-production curriculum datasets (`development`, `test`) are permitted."""
        if self.APP_ENV == "production":
            return False
        if self.ALLOW_NON_PRODUCTION_DATASETS is not None:
            return bool(self.ALLOW_NON_PRODUCTION_DATASETS)
        return self.APP_ENV in ("development", "test")

    @property
    def require_verified_production_dataset_tier(self) -> bool:
        """Whether `production` dataset rows must also carry explicit verification (`dataset_tier_verified=1`)."""
        return not self.allow_non_production_datasets_effective

    def allowed_dataset_tiers(self) -> tuple[DatasetTier, ...]:
        """Return positive allowlist of permitted dataset_tier values for the active APP_ENV."""
        if self.APP_ENV == "production":
            return ("production",)
        if self.allow_non_production_datasets_effective:
            return ("production", "development", "test")
        return ("production",)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
