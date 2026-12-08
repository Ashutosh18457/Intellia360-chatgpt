"""Tests for Phase 4 duplicate, content-change, config-drift, and cross-grade detection."""

from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.ingestion.ingestion_result import IngestionError
from app.ingestion.ingestion_service import KnowledgeIngestionService
from app.rag.embedder import EmbeddingProvider
from app.rag.vector_store import QdrantVectorStore


class _DeterministicMockEmbedder(EmbeddingProvider):
    provider_name = "gemini"
    model_name = "gemini-embedding-001"
    dimension = 768

    def __init__(self) -> None:
        self.embed_calls = 0
        self.count_calls = 0

    def count_tokens(self, text: str) -> int:
        self.count_calls += 1
        return max(1, len(text.split()))

    def embed_documents(self, texts, *, batch_size=None, title=None):
        self.embed_calls += 1
        vectors = []
        for idx, _text in enumerate(texts):
            vec = np.zeros(self.dimension, dtype=np.float32)
            vec[idx % 32] = 1.0
            vectors.append(vec.tolist())
        return vectors

    def embed_document(self, text: str, *, title: str | None = None) -> list[float]:
        return self.embed_documents([text], title=title)[0]

    def embed_query(self, text):
        vec = np.zeros(self.dimension, dtype=np.float32)
        vec[0] = 1.0
        return vec.tolist()


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    params = {
        "_env_file": None,
        "APP_ENV": "test",
        "LOG_LEVEL": "WARNING",
        "QDRANT_MODE": "local",
        "QDRANT_LOCAL_PATH": str(tmp_path / "qdrant"),
        "DOCUMENT_REGISTRY_PATH": str(tmp_path / "registry" / "documents.db"),
    }
    params.update(overrides)
    return Settings(**params)


def _meta(grade: str = "grade4", doc_id: str = "g4-ratios", topic: str = "Ratios") -> dict[str, str]:
    return {
        "document_id": doc_id,
        "document_title": "Synthetic Grade 4 Math",
        "grade": grade,
        "subject": "math",
        "chapter": "Chapter 1",
        "lesson": "Lesson 1",
        "topic": topic,
    }


def test_unchanged_duplicate_skips_gemini_and_qdrant(tmp_path: Path) -> None:
    doc = tmp_path / "lesson.txt"
    doc.write_text("Fractions represent equal parts of a whole. 1/2 + 1/4 = 3/4.", encoding="utf-8")

    settings = _make_settings(tmp_path)
    embedder = _DeterministicMockEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)
    with QdrantVectorStore(settings=settings, collection_prefix="test_dup_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )

        first = service.ingest_document(doc, _meta(), dry_run=False)
        assert first.success is True
        assert first.action == "ingested"
        assert embedder.embed_calls == 1

        second = service.ingest_document(doc, _meta(), dry_run=False)
        assert second.success is True
        assert second.action == "skipped_duplicate"
        assert second.embedded_vectors == 0
        assert embedder.embed_calls == 1  # No extra embedding API call

        # Same content uploaded under a different document_id in the SAME grade also skips cleanly.
        third = service.ingest_document(doc, _meta(doc_id="g4-ratios-copy"), dry_run=False)
        assert third.action == "skipped_duplicate"
        assert embedder.embed_calls == 1


def test_modified_file_or_metadata_or_config_requires_replace_flag(tmp_path: Path) -> None:
    doc = tmp_path / "lesson.txt"
    doc.write_text("Perimeter of a rectangle is 2 * (length + width).", encoding="utf-8")

    settings = _make_settings(tmp_path)
    embedder = _DeterministicMockEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)
    with QdrantVectorStore(settings=settings, collection_prefix="test_upd_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        v1 = service.ingest_document(doc, _meta(), dry_run=False)
        assert v1.document_version == 1

        # 1. File content changed without --replace -> rejected cleanly
        doc.write_text("Updated: Perimeter = 2 * (length + width). Area = length * width.", encoding="utf-8")
        with pytest.raises(IngestionError) as exc_content:
            service.ingest_document(doc, _meta(), dry_run=False, replace=False)
        assert exc_content.value.code == "DOCUMENT_REQUIRES_REPLACE"

        # 2. Explicit replace=True updates to version 2
        v2 = service.ingest_document(doc, _meta(), dry_run=False, replace=True)
        assert v2.action == "replaced"
        assert v2.document_version == 2

        # 3. Config drift (CHUNK_SIZE changed) without replace -> rejected
        changed_cfg_settings = _make_settings(tmp_path, CHUNK_SIZE=150, CHUNK_OVERLAP=30)
        service_cfg = KnowledgeIngestionService(
            settings=changed_cfg_settings, registry=registry, vector_store=store, embedder=embedder
        )
        with pytest.raises(IngestionError) as exc_cfg:
            service_cfg.ingest_document(doc, _meta(), dry_run=False, replace=False)
        assert exc_cfg.value.code == "DOCUMENT_REQUIRES_REPLACE"


def test_identical_file_across_different_grades_remains_isolated(tmp_path: Path) -> None:
    doc = tmp_path / "shared_geometry.txt"
    doc.write_text("A triangle has 3 sides and interior angles summing to 180 degrees.", encoding="utf-8")

    settings = _make_settings(tmp_path)
    embedder = _DeterministicMockEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)
    with QdrantVectorStore(settings=settings, collection_prefix="test_cross_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )

        g4 = service.ingest_document(doc, _meta(grade="grade4", doc_id="geom-intro"), dry_run=False)
        g7 = service.ingest_document(doc, _meta(grade="grade7", doc_id="geom-intro"), dry_run=False)

        assert g4.action == "ingested" and g4.grade == "grade4"
        assert g7.action == "ingested" and g7.grade == "grade7"
        assert g7.other_grade_matches == ["grade4"]
        assert store.count_points(grade="grade4") >= 1
        assert store.count_points(grade="grade7") >= 1
        assert store.count_points(grade="grade5") == 0
