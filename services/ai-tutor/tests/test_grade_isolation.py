"""Strict grade-isolation tests on persistent local Qdrant + Gemini embeddings."""

import hashlib
import math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import uuid

import pytest

from app.config import Settings, get_settings
from app.rag.collections import CollectionValidationError, resolve_collection_name
from app.rag.embedder import create_embedding_provider
from app.rag.vector_store import (
    GradeIsolationError,
    IncompatibleCollectionError,
    QdrantVectorStore,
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


def _deterministic_test_vector(text: str, dim: int = 768) -> list[float]:
    """Deterministic orthogonal-ish unit vector for offline structural isolation tests."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    raw = [((digest[i % len(digest)] - 127.5) / 127.5) for i in range(dim)]
    norm = math.sqrt(sum(v * v for v in raw))
    return [v / norm for v in raw]


def _build_chunk(
    *,
    grade: GradeId,
    document_id: str,
    title: str,
    lesson: str,
    topic: str,
    text: str,
    chunk_index: int = 0,
) -> KnowledgeChunk:
    content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    chunk_id = str(
        uuid.uuid5(uuid.NAMESPACE_URL, f"{grade}:{document_id}:1:{chunk_index}:{content_hash}")
    )
    return KnowledgeChunk(
        document_id=document_id,
        document_title=title,
        grade=grade,
        subject="math",
        chapter="Synthetic Chapter",
        lesson=lesson,
        topic=topic,
        page_number=1,
        chunk_id=chunk_id,
        chunk_index=chunk_index,
        content_hash=content_hash,
        token_count=24,
        text=text,
    )


def test_persistent_local_qdrant_grade_2_5_8_strict_isolation(tmp_path: Path) -> None:
    storage_dir = tmp_path / "qdrant_grade_iso"
    settings = _local_settings(storage_dir)

    shared_text = "Addition combines two quantities to find their total sum."
    g2_chunks = [
        _build_chunk(
            grade="grade2",
            document_id="g2-doc-1",
            title="Grade 2 Counting",
            lesson="g2-addition",
            topic="Two-digit addition",
            text="Grade 2 rule: Add tens and ones, such as 24 + 13 = 37.",
        ),
        _build_chunk(
            grade="grade2",
            document_id="g2-doc-shared",
            title="Grade 2 Shared Concept",
            lesson="g2-shared",
            topic="Addition meaning",
            text=shared_text,
        ),
    ]
    g5_chunks = [
        _build_chunk(
            grade="grade5",
            document_id="g5-doc-1",
            title="Grade 5 Fractions",
            lesson="g5-fractions",
            topic="Adding unlike fractions",
            text="Grade 5 rule: To add 1/3 + 1/4, find common denominator 12 to get 7/12.",
        ),
        _build_chunk(
            grade="grade5",
            document_id="g5-doc-shared",
            title="Grade 5 Shared Concept",
            lesson="g5-shared",
            topic="Addition meaning",
            text=shared_text,
        ),
    ]
    g8_chunks = [
        _build_chunk(
            grade="grade8",
            document_id="g8-doc-1",
            title="Grade 8 Algebra",
            lesson="g8-linear-eq",
            topic="Slope-intercept form",
            text="Grade 8 rule: A linear equation y = mx + b has slope m and y-intercept b.",
        ),
    ]

    with QdrantVectorStore(settings=settings) as store:
        store.initialize_collections()
        store.upsert_chunks(
            grade="grade2",
            chunks=g2_chunks,
            embeddings=[_deterministic_test_vector(c.text) for c in g2_chunks],
        )
        store.upsert_chunks(
            grade="grade5",
            chunks=g5_chunks,
            embeddings=[_deterministic_test_vector(c.text) for c in g5_chunks],
        )
        store.upsert_chunks(
            grade="grade8",
            chunks=g8_chunks,
            embeddings=[_deterministic_test_vector(c.text) for c in g8_chunks],
        )

        q_algebra = _deterministic_test_vector(g8_chunks[0].text)
        g2_res = store.search(grade="grade2", query_vector=q_algebra, limit=5)
        assert all(hit.metadata.grade == "grade2" for hit in g2_res.hits)
        assert all("y = mx + b" not in hit.metadata.text for hit in g2_res.hits)

        g8_res = store.search(grade="grade8", query_vector=q_algebra, limit=5)
        assert len(g8_res.hits) == 1
        assert g8_res.hits[0].metadata.grade == "grade8"
        assert g8_res.hits[0].metadata.document_id == "g8-doc-1"

        q_shared = _deterministic_test_vector(shared_text)
        g2_shared = store.search(grade="grade2", query_vector=q_shared, limit=5)
        g5_shared = store.search(grade="grade5", query_vector=q_shared, limit=5)
        assert all(hit.metadata.grade == "grade2" for hit in g2_shared.hits)
        assert all(hit.metadata.grade == "grade5" for hit in g5_shared.hits)
        assert g2_shared.hits[0].metadata.document_id == "g2-doc-shared"
        assert g5_shared.hits[0].metadata.document_id == "g5-doc-shared"

        assert store.search(grade="grade10", query_vector=q_algebra, limit=5).hits == []

        store.delete_document(grade="grade2", document_id="g2-doc-shared")
        assert store.count_points(grade="grade2") == 1
        assert store.count_points(grade="grade5") == 2
        assert store.count_points(grade="grade8") == 1


def test_real_gemini_embeddings_with_persistent_local_qdrant_grade_isolation(tmp_path: Path) -> None:
    """End-to-end Grade 2/5/8 isolation test using live Gemini Embedding API + persistent Qdrant."""
    live = get_settings()
    if not live.GEMINI_API_KEY or not live.GEMINI_API_KEY.get_secret_value().strip():
        pytest.skip("GEMINI_API_KEY is not configured; skipping live Gemini + Qdrant isolation test.")

    provider = create_embedding_provider(live)
    storage_dir = tmp_path / "qdrant_live_gemini"
    settings = live.model_copy(
        update={
            "QDRANT_MODE": "local",
            "QDRANT_LOCAL_PATH": str(storage_dir),
        }
    )

    g2_chunk = _build_chunk(
        grade="grade2",
        document_id="live-g2-doc",
        title="Grade 2 Counting",
        lesson="g2-tens-ones",
        topic="Place Value",
        text="In Grade 2, the number 45 has 4 tens and 5 ones.",
    )
    g8_chunk = _build_chunk(
        grade="grade8",
        document_id="live-g8-doc",
        title="Grade 8 Slope",
        lesson="g8-slope",
        topic="Linear Equations",
        text="In Grade 8, the slope-intercept form of a line is y = mx + b.",
    )

    with QdrantVectorStore(settings=settings) as store:
        store.initialize_collections()
        store.upsert_chunks(
            grade="grade2",
            chunks=[g2_chunk],
            embeddings=provider.embed_documents([g2_chunk.text], title=g2_chunk.document_title),
        )
        store.upsert_chunks(
            grade="grade8",
            chunks=[g8_chunk],
            embeddings=provider.embed_documents([g8_chunk.text], title=g8_chunk.document_title),
        )

        q_slope = provider.embed_query("What is the slope-intercept equation y = mx + b?")
        g2_hits = store.search(grade="grade2", query_vector=q_slope, limit=5)
        assert all(h.metadata.grade == "grade2" for h in g2_hits.hits)
        assert all("y = mx + b" not in h.metadata.text for h in g2_hits.hits)

        g8_hits = store.search(grade="grade8", query_vector=q_slope, limit=5)
        assert len(g8_hits.hits) == 1
        assert g8_hits.hits[0].metadata.grade == "grade8"
        assert g8_hits.hits[0].metadata.document_id == "live-g8-doc"


def test_fail_closed_when_retrieved_payload_is_tampered_missing_or_mixed_model(
    tmp_path: Path,
) -> None:
    leaked_chunk = _build_chunk(
        grade="grade8",
        document_id="tampered-doc",
        title="Tampered",
        lesson="g8-alg",
        topic="Algebra",
        text="Secret grade 8 text",
    )
    tampered_payload = {
        **leaked_chunk.model_dump(),
        "embedding_provider": "gemini",
        "embedding_model": "gemini-embedding-001",
        "embedding_dimension": 768,
        "indexed_at": "2026-12-05T00:00:00+00:00",
    }

    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True
    mock_client.get_collection.return_value = SimpleNamespace(
        config=SimpleNamespace(
            params=SimpleNamespace(vectors=SimpleNamespace(size=768, distance="Cosine"))
        ),
        points_count=1,
    )
    mock_client.scroll.return_value = ([], None)
    mock_client.query_points.return_value = SimpleNamespace(
        points=[SimpleNamespace(id=leaked_chunk.chunk_id, score=0.95, payload=tampered_payload)]
    )

    store = QdrantVectorStore(client=mock_client, settings=_local_settings(tmp_path / "unused"))
    q_vec = [1.0] + [0.0] * 767

    with pytest.raises(GradeIsolationError) as exc_leak:
        store.search(grade="grade2", query_vector=q_vec, limit=5)
    assert exc_leak.value.code == "CROSS_GRADE_METADATA_LEAK"

    # Mixed embedding model inside grade2 response must also fail closed.
    mixed_payload = {
        **leaked_chunk.model_copy(update={"grade": "grade2"}).model_dump(),
        "embedding_provider": "gemini",
        "embedding_model": "other-model",
        "embedding_dimension": 768,
        "indexed_at": "2026-12-05T00:00:00+00:00",
    }
    mock_client.query_points.return_value = SimpleNamespace(
        points=[SimpleNamespace(id=leaked_chunk.chunk_id, score=0.95, payload=mixed_payload)]
    )
    with pytest.raises(IncompatibleCollectionError) as exc_mixed:
        store.search(grade="grade2", query_vector=q_vec, limit=5)
    assert exc_mixed.value.code == "INCOMPATIBLE_POINT_EMBEDDING"

    mock_client.query_points.return_value = SimpleNamespace(
        points=[SimpleNamespace(id=leaked_chunk.chunk_id, score=0.95, payload=None)]
    )
    with pytest.raises(GradeIsolationError) as exc_missing:
        store.search(grade="grade2", query_vector=q_vec, limit=5)
    assert exc_missing.value.code == "MISSING_PAYLOAD_METADATA"


def test_invalid_grade_rejected_before_search_or_upsert(tmp_path: Path) -> None:
    store = QdrantVectorStore(client=MagicMock(), settings=_local_settings(tmp_path / "unused"))
    with pytest.raises(CollectionValidationError):
        resolve_collection_name("grade13")
    with pytest.raises(CollectionValidationError):
        store.search(grade="grade0", query_vector=[1.0] + [0.0] * 767)

