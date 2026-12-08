"""Strict Pydantic schemas for curriculum metadata, extracted pages, and knowledge chunks."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

GradeId = Literal[
    "grade1",
    "grade2",
    "grade3",
    "grade4",
    "grade5",
    "grade6",
    "grade7",
    "grade8",
    "grade9",
    "grade10",
    "grade11",
    "grade12",
]

VALID_GRADES: tuple[GradeId, ...] = (
    "grade1",
    "grade2",
    "grade3",
    "grade4",
    "grade5",
    "grade6",
    "grade7",
    "grade8",
    "grade9",
    "grade10",
    "grade11",
    "grade12",
)

DocumentFormat = Literal["pdf", "txt", "md"]

_DOCUMENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SUBJECT_RE = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")


def _require_non_empty_text(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty.")
    return cleaned


ContentAudience = Literal["student", "teacher_note", "mixed"]
DatasetTier = Literal["development", "test", "production"]


class DocumentMetadataInput(BaseModel):
    """Explicit curriculum metadata required for every ingested educational document."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(..., max_length=128)
    document_title: str = Field(..., max_length=256)
    grade: GradeId
    subject: str = Field(default="math", max_length=64)
    chapter: str = Field(..., max_length=200)
    lesson: str = Field(..., max_length=200)
    topic: str = Field(..., max_length=200)
    dataset_tier: DatasetTier = "production"

    @field_validator("document_id")
    @classmethod
    def validate_document_id(cls, value: str) -> str:
        cleaned = _require_non_empty_text(value, "document_id")
        if not _DOCUMENT_ID_RE.match(cleaned):
            raise ValueError(
                "document_id must start with an alphanumeric character and contain only letters, digits, '.', '_', or '-'."
            )
        return cleaned

    @field_validator("document_title", "chapter", "lesson", "topic")
    @classmethod
    def validate_label_fields(cls, value: str, info) -> str:
        return _require_non_empty_text(value, info.field_name)

    @field_validator("subject")
    @classmethod
    def validate_subject(cls, value: str) -> str:
        cleaned = _require_non_empty_text(value, "subject").lower()
        if not _SUBJECT_RE.match(cleaned):
            raise ValueError(
                "subject must be a lowercase identifier (e.g. 'math', 'science')."
            )
        return cleaned


# ContentAudience and DatasetTier defined above DocumentMetadataInput


class ExtractedPage(BaseModel):
    """Single extracted PDF page or logical TXT/Markdown/lesson section."""

    page_number: int = Field(..., ge=1)
    raw_text: str
    cleaned_text: str = ""
    source_label: str = Field(..., min_length=1)
    lesson_number: int | None = Field(default=None, ge=1)
    lesson_title: str | None = None
    topic: str | None = None
    page_range: str | None = None
    section_audience: ContentAudience = "student"


class ExtractedDocument(BaseModel):
    """Result of document extraction prior to cleaning/chunking."""

    metadata: DocumentMetadataInput
    format: DocumentFormat
    file_name: str
    file_size_bytes: int = Field(..., ge=1)
    total_pages: int = Field(..., ge=1)
    pages_with_text: int = Field(..., ge=1)
    pages: list[ExtractedPage]
    warnings: list[str] = Field(default_factory=list)


class KnowledgeChunk(BaseModel):
    """Structured, grade-isolated knowledge chunk ready for future embedding."""

    document_id: str
    document_title: str
    grade: GradeId
    subject: str
    chapter: str
    lesson: str
    topic: str
    page_number: int = Field(..., ge=1)
    chunk_id: str = Field(..., min_length=1)
    chunk_index: int = Field(..., ge=0)
    content_hash: str = Field(..., min_length=64, max_length=64)
    token_count: int = Field(..., ge=1, le=256)
    text: str = Field(..., min_length=1)
    lesson_number: int | None = Field(default=None, ge=1)
    page_range: str | None = None
    source_filename: str | None = None
    source_file_hash: str | None = None
    content_audience: ContentAudience = "student"
    dataset_tier: DatasetTier = "production"


class ProcessingSummary(BaseModel):
    """Summary statistics produced by the document-processing pipeline."""

    document_id: str
    document_title: str
    grade: GradeId
    subject: str
    total_pages: int = Field(..., ge=0)
    pages_containing_text: int = Field(..., ge=0)
    extracted_character_count: int = Field(..., ge=0)
    total_chunks: int = Field(..., ge=0)
    min_chunk_token_count: int = Field(..., ge=0)
    max_chunk_token_count: int = Field(..., ge=0)
    average_chunk_token_count: float = Field(..., ge=0.0)
    processing_duration_ms: float = Field(..., ge=0.0)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class DocumentProcessingResult(BaseModel):
    """Complete output of the Phase 2 document-processing pipeline."""

    success: bool
    metadata: DocumentMetadataInput
    summary: ProcessingSummary
    chunks: list[KnowledgeChunk] = Field(default_factory=list)
