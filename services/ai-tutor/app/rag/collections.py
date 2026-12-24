"""Grade-specific Qdrant collection resolver and idempotent initializer."""

from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PayloadSchemaType, VectorParams

from app.schemas.knowledge import VALID_GRADES, GradeId
from app.schemas.vectors import CollectionInitReport, CollectionStatusInfo

DEFAULT_COLLECTION_PREFIX = "intellia_kb_"

GRADE_COLLECTIONS: dict[GradeId, str] = {
    grade: f"{DEFAULT_COLLECTION_PREFIX}{grade}" for grade in VALID_GRADES
}

PAYLOAD_INDEX_FIELDS: tuple[str, ...] = (
    "grade",
    "subject",
    "document_id",
    "lesson",
    "content_hash",
)


class CollectionValidationError(Exception):
    """Raised on invalid grade identifiers or incompatible Qdrant collection schemas."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def validate_grade(grade: str) -> GradeId:
    """Strictly validate canonical grade identifiers (grade1..grade12)."""
    if not isinstance(grade, str) or grade not in VALID_GRADES:
        raise CollectionValidationError(
            code="INVALID_GRADE",
            message=(
                f"Invalid grade identifier '{grade}'. "
                "Only canonical grades 'grade1' through 'grade12' are permitted."
            ),
        )
    return grade  # type: ignore[return-value]


def resolve_collection_name(
    grade: str,
    *,
    prefix: str = DEFAULT_COLLECTION_PREFIX,
) -> str:
    """
    Resolve an authorized grade to its dedicated Qdrant collection name.

    Never accepts arbitrary collection names from external input.
    """
    validated = validate_grade(grade)
    if prefix == DEFAULT_COLLECTION_PREFIX:
        return GRADE_COLLECTIONS[validated]
    return f"{prefix}{validated}"


def _extract_vector_params(collection_info: Any) -> tuple[int | None, str | None]:
    """Read vector size and distance string from Qdrant collection info."""
    config = getattr(collection_info, "config", None)
    params = getattr(config, "params", None)
    vectors = getattr(params, "vectors", None)

    if vectors is None or isinstance(vectors, dict):
        return None, None

    size = getattr(vectors, "size", None)
    distance = getattr(vectors, "distance", None)
    distance_str = str(getattr(distance, "value", distance)) if distance is not None else None
    return size, distance_str


def inspect_collection(
    client: QdrantClient,
    *,
    grade: GradeId,
    expected_dimension: int = 768,
    expected_provider: str | None = None,
    expected_model: str | None = None,
    prefix: str = DEFAULT_COLLECTION_PREFIX,
) -> CollectionStatusInfo:
    """Read-only inspection of one grade collection's existence, config, and compatibility."""
    validated = validate_grade(grade)
    name = resolve_collection_name(validated, prefix=prefix)

    if not client.collection_exists(name):
        return CollectionStatusInfo(
            grade=validated,
            collection_name=name,
            exists=False,
            compatible=False,
            points_count=0,
            issues=["Collection does not exist yet."],
        )

    info = client.get_collection(name)
    size, distance_str = _extract_vector_params(info)
    points_count = int(getattr(info, "points_count", 0) or 0)
    issues: list[str] = []

    if size != expected_dimension:
        issues.append(
            f"Vector dimension mismatch: expected {expected_dimension}, found {size}."
        )
    if (distance_str or "").lower() != Distance.COSINE.value.lower():
        issues.append(
            f"Distance metric mismatch: expected Cosine, found {distance_str}."
        )

    if points_count > 0 and (expected_provider or expected_model):
        records, _ = client.scroll(
            collection_name=name,
            limit=25,
            with_payload=True,
            with_vectors=False,
        )
        mismatched_providers: set[str] = set()
        mismatched_models: set[str] = set()
        for record in records:
            payload = getattr(record, "payload", None) or {}
            prov = payload.get("embedding_provider")
            mod = payload.get("embedding_model")
            if expected_provider and prov and prov != expected_provider:
                mismatched_providers.add(str(prov))
            if expected_model and mod and mod != expected_model:
                mismatched_models.add(str(mod))
        if mismatched_providers:
            issues.append(
                f"Incompatible embedding_provider in stored points: {sorted(mismatched_providers)} "
                f"(expected {expected_provider})."
            )
        if mismatched_models:
            issues.append(
                f"Incompatible embedding_model in stored points: {sorted(mismatched_models)} "
                f"(expected {expected_model})."
            )

    return CollectionStatusInfo(
        grade=validated,
        collection_name=name,
        exists=True,
        compatible=len(issues) == 0,
        vector_dimension=size,
        distance=distance_str,
        points_count=points_count,
        issues=issues,
    )


def inspect_all_collections(
    client: QdrantClient,
    *,
    expected_dimension: int = 768,
    expected_provider: str | None = None,
    expected_model: str | None = None,
    prefix: str = DEFAULT_COLLECTION_PREFIX,
) -> list[CollectionStatusInfo]:
    """Read-only inspection across all 12 grade collections."""
    return [
        inspect_collection(
            client,
            grade=grade,
            expected_dimension=expected_dimension,
            expected_provider=expected_provider,
            expected_model=expected_model,
            prefix=prefix,
        )
        for grade in VALID_GRADES
    ]


def _ensure_payload_indexes(client: QdrantClient, collection_name: str) -> None:
    """Create keyword payload indexes idempotently where supported (server mode)."""
    for field_name in PAYLOAD_INDEX_FIELDS:
        try:
            client.create_payload_index(
                collection_name=collection_name,
                field_name=field_name,
                field_schema=PayloadSchemaType.KEYWORD,
                wait=True,
            )
        except NotImplementedError:
            continue


def initialize_grade_collections(
    client: QdrantClient,
    *,
    expected_dimension: int = 768,
    expected_provider: str | None = None,
    expected_model: str | None = None,
    prefix: str = DEFAULT_COLLECTION_PREFIX,
) -> CollectionInitReport:
    """
    Idempotently initialize all 12 grade-specific collections.

    Never silently deletes or recreates existing collections.
    """
    created: list[str] = []
    existing_valid: list[str] = []
    incompatible: list[CollectionStatusInfo] = []

    for grade in VALID_GRADES:
        status = inspect_collection(
            client,
            grade=grade,
            expected_dimension=expected_dimension,
            expected_provider=expected_provider,
            expected_model=expected_model,
            prefix=prefix,
        )
        if not status.exists:
            client.create_collection(
                collection_name=status.collection_name,
                vectors_config=VectorParams(
                    size=expected_dimension,
                    distance=Distance.COSINE,
                ),
            )
            _ensure_payload_indexes(client, status.collection_name)
            created.append(status.collection_name)
        elif status.compatible:
            _ensure_payload_indexes(client, status.collection_name)
            existing_valid.append(status.collection_name)
        else:
            incompatible.append(status)

    return CollectionInitReport(
        created=created,
        existing_valid=existing_valid,
        incompatible=incompatible,
        total_collections=len(VALID_GRADES),
        all_valid=len(incompatible) == 0,
    )

