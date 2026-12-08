"""Pydantic schemas for Phase 4 knowledge management, document registry, and ingestion workflows."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.knowledge import DatasetTier, DocumentMetadataInput, GradeId

IngestionStatus = Literal[
    "pending",
    "processing",
    "completed",
    "failed",
    "updating",
    "deleting",
]

DuplicateDecisionStatus = Literal[
    "new",
    "unchanged_duplicate",
    "content_changed_requires_update",
    "config_changed_requires_update",
    "grade_isolated_copy",
]


class PageLessonMapping(BaseModel):
    """Explicit chapter/lesson/topic override for a contiguous range of pages or sections."""

    model_config = ConfigDict(extra="forbid")

    start_page: int = Field(..., ge=1)
    end_page: int = Field(..., ge=1)
    chapter: str | None = Field(default=None, min_length=1, max_length=200)
    lesson: str | None = Field(default=None, min_length=1, max_length=200)
    topic: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_range(self) -> "PageLessonMapping":
        if self.end_page < self.start_page:
            raise ValueError("end_page must be greater than or equal to start_page.")
        if self.chapter is None and self.lesson is None and self.topic is None:
            raise ValueError(
                "At least one of chapter, lesson, or topic must be provided in a page override."
            )
        return self


class DocumentManifestInput(BaseModel):
    """Manifest describing a curriculum document and optional per-page lesson overrides."""

    model_config = ConfigDict(extra="forbid")

    file_path: str | None = Field(default=None, min_length=1)
    metadata: DocumentMetadataInput
    page_overrides: list[PageLessonMapping] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_non_overlapping_overrides(self) -> "DocumentManifestInput":
        covered_pages: set[int] = set()
        for entry in self.page_overrides:
            span = set(range(entry.start_page, entry.end_page + 1))
            overlap = covered_pages & span
            if overlap:
                raise ValueError(
                    f"Overlapping page_overrides detected for page(s): {sorted(overlap)}."
                )
            covered_pages.update(span)
        return self


class DocumentRegistryRecord(BaseModel):
    """Persistent registry entry tracked per (grade, document_id)."""

    document_id: str
    document_title: str
    source_filename: str
    file_hash: str
    grade: GradeId
    subject: str
    chapter: str
    lesson: str
    topic: str
    dataset_tier: DatasetTier = "production"
    dataset_tier_verified: bool = True
    document_version: int = Field(default=1, ge=1)
    embedding_provider: str
    embedding_model: str
    embedding_dimension: int = Field(..., ge=128, le=3072)
    processing_configuration: dict[str, object] = Field(default_factory=dict)
    total_pages: int = Field(default=0, ge=0)
    total_chunks: int = Field(default=0, ge=0)
    indexed_vectors: int = Field(default=0, ge=0)
    ingestion_status: IngestionStatus
    created_at: str
    updated_at: str
    error_summary: str | None = None
    pending_cleanup_version: int | None = None


class IngestionAttemptRecord(BaseModel):
    """Audit record for an in-flight or failed ingestion/replacement attempt."""

    attempt_id: str
    grade: GradeId
    document_id: str
    document_version: int = Field(..., ge=1)
    status: str
    point_ids: list[str] = Field(default_factory=list)
    error_summary: str | None = None
    created_at: str
    updated_at: str


class DuplicateCheckResult(BaseModel):
    """Result of duplicate and configuration-change analysis prior to embedding/upsert."""

    status: DuplicateDecisionStatus
    existing_record: DocumentRegistryRecord | None = None
    other_grade_matches: list[GradeId] = Field(default_factory=list)
    changed_reasons: list[str] = Field(default_factory=list)
    message: str


class DryRunReport(BaseModel):
    """Zero-external-API preview of extraction, cleaning, chunking, and duplicate status."""

    dry_run: bool = True
    action: Literal["create", "skip_duplicate", "replace_required", "replace"]
    duplicate_status: DuplicateDecisionStatus
    file_path: str
    file_hash: str
    file_size_bytes: int = Field(..., ge=1)
    document_id: str
    grade: GradeId
    subject: str
    dataset_tier: DatasetTier = "production"
    collection_name: str
    total_pages: int = Field(..., ge=1)
    pages_with_text: int = Field(..., ge=1)
    total_chunks: int = Field(..., ge=1)
    chunk_token_estimate_min: int = Field(..., ge=1)
    chunk_token_estimate_max: int = Field(..., ge=1)
    chunk_token_estimate_avg: float = Field(..., ge=1.0)
    token_count_source: Literal["local_hf_tokenizer_estimate"] = "local_hf_tokenizer_estimate"
    gemini_native_token_counts_called: bool = False
    gemini_embedding_api_called: bool = False
    registry_modified: bool = False
    vector_store_modified: bool = False
    embedding_provider: str
    embedding_model: str
    embedding_dimension: int
    existing_document_version: int | None = None
    planned_document_version: int = Field(..., ge=1)
    warnings: list[str] = Field(default_factory=list)
    sample_chunk_metadata: list[dict[str, object]] = Field(default_factory=list)
    prepared_filter_summary: dict[str, object] | None = None


class DocumentDeleteResult(BaseModel):
    """Summary of an explicit grade-scoped document deletion."""

    success: bool
    document_id: str
    grade: GradeId
    collection_name: str
    deleted_vectors_expected: int = Field(default=0, ge=0)
    collection_points_before: int = Field(default=0, ge=0)
    collection_points_after: int = Field(default=0, ge=0)
    registry_record_removed: bool = False
    message: str
