"""Tests for the Phase 4 persistent SQLite document registry and state transitions."""

from pathlib import Path

import pytest

from app.ingestion.document_registry import DocumentRegistryError, SQLiteDocumentRegistry
from app.schemas.knowledge import DocumentMetadataInput


def _meta(grade: str = "grade4", doc_id: str = "math-unit1") -> DocumentMetadataInput:
    return DocumentMetadataInput(
        document_id=doc_id,
        document_title="Synthetic Fractions",
        grade=grade,  # type: ignore[arg-type]
        subject="math",
        chapter="Chapter 1",
        lesson="Lesson 1",
        topic="Fractions",
    )


def test_registry_persists_across_reopen_and_tracks_composite_grade_keys(tmp_path: Path) -> None:
    db_path = tmp_path / "registry" / "documents.db"
    registry = SQLiteDocumentRegistry(db_path=db_path)

    registry.begin_ingestion(
        attempt_id="att-g4",
        metadata=_meta("grade4", "shared-doc-id"),
        source_filename="g4.pdf",
        file_hash="hash-g4",
        document_version=1,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        processing_configuration={"chunk_size": 200},
        is_replacement=False,
    )
    registry.update_attempt_points("att-g4", ["pt-1", "pt-2"])
    registry.complete_ingestion(
        attempt_id="att-g4",
        grade="grade4",
        document_id="shared-doc-id",
        total_pages=2,
        total_chunks=2,
        indexed_vectors=2,
    )

    # Same document_id in grade7 must remain strictly separate.
    registry.begin_ingestion(
        attempt_id="att-g7",
        metadata=_meta("grade7", "shared-doc-id"),
        source_filename="g7.pdf",
        file_hash="hash-g7",
        document_version=1,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        processing_configuration={"chunk_size": 200},
        is_replacement=False,
    )
    registry.complete_ingestion(
        attempt_id="att-g7",
        grade="grade7",
        document_id="shared-doc-id",
        total_pages=3,
        total_chunks=4,
        indexed_vectors=4,
    )

    reopened = SQLiteDocumentRegistry(db_path=db_path)
    g4 = reopened.get_document("grade4", "shared-doc-id")
    g7 = reopened.get_document("grade7", "shared-doc-id")

    assert g4 is not None and g4.indexed_vectors == 2 and g4.file_hash == "hash-g4"
    assert g7 is not None and g7.indexed_vectors == 4 and g7.file_hash == "hash-g7"
    assert len(reopened.list_documents()) == 2
    assert len(reopened.list_documents(grade="grade4")) == 1
    assert reopened.get_status_counts() == {"completed": 2}


def test_registry_replacement_failure_restores_previous_completed_snapshot(tmp_path: Path) -> None:
    registry = SQLiteDocumentRegistry(db_path=tmp_path / "docs.db")
    meta = _meta("grade5", "fractions-wb")

    registry.begin_ingestion(
        attempt_id="att-v1",
        metadata=meta,
        source_filename="v1.pdf",
        file_hash="hash-v1",
        document_version=1,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        processing_configuration={"chunk_size": 200},
        is_replacement=False,
    )
    registry.complete_ingestion(
        attempt_id="att-v1",
        grade="grade5",
        document_id="fractions-wb",
        total_pages=2,
        total_chunks=3,
        indexed_vectors=3,
    )

    registry.begin_ingestion(
        attempt_id="att-v2",
        metadata=meta,
        source_filename="v2.pdf",
        file_hash="hash-v2",
        document_version=2,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        processing_configuration={"chunk_size": 200},
        is_replacement=True,
    )
    assert registry.get_document("grade5", "fractions-wb").ingestion_status == "updating"

    # Concurrent attempt for the same doc must be blocked while updating.
    with pytest.raises(DocumentRegistryError) as exc_info:
        registry.begin_ingestion(
            attempt_id="att-v2-dup",
            metadata=meta,
            source_filename="v2.pdf",
            file_hash="hash-v2",
            document_version=2,
            embedding_provider="gemini",
            embedding_model="gemini-embedding-001",
            embedding_dimension=768,
            processing_configuration={"chunk_size": 200},
            is_replacement=True,
        )
    assert exc_info.value.code == "INGESTION_IN_PROGRESS"

    restored = registry.fail_or_rollback_ingestion(
        attempt_id="att-v2",
        grade="grade5",
        document_id="fractions-wb",
        error_summary="Simulated network timeout",
        restore_previous_if_available=True,
    )
    assert restored is not None
    assert restored.ingestion_status == "completed"
    assert restored.document_version == 1
    assert restored.file_hash == "hash-v1"
    assert restored.indexed_vectors == 3
    assert "rolled back" in (restored.error_summary or "")
    assert registry.list_interrupted_attempts() == []


def test_registry_new_attempt_failure_and_delete_lifecycle(tmp_path: Path) -> None:
    registry = SQLiteDocumentRegistry(db_path=tmp_path / "docs.db")
    meta = _meta("grade3", "addition-txt")

    registry.begin_ingestion(
        attempt_id="att-1",
        metadata=meta,
        source_filename="add.txt",
        file_hash="h1",
        document_version=1,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        processing_configuration={},
        is_replacement=False,
    )
    failed = registry.fail_or_rollback_ingestion(
        attempt_id="att-1",
        grade="grade3",
        document_id="addition-txt",
        error_summary="Quota exceeded",
    )
    assert failed is not None
    assert failed.ingestion_status == "failed"
    assert failed.indexed_vectors == 0
    assert failed.error_summary == "Quota exceeded"

    deleting = registry.mark_deleting(grade="grade3", document_id="addition-txt")
    assert deleting.ingestion_status == "deleting"
    assert registry.delete_document_record(grade="grade3", document_id="addition-txt") is True
    assert registry.get_document("grade3", "addition-txt") is None
