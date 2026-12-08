"""Provider-independent schemas for Phase 6 LLM generation, structured responses, and token budgets."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

LLMProviderName = Literal["gemini", "groq"]
StructuredAnswerStatus = Literal["answered", "insufficient_context", "refused"]
TokenCountSource = Literal[
    "gemini_native",
    "groq_tokenizer_or_estimate",
    "conservative_char_word_estimate",
    "not_applicable",
]


class StructuredLLMOutput(BaseModel):
    """Strict structured JSON schema requested from every configured LLM provider."""

    model_config = ConfigDict(extra="forbid")

    status: StructuredAnswerStatus
    answer: str = Field(..., min_length=1, max_length=12000)
    citation_ids: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("answer")
    @classmethod
    def validate_answer_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("answer must not be empty.")
        return cleaned

    @field_validator("citation_ids")
    @classmethod
    def normalize_citation_ids(cls, values: list[str]) -> list[str]:
        seen: list[str] = []
        for raw in values:
            cleaned = raw.strip()
            if cleaned and cleaned not in seen:
                seen.append(cleaned)
        return seen


class LLMTokenUsage(BaseModel):
    """Normalized token usage metrics returned when supplied by the upstream provider."""

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class LLMProviderResponse(BaseModel):
    """Normalized output from GeminiLLMProvider or GroqLLMProvider."""

    provider: LLMProviderName
    model: str
    raw_text: str
    parsed: StructuredLLMOutput
    usage: LLMTokenUsage = Field(default_factory=LLMTokenUsage)
    token_count_source: TokenCountSource
    provider_latency_ms: float = Field(default=0.0, ge=0.0)
    retry_count: int = Field(default=0, ge=0)


class TokenBudgetCheckResult(BaseModel):
    """Result of fitting prompt instructions, metadata, question, and context into provider budget."""

    fits: bool
    estimated_input_tokens: int = Field(..., ge=0)
    token_count_source: TokenCountSource
    max_input_tokens: int = Field(..., ge=1)
    reserved_output_tokens: int = Field(..., ge=1)
    schema_overhead_tokens: int = Field(..., ge=0)
    warnings: list[str] = Field(default_factory=list)
