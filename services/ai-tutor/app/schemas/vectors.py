"""Pydantic schemas for vector payloads, collection status, and vector store results."""

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.knowledge import GradeId, KnowledgeChunk


class VectorRecordMetadata(KnowledgeChunk):
    """Full Qdrant point payload preserving Phase 2 chunk fields plus embedding provenance."""

    model_config = ConfigDict(extra="ignore")

    embedding_provider: str = Field(..., min_length=1)
    embedding_model: str = Field(..., min_length=1)
    embedding_dimension: int = Field(..., ge=128, le=3072)
    indexed_at: str = Field(..., min_length=1)
    document_version: int = Field(default=1, ge=1)
    is_active: bool = Field(default=True)
    ingestion_attempt_id: str | None = None


class CollectionStatusInfo(BaseModel):
    """Inspection status for a single grade-specific Qdrant collection."""

    grade: GradeId
    collection_name: str
    exists: bool
    compatible: bool
    vector_dimension: int | None = None
    distance: str | None = None
    points_count: int = Field(default=0, ge=0)
    issues: list[str] = Field(default_factory=list)


class CollectionInitReport(BaseModel):
    """Idempotent initialization summary across all 12 grade collections."""

    created: list[str] = Field(default_factory=list)
    existing_valid: list[str] = Field(default_factory=list)
    incompatible: list[CollectionStatusInfo] = Field(default_factory=list)
    total_collections: int = 12
    all_valid: bool = False


class VectorUpsertResult(BaseModel):
    """Summary of a grade-scoped vector upsert operation."""

    grade: GradeId
    collection_name: str
    upserted_count: int = Field(..., ge=0)
    skipped_duplicates: int = Field(default=0, ge=0)
    point_ids: list[str] = Field(default_factory=list)


class VectorSearchHit(BaseModel):
    """Single validated search result returned from a grade-scoped Qdrant query."""

    point_id: str
    score: float
    metadata: VectorRecordMetadata


class VectorSearchResult(BaseModel):
    """Validated results of a strict grade-scoped vector search."""

    grade: GradeId
    collection_name: str
    hits: list[VectorSearchHit] = Field(default_factory=list)

