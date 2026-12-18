"""Pydantic schemas for Phase 5 grade-isolated retrieval requests, chunks, context, and citations."""

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.knowledge import GradeId, VALID_GRADES

RetrievalStatus = Literal[
    "success",
    "insufficient_context",
    "knowledge_base_empty",
    "invalid_query",
    "embedding_error",
    "retrieval_error",
    "registry_unavailable",
]

_SUBJECT_FILTER_RE = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def grade_int_to_grade_id(grade: int) -> GradeId:
    """Convert canonical integer grade (1..12) to GradeId ('grade1'..'grade12')."""
    if isinstance(grade, bool) or not isinstance(grade, int) or grade < 1 or grade > 12:
        raise ValueError("verified_selected_grade must be an integer from 1 through 12.")
    candidate = f"grade{grade}"
    if candidate not in VALID_GRADES:
        raise ValueError(f"Invalid grade integer: {grade}")
    return candidate  # type: ignore[return-value]


def grade_id_to_int(grade_id: str) -> int:
    """Convert canonical GradeId ('grade1'..'grade12') to integer (1..12)."""
    if not isinstance(grade_id, str) or grade_id not in VALID_GRADES:
        raise ValueError(f"Invalid grade identifier: {grade_id!r}")
    return int(grade_id.removeprefix("grade"))


def _clean_optional_filter(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty when provided.")
    if any(ord(ch) < 32 and ch not in ("\t",) for ch in cleaned) or "\x00" in cleaned:
        raise ValueError(f"{field_name} contains invalid control characters.")
    if len(cleaned) > 200:
        raise ValueError(f"{field_name} exceeds maximum length of 200 characters.")
    return cleaned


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


def validate_conversation_history_turns(
    history: list[ConversationHistoryTurn],
) -> None:
    """Verify bounded alternating user/assistant pairs without modifying content."""
    if not history:
        return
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


class RetrievalRequest(BaseModel):
    """Strict input contract for grade-isolated curriculum retrieval."""

    model_config = ConfigDict(extra="forbid")

    question: str
    verified_selected_grade: int
    subject: str | None = None
    chapter: str | None = None
    lesson: str | None = None
    topic: str | None = None
    request_id: str | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)
    min_score: float | None = Field(default=None, ge=0.0, le=1.0)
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
    def validate_non_empty_question(cls, value: str) -> str:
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
            raise ValueError(
                "subject filter must be a lowercase identifier (e.g., 'math')."
            )
        return lowered

    @field_validator("chapter", "lesson", "topic")
    @classmethod
    def validate_curriculum_label(cls, value: str | None, info) -> str | None:
        return _clean_optional_filter(value, info.field_name)

    @field_validator("request_id")
    @classmethod
    def validate_request_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned or not _REQUEST_ID_RE.match(cleaned):
            raise ValueError(
                "request_id must match ^[A-Za-z0-9._:-]{1,128}$."
            )
        return cleaned

    @model_validator(mode="after")
    def validate_history(self) -> "RetrievalRequest":
        validate_conversation_history_turns(self.conversation_history)
        return self


class ProcessedQuery(BaseModel):
    """Normalized student query validated against conservative length and token bounds."""

    raw_question: str
    normalized_question: str
    retrieval_query: str = ""
    arithmetic_operations: list[str] = Field(default_factory=list)
    contextualized: bool = False
    context_topic: str | None = None
    clarification_required: bool = False
    clarification_message: str | None = None
    char_count: int = Field(..., ge=1)
    word_count: int = Field(..., ge=1)
    estimated_token_count: int = Field(..., ge=1)
    warnings: list[str] = Field(default_factory=list)


class SourceCitation(BaseModel):
    """Structured source citation tied 1-to-1 to an included context chunk."""

    citation_id: str
    document_id: str
    document_title: str
    document_version: int = Field(..., ge=1)
    grade: int = Field(..., ge=1, le=12)
    subject: str
    chapter: str
    lesson: str
    topic: str
    page_number: int = Field(..., ge=1)
    page_range: str | None = None
    lesson_number: int | None = Field(default=None, ge=1)
    chunk_id: str
    similarity_score: float


class RetrievedChunkRecord(BaseModel):
    """Trusted retrieved chunk record after registry verification and relevance filtering."""

    citation_id: str
    document_id: str
    document_title: str
    document_version: int = Field(..., ge=1)
    grade: int = Field(..., ge=1, le=12)
    subject: str
    chapter: str
    lesson: str
    topic: str
    page_number: int = Field(..., ge=1)
    page_range: str | None = None
    lesson_number: int | None = Field(default=None, ge=1)
    chunk_id: str
    chunk_index: int = Field(..., ge=0)
    content_hash: str
    text: str
    similarity_score: float
    token_count: int = Field(..., ge=0)
    embedding_provider: str
    embedding_model: str
    embedding_dimension: int = Field(..., ge=128, le=3072)


class ContextBuildResult(BaseModel):
    """Structured curriculum context delimited as untrusted reference data for future Phase 6 LLMs."""

    context_text: str
    accepted_chunks: list[RetrievedChunkRecord] = Field(default_factory=list)
    rejected_chunk_ids: list[str] = Field(default_factory=list)
    context_token_estimate: int = Field(default=0, ge=0)
    token_estimate_source: Literal["local_hf_tokenizer_estimate"] = "local_hf_tokenizer_estimate"
    truncated: bool = False
    warnings: list[str] = Field(default_factory=list)


class RetrievalResponse(BaseModel):
    """Complete Phase 5 retrieval output without LLM-generated natural-language answers."""

    request_id: str
    status: RetrievalStatus
    verified_grade: int = Field(..., ge=1, le=12)
    normalized_question: str = ""
    context: str = ""
    citations: list[SourceCitation] = Field(default_factory=list)
    retrieved_chunks: list[RetrievedChunkRecord] = Field(default_factory=list)
    candidate_count: int = Field(default=0, ge=0)
    accepted_chunk_count: int = Field(default=0, ge=0)
    rejected_chunk_count: int = Field(default=0, ge=0)
    similarity_threshold: float = Field(..., ge=0.0, le=1.0)
    context_token_estimate: int = Field(default=0, ge=0)
    embedding_latency_ms: float = Field(default=0.0, ge=0.0)
    search_latency_ms: float = Field(default=0.0, ge=0.0)
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    warnings: list[str] = Field(default_factory=list)
    error_code: str | None = None
    clarification_message: str | None = None
