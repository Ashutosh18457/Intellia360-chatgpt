"""Tests for Phase 4 partial failures, atomic rollback, interrupted attempt reconciliation, and locks."""

from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from app.config import Settings
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.ingestion.ingestion_result import IngestionError
from app.ingestion.ingestion_service import KnowledgeIngestionService
from app.rag.embedder import EmbeddingAPIError, EmbeddingProvider
from app.rag.vector_store import QdrantVectorStore


class _PartialFailEmbedder(EmbeddingProvider):
    provider_name = "gemini"
    model_name = "gemini-embedding-001"
    dimension = 768

    def __init__(self, *, fail_on_call: int | None = None) -> None:
        self.calls = 0
        self.fail_on_call = fail_on_call

    def count_tokens(self, text: str) -> int:
        return max(1, len(text.split()))

    def embed_documents(self, texts, *, batch_size=None, title=None):
        self.calls += 1
        if self.fail_on_call is not None and self.calls == self.fail_on_call:
            raise EmbeddingAPIError(
                code="EMBEDDING_API_ERROR",
                message="Simulated batch-2 Gemini outage.",
            )
        vectors = []
        for idx, _ in enumerate(texts):
            vec = np.zeros(self.dimension, dtype=np.float32)
            vec[(idx + self.calls) % 64] = 1.0
            vectors.append(vec.tolist())
        return vectors

    def embed_document(self, text: str, *, title: str | None = None) -> list[float]:
        return self.embed_documents([text], title=title)[0]

    def embed_query(self, text):
        vec = np.zeros(self.dimension, dtype=np.float32)
        vec[0] = 1.0
        return vec.tolist()


def _make_multi_chunk_doc(path: Path, paragraphs: int = 8) -> Path:
    body = "\n\n".join(
        f"Paragraph {idx}: Grade 6 algebra lesson explaining variable expressions like {idx}x + 4 = {idx * 2 + 4}."
        for idx in range(1, paragraphs + 1)
    )
    path.write_text(body, encoding="utf-8")
    return path


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="test",
        LOG_LEVEL="WARNING",
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=str(tmp_path / "qdrant"),
        DOCUMENT_REGISTRY_PATH=str(tmp_path / "registry" / "documents.db"),
        CHUNK_SIZE=45,
        CHUNK_OVERLAP=10,
        EMBEDDING_BATCH_SIZE=2,
    )


def _meta(doc_id: str = "g6-alg") -> dict[str, str]:
    return {
        "document_id": doc_id,
        "document_title": "Synthetic Grade 6 Algebra",
        "grade": "grade6",
        "subject": "math",
        "chapter": "Chapter 1",
        "lesson": "Lesson 1",
        "topic": "Variables",
    }


def test_partial_embedding_failure_rolls_back_batch1_vectors_and_records_failed(tmp_path: Path) -> None:
    doc = _make_multi_chunk_doc(tmp_path / "alg.txt", paragraphs=6)
    settings = _settings(tmp_path)
    registry = SQLiteDocumentRegistry(settings=settings)
    embedder = _PartialFailEmbedder(fail_on_call=2)

    with QdrantVectorStore(settings=settings, collection_prefix="test_rec1_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        with pytest.raises(IngestionError) as exc_info:
            service.ingest_document(doc, _meta(), dry_run=False)

        assert exc_info.value.rollback_performed is True
        assert store.count_points(grade="grade6") == 0
        record = registry.get_document("grade6", "g6-alg")
        assert record is not None
        assert record.ingestion_status == "failed"
        assert record.indexed_vectors == 0
        assert "Simulated batch-2" in (record.error_summary or "")


def test_partial_qdrant_write_failure_rolls_back_first_batch(tmp_path: Path) -> None:
    doc = _make_multi_chunk_doc(tmp_path / "alg.txt", paragraphs=6)
    settings = _settings(tmp_path)
    registry = SQLiteDocumentRegistry(settings=settings)
    embedder = _PartialFailEmbedder()

    with QdrantVectorStore(settings=settings, collection_prefix="test_rec2_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        original_upsert = store.upsert_chunks
        call_count = {"n": 0}

        def flaky_upsert(**kwargs):
            call_count["n"] += 1
            if call_count["n"] == 2:
                raise RuntimeError("Simulated Qdrant disk full on batch 2")
            return original_upsert(**kwargs)

        with patch.object(store, "upsert_chunks", side_effect=flaky_upsert):
            with pytest.raises(IngestionError) as exc_info:
                service.ingest_document(doc, _meta(), dry_run=False)

        assert exc_info.value.rollback_performed is True
        assert store.count_points(grade="grade6") == 0
        record = registry.get_document("grade6", "g6-alg")
        assert record is not None and record.ingestion_status == "failed"


def test_partial_replacement_failure_preserves_prior_v1_vectors_and_registry(tmp_path: Path) -> None:
    doc = _make_multi_chunk_doc(tmp_path / "alg.txt", paragraphs=4)
    settings = _settings(tmp_path)
    registry = SQLiteDocumentRegistry(settings=settings)
    good_embedder = _PartialFailEmbedder()

    with QdrantVectorStore(settings=settings, collection_prefix="test_rec3_") as store:
        store.initialize_collections()
        service_v1 = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=good_embedder
        )
        v1 = service_v1.ingest_document(doc, _meta(), dry_run=False)
        assert v1.document_version == 1
        v1_count = v1.indexed_vectors

        # Modify content and trigger failure during v2 batch 2
        _make_multi_chunk_doc(doc, paragraphs=6)
        failing_embedder = _PartialFailEmbedder(fail_on_call=2)
        service_v2 = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=failing_embedder
        )
        with pytest.raises(IngestionError) as exc_info:
            service_v2.ingest_document(doc, _meta(), dry_run=False, replace=True)

        assert exc_info.value.rollback_performed is True
        # Previous v1 points must remain 100% intact and active; 0 v2 points remain.
        assert store.count_document_points(grade="grade6", document_id="g6-alg", document_version=1, active_only=True) == v1_count
        assert store.count_document_points(grade="grade6", document_id="g6-alg", document_version=2) == 0
        record = registry.get_document("grade6", "g6-alg")
        assert record is not None
        assert record.ingestion_status == "completed"
        assert record.document_version == 1
        assert record.indexed_vectors == v1_count


def test_reconcile_interrupted_attempt_cleans_staged_vectors(tmp_path: Path) -> None:
    doc = _make_multi_chunk_doc(tmp_path / "alg.txt", paragraphs=4)
    settings = _settings(tmp_path)
    registry = SQLiteDocumentRegistry(settings=settings)
    embedder = _PartialFailEmbedder()

    with QdrantVectorStore(settings=settings, collection_prefix="test_rec4_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        # Simulate crash partway through an ingestion attempt (staged inactive vectors left behind)
        _, _, chunks, raw_bytes = service._prepare_chunks(
            file_path=doc, metadata=service.settings and _meta_model(_meta()), page_overrides=[]  # type: ignore[arg-type]
        ) if False else (None, None, None, None)

    # Cleanly build chunks via pipeline to stage an interrupted attempt:
    from app.ingestion.pipeline import process_document

    processed = process_document(doc, _meta(), settings=settings)
    embeddings = embedder.embed_documents([c.text for c in processed.chunks])
    with QdrantVectorStore(settings=settings, collection_prefix="test_rec4_") as store:
        store.initialize_collections()
        registry.begin_ingestion(
            attempt_id="crashed-attempt-1",
            metadata=processed.metadata,
            source_filename=doc.name,
            file_hash="simulated-crash-hash",
            document_version=1,
            embedding_provider="gemini",
            embedding_model="gemini-embedding-001",
            embedding_dimension=768,
            processing_configuration={},
            is_replacement=False,
        )
        upsert = store.upsert_chunks(
            grade="grade6",
            chunks=processed.chunks,
            embeddings=embeddings,
            document_version=1,
            is_active=False,
            ingestion_attempt_id="crashed-attempt-1",
        )
        registry.update_attempt_points("crashed-attempt-1", upsert.point_ids)

        # Inactive staged points must never appear in active search!
        active_hits = store.search(grade="grade6", query_vector=embedder.embed_query("algebra"), active_only=True)
        assert active_hits.hits == []

        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        actions = service.reconcile_interrupted_ingestions()
        assert len(actions) == 1
        assert store.count_points(grade="grade6") == 0
        rec = registry.get_document("grade6", "g6-alg")
        assert rec is not None and rec.ingestion_status == "failed"


def test_local_qdrant_lock_surfaces_clear_error_when_held_open(tmp_path: Path) -> None:
    from app.rag.vector_store import VectorStoreError

    settings = _settings(tmp_path)
    with QdrantVectorStore(settings=settings, collection_prefix="test_lock_") as _holder:
        with pytest.raises(VectorStoreError) as exc_info:
            QdrantVectorStore(settings=settings, collection_prefix="test_lock_")
        assert exc_info.value.code == "QDRANT_STORAGE_LOCKED"
