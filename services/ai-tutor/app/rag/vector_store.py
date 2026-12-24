"""Grade-isolated Qdrant vector store supporting persistent local mode and server mode."""

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import math
from pathlib import Path
import uuid

import numpy as np
from pydantic import ValidationError
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Condition,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchValue,
    PointIdsList,
    PointStruct,
)

from app.config import Settings, get_settings
from app.rag.collections import (
    DEFAULT_COLLECTION_PREFIX,
    initialize_grade_collections,
    inspect_all_collections,
    inspect_collection,
    resolve_collection_name,
    validate_grade,
)
from app.schemas.knowledge import DatasetTier, KnowledgeChunk

_VALID_DATASET_TIERS: tuple[DatasetTier, ...] = ("production", "development", "test")
from app.schemas.vectors import (
    CollectionInitReport,
    CollectionStatusInfo,
    VectorRecordMetadata,
    VectorSearchHit,
    VectorSearchResult,
    VectorUpsertResult,
)

_SERVICE_ROOT = Path(__file__).resolve().parents[2]


class VectorStoreError(Exception):
    """Base error for vector database operations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class GradeIsolationError(VectorStoreError):
    """Raised whenever grade isolation or grade metadata integrity is violated."""


class IncompatibleCollectionError(VectorStoreError):
    """Raised when an existing collection or embedding model/provider is incompatible."""


def resolve_qdrant_local_path(raw_path: str) -> Path:
    """Resolve QDRANT_LOCAL_PATH portably relative to services/ai-tutor when relative."""
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate
    return (_SERVICE_ROOT / candidate).resolve()


def build_qdrant_client(settings: Settings | None = None) -> QdrantClient:
    """Create a persistent local or remote server QdrantClient from Settings."""
    active = settings or get_settings()
    if active.QDRANT_MODE == "local":
        storage_path = resolve_qdrant_local_path(active.QDRANT_LOCAL_PATH)
        storage_path.mkdir(parents=True, exist_ok=True)
        return QdrantClient(path=str(storage_path))

    api_key = (
        active.QDRANT_API_KEY.get_secret_value()
        if active.QDRANT_API_KEY is not None and active.QDRANT_API_KEY.get_secret_value().strip()
        else None
    )
    return QdrantClient(
        url=active.QDRANT_URL,
        api_key=api_key,
        timeout=active.QDRANT_TIMEOUT_SECONDS,
    )


class QdrantVectorStore:
    """Strict grade-isolated vector store backed by 12 separate Qdrant collections."""

    def __init__(
        self,
        *,
        client: QdrantClient | None = None,
        settings: Settings | None = None,
        collection_prefix: str = DEFAULT_COLLECTION_PREFIX,
    ) -> None:
        self.settings = settings or get_settings()
        self._owns_client = client is None
        if client is not None:
            self.client = client
        else:
            try:
                self.client = build_qdrant_client(self.settings)
            except RuntimeError as exc:
                msg = str(exc)
                if "already accessed by another instance" in msg.lower():
                    raise VectorStoreError(
                        code="QDRANT_STORAGE_LOCKED",
                        message=(
                            f"Local Qdrant storage is currently locked by another active client: {msg}"
                        ),
                    ) from exc
                raise
        self.collection_prefix = collection_prefix
        self.expected_dimension = self.settings.EMBEDDING_DIMENSION
        self.expected_provider = self.settings.EMBEDDING_PROVIDER
        self.expected_model = self.settings.GEMINI_EMBEDDING_MODEL

    def __enter__(self) -> "QdrantVectorStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        """Close the Qdrant client cleanly (releases local storage lock)."""
        if self._owns_client and hasattr(self.client, "close"):
            try:
                self.client.close()
            except Exception:
                pass

    def check_connectivity(self) -> tuple[bool, str | None]:
        """Verify Qdrant is reachable/accessible via a lightweight read-only request."""
        try:
            self.client.get_collections()
            return True, None
        except Exception as exc:
            return False, str(exc)

    def initialize_collections(self) -> CollectionInitReport:
        """Idempotently initialize all 12 grade collections."""
        return initialize_grade_collections(
            self.client,
            expected_dimension=self.expected_dimension,
            expected_provider=self.expected_provider,
            expected_model=self.expected_model,
            prefix=self.collection_prefix,
        )

    def get_collection_info(self, grade: str) -> CollectionStatusInfo:
        """Read-only status for a single validated grade collection."""
        validated_grade = validate_grade(grade)
        return inspect_collection(
            self.client,
            grade=validated_grade,
            expected_dimension=self.expected_dimension,
            expected_provider=self.expected_provider,
            expected_model=self.expected_model,
            prefix=self.collection_prefix,
        )

    def list_collections_status(self) -> list[CollectionStatusInfo]:
        """Read-only status across all 12 grade collections."""
        return inspect_all_collections(
            self.client,
            expected_dimension=self.expected_dimension,
            expected_provider=self.expected_provider,
            expected_model=self.expected_model,
            prefix=self.collection_prefix,
        )

    def _validate_vector(self, vector: Sequence[float]) -> list[float]:
        if len(vector) != self.expected_dimension:
            raise VectorStoreError(
                code="INVALID_VECTOR_DIMENSION",
                message=(
                    f"Expected {self.expected_dimension}-dimensional vector, "
                    f"received {len(vector)}."
                ),
            )
        arr = np.asarray(vector, dtype=np.float32)
        if not np.isfinite(arr).all():
            raise VectorStoreError(
                code="NON_FINITE_VECTOR",
                message="Vector contains NaN or Inf values.",
            )
        norm = float(np.linalg.norm(arr))
        if not math.isfinite(norm) or norm == 0.0:
            raise VectorStoreError(
                code="ZERO_NORM_VECTOR",
                message="Vector must have a non-zero finite norm.",
            )
        return [float(v) for v in arr.tolist()]

    def _require_compatible_collection(self, grade: str) -> CollectionStatusInfo:
        status = self.get_collection_info(grade)
        if not status.exists:
            raise IncompatibleCollectionError(
                code="COLLECTION_NOT_INITIALIZED",
                message=f"Collection '{status.collection_name}' has not been initialized.",
            )
        if not status.compatible:
            raise IncompatibleCollectionError(
                code="INCOMPATIBLE_COLLECTION",
                message=f"Collection '{status.collection_name}' is incompatible: {'; '.join(status.issues)}",
            )
        return status

    def upsert_chunks(
        self,
        *,
        grade: str,
        chunks: Sequence[KnowledgeChunk],
        embeddings: Sequence[Sequence[float]],
        embedding_provider: str | None = None,
        embedding_model: str | None = None,
        document_version: int = 1,
        is_active: bool = True,
        ingestion_attempt_id: str | None = None,
    ) -> VectorUpsertResult:
        """
        Validate grade, dimension, embedding provider/model compatibility, and point IDs before upsert.
        """
        validated_grade = validate_grade(grade)
        collection_name = resolve_collection_name(
            validated_grade,
            prefix=self.collection_prefix,
        )

        if document_version < 1:
            raise VectorStoreError(
                code="INVALID_DOCUMENT_VERSION",
                message="document_version must be >= 1.",
            )
        if not chunks:
            raise VectorStoreError(
                code="EMPTY_UPSERT",
                message="At least one knowledge chunk is required for upsert.",
            )
        if len(chunks) != len(embeddings):
            raise VectorStoreError(
                code="CHUNK_VECTOR_COUNT_MISMATCH",
                message=(
                    f"Chunk count ({len(chunks)}) does not match embedding count ({len(embeddings)})."
                ),
            )

        provider = embedding_provider or self.expected_provider
        model_name = embedding_model or self.expected_model
        if provider != self.expected_provider or model_name != self.expected_model:
            raise IncompatibleCollectionError(
                code="INCOMPATIBLE_EMBEDDING_MODEL",
                message=(
                    f"Embedding ({provider}:{model_name}) does not match configured "
                    f"({self.expected_provider}:{self.expected_model})."
                ),
            )

        self._require_compatible_collection(validated_grade)

        now_iso = datetime.now(timezone.utc).isoformat()
        seen_point_ids: set[str] = set()
        points: list[PointStruct] = []
        chunk_by_id: dict[str, KnowledgeChunk] = {}

        for chunk, raw_vector in zip(chunks, embeddings, strict=True):
            if chunk.grade != validated_grade:
                raise GradeIsolationError(
                    code="GRADE_MISMATCH_ON_UPSERT",
                    message=(
                        f"Chunk '{chunk.chunk_id}' belongs to '{chunk.grade}', "
                        f"cannot upsert into '{validated_grade}'."
                    ),
                )
            point_id = (
                chunk.chunk_id
                if document_version == 1
                else str(uuid.uuid5(uuid.NAMESPACE_URL, f"{chunk.chunk_id}:v{document_version}"))
            )
            if point_id in seen_point_ids:
                raise VectorStoreError(
                    code="DUPLICATE_POINT_ID_IN_BATCH",
                    message=f"Duplicate point_id '{point_id}' detected in upsert batch.",
                )
            seen_point_ids.add(point_id)

            vector = self._validate_vector(raw_vector)
            payload_model = VectorRecordMetadata(
                **chunk.model_dump(),
                embedding_provider=provider,
                embedding_model=model_name,
                embedding_dimension=self.expected_dimension,
                indexed_at=now_iso,
                document_version=document_version,
                is_active=is_active,
                ingestion_attempt_id=ingestion_attempt_id,
            )
            points.append(
                PointStruct(
                    id=point_id,
                    vector=vector,
                    payload=payload_model.model_dump(),
                )
            )
            chunk_by_id[point_id] = chunk

        existing = self.client.retrieve(
            collection_name=collection_name,
            ids=list(seen_point_ids),
            with_payload=True,
            with_vectors=False,
        )
        skipped_duplicates = 0
        points_to_write: list[PointStruct] = []
        existing_map = {str(item.id): (getattr(item, "payload", None) or {}) for item in existing}

        for point in points:
            pid = str(point.id)
            if pid in existing_map:
                existing_payload = existing_map[pid]
                incoming_chunk = chunk_by_id[pid]
                if existing_payload.get("document_id") != incoming_chunk.document_id:
                    raise VectorStoreError(
                        code="POINT_ID_COLLISION",
                        message=(
                            f"Point ID '{pid}' already belongs to document "
                            f"'{existing_payload.get('document_id')}'."
                        ),
                    )
                if (
                    existing_payload.get("content_hash") == incoming_chunk.content_hash
                    and existing_payload.get("document_version", 1) == document_version
                    and existing_payload.get("is_active", True) == is_active
                ):
                    skipped_duplicates += 1
                    continue
            points_to_write.append(point)

        if points_to_write:
            self.client.upsert(
                collection_name=collection_name,
                points=points_to_write,
                wait=True,
            )

        return VectorUpsertResult(
            grade=validated_grade,
            collection_name=collection_name,
            upserted_count=len(points_to_write),
            skipped_duplicates=skipped_duplicates,
            point_ids=[str(point.id) for point in points_to_write],
        )

    def search(
        self,
        *,
        grade: str,
        query_vector: Sequence[float],
        limit: int = 5,
        subject: str | None = None,
        chapter: str | None = None,
        lesson: str | None = None,
        topic: str | None = None,
        score_threshold: float | None = None,
        active_only: bool = True,
        student_only: bool = True,
        authoritative_versions: Mapping[str, int] | None = None,
        allowed_dataset_tiers: Sequence[DatasetTier] | None = None,
        authoritative_dataset_tiers: Mapping[str, DatasetTier] | None = None,
    ) -> VectorSearchResult:
        """
        Execute a strict grade-scoped vector search with fail-closed payload verification.

        When `authoritative_versions` is provided (from `DocumentRegistry.get_authoritative_active_versions`),
        only points belonging to registered active documents at their authoritative version are returned.
        When `allowed_dataset_tiers` / `authoritative_dataset_tiers` are provided (or derived from settings),
        disallowed, missing/unknown, or mismatched `dataset_tier` points fail closed.
        """
        validated_grade = validate_grade(grade)
        collection_name = resolve_collection_name(
            validated_grade,
            prefix=self.collection_prefix,
        )
        if limit < 1 or limit > 100:
            raise VectorStoreError(
                code="INVALID_SEARCH_LIMIT",
                message="Search limit must be between 1 and 100.",
            )

        effective_allowed_tiers: tuple[DatasetTier, ...] = tuple(
            tier
            for tier in (
                allowed_dataset_tiers
                if allowed_dataset_tiers is not None
                else self.settings.allowed_dataset_tiers()
            )
            if tier in _VALID_DATASET_TIERS
        )
        if not effective_allowed_tiers:
            return VectorSearchResult(
                grade=validated_grade,
                collection_name=collection_name,
                hits=[],
            )

        vector = self._validate_vector(query_vector)
        self._require_compatible_collection(validated_grade)

        if authoritative_versions is not None and not authoritative_versions:
            return VectorSearchResult(
                grade=validated_grade,
                collection_name=collection_name,
                hits=[],
            )

        must_conditions: list[Condition] = [
            FieldCondition(key="grade", match=MatchValue(value=validated_grade)),
            Filter(
                should=[
                    FieldCondition(key="dataset_tier", match=MatchValue(value=tier))
                    for tier in effective_allowed_tiers
                ]
            ),
        ]
        if subject:
            must_conditions.append(
                FieldCondition(key="subject", match=MatchValue(value=subject.strip().lower()))
            )
        if chapter:
            must_conditions.append(
                FieldCondition(key="chapter", match=MatchValue(value=chapter.strip()))
            )
        if lesson:
            must_conditions.append(
                FieldCondition(key="lesson", match=MatchValue(value=lesson.strip()))
            )
        if topic:
            must_conditions.append(
                FieldCondition(key="topic", match=MatchValue(value=topic.strip()))
            )
        if authoritative_versions is not None:
            must_conditions.append(
                Filter(
                    should=[
                        Filter(
                            must=[
                                FieldCondition(
                                    key="document_id",
                                    match=MatchValue(value=doc_id),
                                ),
                                FieldCondition(
                                    key="document_version",
                                    match=MatchValue(value=doc_ver),
                                ),
                            ]
                        )
                        for doc_id, doc_ver in authoritative_versions.items()
                    ]
                )
            )

        must_not_conditions: list[FieldCondition] = []
        if active_only:
            must_not_conditions.append(
                FieldCondition(key="is_active", match=MatchValue(value=False))
            )
        if student_only:
            must_not_conditions.append(
                FieldCondition(key="content_audience", match=MatchValue(value="teacher_note"))
            )
            must_not_conditions.append(
                FieldCondition(key="content_audience", match=MatchValue(value="mixed"))
            )

        response = self.client.query_points(
            collection_name=collection_name,
            query=vector,
            query_filter=Filter(
                must=must_conditions,
                must_not=must_not_conditions or None,
            ),
            limit=limit,
            score_threshold=score_threshold,
            with_payload=True,
            with_vectors=False,
        )

        hits: list[VectorSearchHit] = []
        for point in getattr(response, "points", []):
            raw_payload = getattr(point, "payload", None)
            if not isinstance(raw_payload, dict):
                raise GradeIsolationError(
                    code="MISSING_PAYLOAD_METADATA",
                    message="Retrieved vector point is missing payload metadata.",
                )

            raw_tier = raw_payload.get("dataset_tier")
            if not isinstance(raw_tier, str) or raw_tier not in _VALID_DATASET_TIERS:
                raise GradeIsolationError(
                    code="MISSING_OR_UNKNOWN_DATASET_TIER",
                    message=(
                        f"Fail-closed: retrieved point '{point.id}' has missing or unknown "
                        f"dataset_tier '{raw_tier}'."
                    ),
                )
            if raw_tier not in effective_allowed_tiers:
                raise GradeIsolationError(
                    code="DISALLOWED_DATASET_TIER",
                    message=(
                        f"Fail-closed: retrieved point '{point.id}' has disallowed "
                        f"dataset_tier '{raw_tier}'."
                    ),
                )

            try:
                metadata = VectorRecordMetadata.model_validate(raw_payload)
            except ValidationError as exc:
                raise GradeIsolationError(
                    code="INVALID_RETRIEVED_METADATA",
                    message=f"Retrieved vector point failed metadata verification: {exc}",
                ) from exc

            if metadata.grade != validated_grade:
                raise GradeIsolationError(
                    code="CROSS_GRADE_METADATA_LEAK",
                    message=(
                        f"Fail-closed: retrieved point '{point.id}' has grade "
                        f"'{metadata.grade}' inside '{validated_grade}' query."
                    ),
                )
            if (
                metadata.embedding_provider != self.expected_provider
                or metadata.embedding_model != self.expected_model
                or metadata.embedding_dimension != self.expected_dimension
            ):
                raise IncompatibleCollectionError(
                    code="INCOMPATIBLE_POINT_EMBEDDING",
                    message=(
                        f"Retrieved point '{point.id}' embedding "
                        f"({metadata.embedding_provider}:{metadata.embedding_model}:{metadata.embedding_dimension}) "
                        f"does not match configured "
                        f"({self.expected_provider}:{self.expected_model}:{self.expected_dimension})."
                    ),
                )

            if active_only and not metadata.is_active:
                raise GradeIsolationError(
                    code="INACTIVE_VECTOR_LEAK",
                    message=f"Fail-closed: retrieved inactive point '{point.id}'.",
                )
            if student_only and metadata.content_audience != "student":
                raise GradeIsolationError(
                    code="NON_STUDENT_AUDIENCE_LEAK",
                    message=(
                        f"Fail-closed: retrieved non-student point '{point.id}' "
                        f"(content_audience={metadata.content_audience})."
                    ),
                )
            if authoritative_versions is not None:
                expected_version = authoritative_versions.get(metadata.document_id)
                if expected_version is None:
                    raise GradeIsolationError(
                        code="UNREGISTERED_OR_INACTIVE_DOCUMENT",
                        message=(
                            f"Fail-closed: retrieved point '{point.id}' for unregistered or non-active "
                            f"document '{metadata.document_id}' in '{validated_grade}'."
                        ),
                    )
                if metadata.document_version != expected_version:
                    raise GradeIsolationError(
                        code="STALE_OR_UNCOMMITTED_VERSION_LEAK",
                        message=(
                            f"Fail-closed: retrieved version {metadata.document_version} for "
                            f"'{metadata.document_id}', expected authoritative version {expected_version}."
                        ),
                    )
            if authoritative_dataset_tiers is not None:
                expected_tier = authoritative_dataset_tiers.get(metadata.document_id)
                if expected_tier is None or metadata.dataset_tier != expected_tier:
                    raise GradeIsolationError(
                        code="DATASET_TIER_MISMATCH",
                        message=(
                            f"Fail-closed: retrieved point '{point.id}' has dataset_tier "
                            f"'{metadata.dataset_tier}', which disagrees with authoritative "
                            f"registry tier '{expected_tier}' for '{metadata.document_id}'."
                        ),
                    )

            hits.append(
                VectorSearchHit(
                    point_id=str(point.id),
                    score=float(point.score),
                    metadata=metadata,
                )
            )

        return VectorSearchResult(
            grade=validated_grade,
            collection_name=collection_name,
            hits=hits,
        )

    def delete_document(self, *, grade: str, document_id: str) -> None:
        """Delete all points for document_id strictly within the validated grade collection."""
        validated_grade = validate_grade(grade)
        cleaned_doc_id = (document_id or "").strip()
        if not cleaned_doc_id:
            raise VectorStoreError(
                code="INVALID_DOCUMENT_ID",
                message="document_id must not be empty.",
            )
        collection_name = resolve_collection_name(
            validated_grade,
            prefix=self.collection_prefix,
        )
        self._require_compatible_collection(validated_grade)

        self.client.delete(
            collection_name=collection_name,
            points_selector=FilterSelector(
                filter=Filter(
                    must=[
                        FieldCondition(key="grade", match=MatchValue(value=validated_grade)),
                        FieldCondition(key="document_id", match=MatchValue(value=cleaned_doc_id)),
                    ]
                )
            ),
            wait=True,
        )

    def count_points(self, *, grade: str) -> int:
        """Return exact point count for a single validated grade collection."""
        validated_grade = validate_grade(grade)
        collection_name = resolve_collection_name(
            validated_grade,
            prefix=self.collection_prefix,
        )
        self._require_compatible_collection(validated_grade)
        result = self.client.count(
            collection_name=collection_name,
            count_filter=Filter(
                must=[FieldCondition(key="grade", match=MatchValue(value=validated_grade))]
            ),
            exact=True,
        )
        return int(result.count)

    def count_document_points(
        self,
        *,
        grade: str,
        document_id: str,
        document_version: int | None = None,
        active_only: bool = False,
    ) -> int:
        """Return exact point count for one document (and optional version) in its grade collection."""
        validated_grade = validate_grade(grade)
        cleaned_doc_id = (document_id or "").strip()
        if not cleaned_doc_id:
            raise VectorStoreError(
                code="INVALID_DOCUMENT_ID",
                message="document_id must not be empty.",
            )
        collection_name = resolve_collection_name(
            validated_grade,
            prefix=self.collection_prefix,
        )
        self._require_compatible_collection(validated_grade)
        must_conditions: list[FieldCondition] = [
            FieldCondition(key="grade", match=MatchValue(value=validated_grade)),
            FieldCondition(key="document_id", match=MatchValue(value=cleaned_doc_id)),
        ]
        if document_version is not None:
            must_conditions.append(
                FieldCondition(key="document_version", match=MatchValue(value=document_version))
            )
        must_not_conditions: list[FieldCondition] = []
        if active_only:
            must_not_conditions.append(
                FieldCondition(key="is_active", match=MatchValue(value=False))
            )
        result = self.client.count(
            collection_name=collection_name,
            count_filter=Filter(
                must=must_conditions,
                must_not=must_not_conditions or None,
            ),
            exact=True,
        )
        return int(result.count)

    def activate_document_version(
        self,
        *,
        grade: str,
        document_id: str,
        document_version: int,
    ) -> None:
        """Mark all points of a verified document version as active."""
        validated_grade = validate_grade(grade)
        cleaned_doc_id = (document_id or "").strip()
        if not cleaned_doc_id:
            raise VectorStoreError(
                code="INVALID_DOCUMENT_ID",
                message="document_id must not be empty.",
            )
        collection_name = resolve_collection_name(
            validated_grade,
            prefix=self.collection_prefix,
        )
        self._require_compatible_collection(validated_grade)
        self.client.set_payload(
            collection_name=collection_name,
            payload={"is_active": True},
            points=Filter(
                must=[
                    FieldCondition(key="grade", match=MatchValue(value=validated_grade)),
                    FieldCondition(key="document_id", match=MatchValue(value=cleaned_doc_id)),
                    FieldCondition(key="document_version", match=MatchValue(value=document_version)),
                ]
            ),
            wait=True,
        )

    def delete_document_version(
        self,
        *,
        grade: str,
        document_id: str,
        document_version: int,
    ) -> None:
        """Delete points belonging strictly to one (grade, document_id, document_version)."""
        validated_grade = validate_grade(grade)
        cleaned_doc_id = (document_id or "").strip()
        if not cleaned_doc_id:
            raise VectorStoreError(
                code="INVALID_DOCUMENT_ID",
                message="document_id must not be empty.",
            )
        collection_name = resolve_collection_name(
            validated_grade,
            prefix=self.collection_prefix,
        )
        self._require_compatible_collection(validated_grade)
        self.client.delete(
            collection_name=collection_name,
            points_selector=FilterSelector(
                filter=Filter(
                    must=[
                        FieldCondition(key="grade", match=MatchValue(value=validated_grade)),
                        FieldCondition(key="document_id", match=MatchValue(value=cleaned_doc_id)),
                        FieldCondition(key="document_version", match=MatchValue(value=document_version)),
                    ]
                )
            ),
            wait=True,
        )

    def delete_point_ids(
        self,
        *,
        grade: str,
        point_ids: Sequence[str],
    ) -> int:
        """Delete explicit point IDs strictly within the validated grade collection (used for rollback)."""
        validated_grade = validate_grade(grade)
        cleaned_ids = [str(pid).strip() for pid in point_ids if str(pid).strip()]
        if not cleaned_ids:
            return 0
        collection_name = resolve_collection_name(
            validated_grade,
            prefix=self.collection_prefix,
        )
        self._require_compatible_collection(validated_grade)
        self.client.delete(
            collection_name=collection_name,
            points_selector=PointIdsList(points=cleaned_ids),
            wait=True,
        )
        return len(cleaned_ids)

