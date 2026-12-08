"""Pydantic schemas for Phase 6 curriculum-grounded answer generation and validation."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.llm import LLMProviderName, TokenCountSource
from app.schemas.retrieval import RetrievalStatus, SourceCitation, _REQUEST_ID_RE, _clean_optional_filter, _SUBJECT_FILTER_RE

GenerationStatus = Literal[
    "success",
    "insufficient_context",
    "knowledge_base_empty",
    "safety_refusal",
    "conversational_response",
    "invalid_query",
    "retrieval_error",
    "provider_not_configured",
    "generation_error",
    "invalid_model_output",
    "grounding_failed",
    "request_timeout",
    "service_overloaded",
]


class ConversationHistoryTurn(BaseModel):
    """Single validated conversational turn passed as untrusted context."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=1000)

    @field_validator("content")
    @classmethod
    def validate_turn_content(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("conversation_history content must not contain null bytes.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("conversation_history content must not be empty.")
        return cleaned


class GenerationRequest(BaseModel):
    """Strict student answer generation request without insecure caller overrides."""

    model_config = ConfigDict(extra="forbid")

    question: str
    verified_selected_grade: int
    subject: str | None = None
    chapter: str | None = None
    lesson: str | None = None
    topic: str | None = None
    request_id: str | None = None
    conversation_history: list[ConversationHistoryTurn] = Field(
        default_factory=list,
        max_length=6,
    )

    @field_validator("verified_selected_grade", mode="before")
    @classmethod
    def validate_strict_grade_int(cls, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(
                "verified_selected_grade must be an integer from 1 through 12."
            )
        if value < 1 or value > 12:
            raise ValueError(
                "verified_selected_grade must be between 1 and 12 inclusive."
            )
        return value

    @field_validator("question")
    @classmethod
    def validate_question_non_empty(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("question must not be empty or whitespace-only.")
        if "\x00" in value:
            raise ValueError("question must not contain null bytes.")
        return value

    @field_validator("subject")
    @classmethod
    def validate_subject(cls, value: str | None) -> str | None:
        cleaned = _clean_optional_filter(value, "subject")
        if cleaned is None:
            return None
        lowered = cleaned.lower()
        if not _SUBJECT_FILTER_RE.match(lowered):
            raise ValueError("subject filter must be a lowercase identifier.")
        return lowered

    @field_validator("chapter", "lesson", "topic")
    @classmethod
    def validate_optional_label(cls, value: str | None, info) -> str | None:
        return _clean_optional_filter(value, info.field_name)

    @field_validator("request_id")
    @classmethod
    def validate_request_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned or not _REQUEST_ID_RE.match(cleaned):
            raise ValueError("request_id must match ^[A-Za-z0-9._:-]{1,128}$.")
        return cleaned

    @model_validator(mode="after")
    def validate_alternating_history(self) -> "GenerationRequest":
        history = self.conversation_history
        if not history:
            return self
        if len(history) % 2 != 0:
            raise ValueError(
                "conversation_history must contain complete alternating user/assistant pairs."
            )
        total_chars = 0
        for idx, turn in enumerate(history):
            expected_role = "user" if idx % 2 == 0 else "assistant"
            if turn.role != expected_role:
                raise ValueError(
                    "conversation_history must start with 'user' and alternate strictly with 'assistant'."
                )
            total_chars += len(turn.content)
        if total_chars > 4000:
            raise ValueError(
                "Total conversation_history character count exceeds maximum bound (4000)."
            )
        return self


class BuiltPrompt(BaseModel):
    """Separated system instructions vs delimited user payload for LLM generation."""

    prompt_version: str
    system_instruction: str
    user_message: str
    allowed_citation_ids: list[str] = Field(default_factory=list)
    nonce: str


class AnswerValidationResult(BaseModel):
    """Deterministic validation outcome for structured LLM responses."""

    valid: bool
    normalized_status: Literal["answered", "insufficient_context", "refused"] | None = None
    normalized_answer: str = ""
    validated_citation_ids: list[str] = Field(default_factory=list)
    failure_code: str | None = None
    issues: list[str] = Field(default_factory=list)


class GroundingCheckResult(BaseModel):
    """Deterministic citation-alignment, mathematical-consistency, and metadata/topic checks."""

    grounded: bool
    citation_alignment_ok: bool
    math_consistency_ok: bool
    addresses_question_ok: bool
    unsupported_reference_ok: bool
    metadata_reference_ok: bool = True
    topic_overlap_ok: bool = True
    failure_code: str | None = None
    issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class GenerationResponse(BaseModel):
    """Complete application-controlled Phase 6 response separating trusted data from raw LLM internals."""

    request_id: str
    status: GenerationStatus
    verified_grade: int = Field(..., ge=1, le=12)
    answer: str = ""
    citations: list[SourceCitation] = Field(default_factory=list)
    retrieval_status: RetrievalStatus
    provider: LLMProviderName | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    token_count_source: TokenCountSource = "not_applicable"
    retrieval_latency_ms: float = Field(default=0.0, ge=0.0)
    generation_latency_ms: float = Field(default=0.0, ge=0.0)
    validation_latency_ms: float = Field(default=0.0, ge=0.0)
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    api_attempts: int = Field(default=0, ge=0)
    network_retries: int = Field(default=0, ge=0)
    corrective_attempts: int = Field(default=0, ge=0)
    warnings: list[str] = Field(default_factory=list)
    error_code: str | None = None
