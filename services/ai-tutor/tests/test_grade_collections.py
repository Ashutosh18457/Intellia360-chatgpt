"""Tests for 12 grade-specific Qdrant collections and compatibility enforcement."""

import pytest
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from app.rag.collections import (
    GRADE_COLLECTIONS,
    CollectionValidationError,
    initialize_grade_collections,
    inspect_all_collections,
    resolve_collection_name,
    validate_grade,
)
from app.schemas.knowledge import VALID_GRADES


def test_twelve_canonical_grade_collections_exist_in_resolver() -> None:
    expected = [f"intellia_kb_grade{i}" for i in range(1, 13)]
    assert [GRADE_COLLECTIONS[g] for g in VALID_GRADES] == expected
    assert len(GRADE_COLLECTIONS) == 12


@pytest.mark.parametrize(
    "bad_grade",
    ["grade0", "grade13", "Grade 2", "2", "all", "../admin", "intellia_kb_grade2", ""],
)
def test_rejects_invalid_grades_and_arbitrary_collection_names(bad_grade: str) -> None:
    with pytest.raises(CollectionValidationError) as exc_info:
        validate_grade(bad_grade)
    assert exc_info.value.code == "INVALID_GRADE"

    with pytest.raises(CollectionValidationError):
        resolve_collection_name(bad_grade)


def test_idempotent_initialization_creates_twelve_empty_768d_cosine_collections() -> None:
    client = QdrantClient(":memory:")
    prefix = "test_init_"

    first = initialize_grade_collections(
        client,
        expected_dimension=768,
        expected_provider="gemini",
        expected_model="gemini-embedding-001",
        prefix=prefix,
    )
    assert first.total_collections == 12
    assert len(first.created) == 12
    assert first.existing_valid == []
    assert first.incompatible == []
    assert first.all_valid is True

    second = initialize_grade_collections(
        client,
        expected_dimension=768,
        expected_provider="gemini",
        expected_model="gemini-embedding-001",
        prefix=prefix,
    )
    assert second.created == []
    assert len(second.existing_valid) == 12
    assert second.all_valid is True

    statuses = inspect_all_collections(
        client,
        expected_dimension=768,
        expected_provider="gemini",
        expected_model="gemini-embedding-001",
        prefix=prefix,
    )
    assert len(statuses) == 12
    assert all(s.exists and s.compatible and s.vector_dimension == 768 for s in statuses)
    assert all(s.points_count == 0 for s in statuses)
    assert all((s.distance or "").lower() == "cosine" for s in statuses)


def test_detects_incompatible_dimension_without_deleting_collection() -> None:
    client = QdrantClient(":memory:")
    prefix = "test_incompat_"
    bad_name = resolve_collection_name("grade3", prefix=prefix)

    client.create_collection(
        collection_name=bad_name,
        vectors_config=VectorParams(size=384, distance=Distance.EUCLID),
    )

    report = initialize_grade_collections(
        client,
        expected_dimension=768,
        expected_provider="gemini",
        expected_model="gemini-embedding-001",
        prefix=prefix,
    )

    assert report.all_valid is False
    assert len(report.created) == 11
    assert len(report.incompatible) == 1
    assert report.incompatible[0].grade == "grade3"
    assert report.incompatible[0].vector_dimension == 384
    assert client.collection_exists(bad_name) is True
    assert client.get_collection(bad_name).config.params.vectors.size == 384


def test_detects_mixed_embedding_provider_or_model_without_deleting() -> None:
    client = QdrantClient(":memory:")
    prefix = "test_mixed_"
    initialize_grade_collections(
        client,
        expected_dimension=768,
        expected_provider="gemini",
        expected_model="gemini-embedding-001",
        prefix=prefix,
    )
    col_name = resolve_collection_name("grade4", prefix=prefix)
    client.upsert(
        collection_name=col_name,
        points=[
            PointStruct(
                id="00000000-0000-0000-0000-000000000001",
                vector=[0.1] * 768,
                payload={
                    "grade": "grade4",
                    "embedding_provider": "legacy-provider",
                    "embedding_model": "old-model",
                },
            )
        ],
    )

    report = initialize_grade_collections(
        client,
        expected_dimension=768,
        expected_provider="gemini",
        expected_model="gemini-embedding-001",
        prefix=prefix,
    )
    assert report.all_valid is False
    assert len(report.incompatible) == 1
    assert report.incompatible[0].grade == "grade4"
    assert any("Incompatible embedding_provider" in msg for msg in report.incompatible[0].issues)
    assert any("Incompatible embedding_model" in msg for msg in report.incompatible[0].issues)

