"""Structured exceptions and output report models for Phase 4 ingestion."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.ingestion import IngestionStatus
from app.schemas.knowledge import DatasetTier, GradeId


class IngestionError(Exception):
    """Structured fail-closed error raised during document ingestion or deletion."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: list[dict[str, Any]] | None = None,
        rollback_performed: bool = False,
        rollback_details: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or []
        self.rollback_performed = rollback_performed
        self.rollback_details = rollback_details


class IngestionReport(BaseModel):
    """Comprehensive completion report for a document ingestion or replacement run."""

    success: bool
    action: Literal["ingested", "replaced", "skipped_duplicate", "failed", "deleted"]
    document_id: str
    document_title: str
    grade: GradeId
    subject: str
    dataset_tier: DatasetTier = "production"
    collection_name: str
    file_hash: str
    document_version: int = Field(..., ge=1)
    embedding_provider: str
    embedding_model: str
    embedding_dimension: int = Field(..., ge=128, le=3072)
    total_pages: int = Field(..., ge=0)
    total_chunks: int = Field(..., ge=0)
    embedded_vectors: int = Field(..., ge=0)
    indexed_vectors: int = Field(..., ge=0)
    skipped_duplicates: int = Field(default=0, ge=0)
    token_count_source: Literal[
        "gemini_native",
        "provider_count_tokens",
        "local_hf_tokenizer_estimate",
    ]
    gemini_native_token_counts_checked: bool = False
    processing_duration_ms: float = Field(..., ge=0.0)
    rollback_performed: bool = False
    rollback_details: str | None = None
    registry_status: IngestionStatus | None = None
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    other_grade_matches: list[GradeId] = Field(default_factory=list)
    changed_reasons: list[str] = Field(default_factory=list)
    prepared_filter_summary: dict[str, Any] | None = None
