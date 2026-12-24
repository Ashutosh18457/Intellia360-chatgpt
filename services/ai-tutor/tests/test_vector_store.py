"""Tests for persistent local Qdrant storage, server mode config, and vector store checks."""

import hashlib
from pathlib import Path
from unittest.mock import MagicMock
import uuid

import pytest
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams

from app.config import Settings
from app.rag.collections import CollectionValidationError, resolve_collection_name
from app.rag.vector_store import (
    GradeIsolationError,
    IncompatibleCollectionError,
    QdrantVectorStore,
    VectorStoreError,
)
from app.schemas.knowledge import GradeId, KnowledgeChunk


def _local_settings(qdrant_dir: Path, dim: int = 768) -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="test",
        EMBEDDING_DIMENSION=dim,
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=str(qdrant_dir),
    )


def _unit_vec(seed_idx: int = 0, dim: int = 768) -> list[float]:
    vec = [0.0] * dim
    vec[seed_idx % dim] = 1.0
    return vec


def _make_chunk(
    *,
    grade: GradeId,
    document_id: str,
    text: str,
    chunk_index: int = 0,
    lesson: str = "lesson-1",
    chunk_id_override: str | None = None,
) -> KnowledgeChunk:
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    cid = chunk_id_override or str(
        uuid.uuid5(uuid.NAMESPACE_URL, f"{grade}:{document_id}:1:{chunk_index}:{content_hash}")
    )
    return KnowledgeChunk(
        document_id=document_id,
        document_title=f"Title {document_id}",
        grade=grade,
        subject="math",
        chapter="Chapter 1",
        lesson=lesson,
        topic="Topic A",
        page_number=1,
        chunk_id=cid,
        chunk_index=chunk_index,
        content_hash=content_hash,
        token_count=12,
        text=text,
    )


def test_persistent_local_qdrant_storage_survives_reopen(tmp_path: Path) -> None:
    storage_dir = tmp_path / "qdrant_persist"
    settings = _local_settings(storage_dir)

    chunk = _make_chunk(grade="grade2", document_id="doc-persist", text="14 + 25 = 39.")
    vec = _unit_vec(7)

    with QdrantVectorStore(settings=settings) as store1:
        connected, err = store1.check_connectivity()
        assert connected is True and err is None
        init_report = store1.initialize_collections()
        assert init_report.all_valid is True
        assert len(init_report.created) == 12
        res = store1.upsert_chunks(grade="grade2", chunks=[chunk], embeddings=[vec])
        assert res.upserted_count == 1
        assert store1.count_points(grade="grade2") == 1

    # Reopen from disk in a brand-new QdrantVectorStore instance to verify persistence.
    with QdrantVectorStore(settings=settings) as store2:
        assert store2.count_points(grade="grade2") == 1
        search_res = store2.search(grade="grade2", query_vector=vec, limit=3)
        assert len(search_res.hits) == 1
        assert search_res.hits[0].metadata.document_id == "doc-persist"
        assert search_res.hits[0].metadata.embedding_provider == "gemini"
        assert search_res.hits[0].metadata.embedding_model == "gemini-embedding-001"
        assert search_res.hits[0].metadata.embedding_dimension == 768

    assert storage_dir.exists()


def test_upsert_dedup_collision_count_and_delete(tmp_path: Path) -> None:
    settings = _local_settings(tmp_path / "qdrant_crud")
    with QdrantVectorStore(settings=settings) as store:
        store.initialize_collections()
        chunk = _make_chunk(grade="grade2", document_id="doc-a", text="2 + 3 = 5.")
        vec = _unit_vec(1)

        first = store.upsert_chunks(grade="grade2", chunks=[chunk], embeddings=[vec])
        assert first.upserted_count == 1
        assert first.skipped_duplicates == 0

        repeat = store.upsert_chunks(grade="grade2", chunks=[chunk], embeddings=[vec])
        assert repeat.upserted_count == 0
        assert repeat.skipped_duplicates == 1

        colliding = _make_chunk(
            grade="grade2",
            document_id="doc-unrelated",
            text="Different content",
            chunk_id_override=chunk.chunk_id,
        )
        with pytest.raises(VectorStoreError) as exc_info:
            store.upsert_chunks(grade="grade2", chunks=[colliding], embeddings=[_unit_vec(2)])
        assert exc_info.value.code == "POINT_ID_COLLISION"

        store.delete_document(grade="grade2", document_id="doc-a")
        assert store.count_points(grade="grade2") == 0


def test_upsert_rejects_mismatched_grade_dimension_and_model(tmp_path: Path) -> None:
    settings = _local_settings(tmp_path / "qdrant_mismatch")
    with QdrantVectorStore(settings=settings) as store:
        store.initialize_collections()

        wrong_grade_chunk = _make_chunk(grade="grade5", document_id="doc-g5", text="5 * 5 = 25.")
        with pytest.raises(GradeIsolationError) as exc_grade:
            store.upsert_chunks(grade="grade2", chunks=[wrong_grade_chunk], embeddings=[_unit_vec(0)])
        assert exc_grade.value.code == "GRADE_MISMATCH_ON_UPSERT"

        valid_chunk = _make_chunk(grade="grade2", document_id="doc-g2", text="1 + 1 = 2.")
        with pytest.raises(VectorStoreError) as exc_dim:
            store.upsert_chunks(grade="grade2", chunks=[valid_chunk], embeddings=[[1.0, 0.0]])
        assert exc_dim.value.code == "INVALID_VECTOR_DIMENSION"

        with pytest.raises(IncompatibleCollectionError) as exc_mod:
            store.upsert_chunks(
                grade="grade2",
                chunks=[valid_chunk],
                embeddings=[_unit_vec(0)],
                embedding_model="text-embedding-004",
            )
        assert exc_mod.value.code == "INCOMPATIBLE_EMBEDDING_MODEL"


def test_rejects_incompatible_collection_on_upsert_and_search(tmp_path: Path) -> None:
    client = QdrantClient(":memory:")
    prefix = "test_bad_col_"
    bad_name = resolve_collection_name("grade6", prefix=prefix)
    client.create_collection(
        collection_name=bad_name,
        vectors_config=VectorParams(size=128, distance=Distance.COSINE),
    )
    store = QdrantVectorStore(
        client=client,
        settings=_local_settings(tmp_path / "unused"),
        collection_prefix=prefix,
    )
    chunk = _make_chunk(grade="grade6", document_id="doc-6", text="Ratio 2:3")

    with pytest.raises(IncompatibleCollectionError) as exc_info:
        store.upsert_chunks(grade="grade6", chunks=[chunk], embeddings=[_unit_vec(0)])
    assert exc_info.value.code == "INCOMPATIBLE_COLLECTION"

    with pytest.raises(IncompatibleCollectionError):
        store.search(grade="grade6", query_vector=_unit_vec(0))


def test_server_mode_connectivity_failure_handled_cleanly() -> None:
    server_settings = Settings(
        _env_file=None,
        APP_ENV="test",
        QDRANT_MODE="server",
        QDRANT_URL="http://127.0.0.1:6333",
    )
    mock_client = MagicMock()
    mock_client.get_collections.side_effect = ConnectionError("connection refused")
    store = QdrantVectorStore(client=mock_client, settings=server_settings)

    ok, err = store.check_connectivity()
    assert ok is False
    assert "connection refused" in (err or "")


def test_rejects_invalid_grade_on_all_operations(tmp_path: Path) -> None:
    store = QdrantVectorStore(
        client=QdrantClient(":memory:"),
        settings=_local_settings(tmp_path / "unused"),
    )
    with pytest.raises(CollectionValidationError):
        store.search(grade="grade99", query_vector=_unit_vec(0))
    with pytest.raises(CollectionValidationError):
        store.count_points(grade="all")
    with pytest.raises(CollectionValidationError):
        store.delete_document(grade="grade0", document_id="doc-1")

