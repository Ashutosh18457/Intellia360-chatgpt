"""Unit tests for Phase 5 GradeIsolatedRetriever orchestration, abstention, and error isolation."""

from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from app.config import Settings
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.ingestion.ingestion_service import KnowledgeIngestionService
from app.ingestion.pipeline import process_document
from app.rag.embedder import EmbeddingAPIError, EmbeddingProvider
from app.rag.retriever import GradeIsolatedRetriever, RetrievalValidationError
from app.rag.vector_store import QdrantVectorStore
from app.schemas.retrieval import RetrievalRequest


class _ControllableMockEmbedder(EmbeddingProvider):
    provider_name = "gemini"
    model_name = "gemini-embedding-001"
    dimension = 768

    def __init__(self, *, fail_query_with: Exception | None = None) -> None:
        self.query_calls = 0
        self.fail_query_with = fail_query_with

    def count_tokens(self, text: str) -> int:
        return max(1, len(text.split()))

    def _encode(self, text: str) -> list[float]:
        lowered = text.lower()
        vec = np.zeros(self.dimension, dtype=np.float64)
        if "fraction" in lowered or "1/2" in lowered or "3/4" in lowered:
            vec[0] = 1.0
        elif "slope" in lowered or "2x" in lowered:
            vec[1] = 1.0
        elif "quantum" in lowered or "pizza" in lowered or "unrelated" in lowered:
            vec[10] = 1.0
        else:
            vec[2] = 1.0
        return (vec / np.linalg.norm(vec)).tolist()

    def embed_document(self, text: str, *, title: str | None = None) -> list[float]:
        return self._encode(text)

    def embed_documents(self, texts, *, batch_size=None, title=None):
        return [self._encode(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        self.query_calls += 1
        if self.fail_query_with is not None:
            raise self.fail_query_with
        return self._encode(text)


def _settings(tmp_path: Path, **overrides) -> Settings:
    params = {
        "_env_file": None,
        "APP_ENV": "test",
        "LOG_LEVEL": "WARNING",
        "QDRANT_MODE": "local",
        "QDRANT_LOCAL_PATH": str(tmp_path / "qdrant"),
        "DOCUMENT_REGISTRY_PATH": str(tmp_path / "registry" / "documents.db"),
        "RETRIEVAL_MIN_SCORE": 0.60,
    }
    params.update(overrides)
    return Settings(**params)


def test_empty_knowledge_base_abstains_without_gemini_call(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    registry = SQLiteDocumentRegistry(settings=settings)  # Initialized, 0 documents
    embedder = _ControllableMockEmbedder()

    with QdrantVectorStore(settings=settings, collection_prefix="test_ret_empty_") as store:
        store.initialize_collections()
        retriever = GradeIsolatedRetriever(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        resp = retriever.retrieve(
            RetrievalRequest(question="What is 1/2 + 1/4?", verified_selected_grade=5)
        )

    assert resp.status == "knowledge_base_empty"
    assert resp.citations == []
    assert resp.context == ""
    assert embedder.query_calls == 0


def test_grade_isolated_success_and_insufficient_context(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    registry = SQLiteDocumentRegistry(settings=settings)
    embedder = _ControllableMockEmbedder()
    doc = tmp_path / "g5_fractions.txt"
    doc.write_text("Synthetic Grade 5 Fractions: To add 1/2 + 1/4, convert 1/2 = 2/4.", encoding="utf-8")

    with QdrantVectorStore(settings=settings, collection_prefix="test_ret_ok_") as store:
        store.initialize_collections()
        ingestion = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        ingestion.ingest_document(
            doc,
            {
                "document_id": "g5-frac",
                "document_title": "Grade 5 Fractions",
                "grade": "grade5",
                "subject": "math",
                "chapter": "Chapter 2",
                "lesson": "Lesson 1",
                "topic": "Fractions",
            },
            dry_run=False,
        )

        retriever = GradeIsolatedRetriever(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )

        # Relevant query in Grade 5 succeeds with citations & context
        ok = retriever.retrieve(
            RetrievalRequest(
                question="How do I add fractions like 1/2 + 1/4?",
                verified_selected_grade=5,
                subject="math",
                lesson="Lesson 1",
            )
        )
        assert ok.status == "success"
        assert ok.accepted_chunk_count == 1
        assert len(ok.citations) == 1
        assert ok.citations[0].document_id == "g5-frac"
        assert "Grade 5 Fractions" in ok.context

        # Irrelevant query returns insufficient_context (cosine similarity = 0.0 < 0.60)
        low = retriever.retrieve(
            RetrievalRequest(
                question="Explain unrelated quantum gravity theory",
                verified_selected_grade=5,
            )
        )
        assert low.status == "insufficient_context"
        assert low.citations == []
        assert low.context == ""
        assert low.candidate_count >= 1
        assert low.rejected_chunk_count == low.candidate_count


def test_registry_gemini_and_qdrant_failures_report_distinct_statuses(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    # 1. Registry not initialized fails closed with registry_unavailable
    uninit_registry = SQLiteDocumentRegistry(settings=settings, create_if_missing=False)
    unreg_embedder = _ControllableMockEmbedder()
    with QdrantVectorStore(settings=settings, collection_prefix="test_ret_err_") as store:
        store.initialize_collections()
        ret_unreg = GradeIsolatedRetriever(
            settings=settings,
            registry=uninit_registry,
            vector_store=store,
            embedder=unreg_embedder,
        )
        r_reg = ret_unreg.retrieve(RetrievalRequest(question="What is 1/2?", verified_selected_grade=5))
        assert r_reg.status == "registry_unavailable"
        assert unreg_embedder.query_calls == 0

        # Now initialize registry & ingest 1 doc so subsequent calls exercise embedder/Qdrant paths
        registry = SQLiteDocumentRegistry(settings=settings)
        doc = tmp_path / "doc.txt"
        doc.write_text("Synthetic Grade 5 fractions lesson content.", encoding="utf-8")
        KnowledgeIngestionService(
            settings=settings,
            registry=registry,
            vector_store=store,
            embedder=_ControllableMockEmbedder(),
        ).ingest_document(
            doc,
            {
                "document_id": "g5-d1",
                "document_title": "G5 Math",
                "grade": "grade5",
                "subject": "math",
                "chapter": "C1",
                "lesson": "L1",
                "topic": "Fractions",
            },
            dry_run=False,
        )

        # 2. Gemini API failure returns embedding_error (never falls back to another provider)
        failing_embedder = _ControllableMockEmbedder(
            fail_query_with=EmbeddingAPIError(code="EMBEDDING_RATE_LIMITED", message="HTTP 429")
        )
        ret_emb = GradeIsolatedRetriever(
            settings=settings, registry=registry, vector_store=store, embedder=failing_embedder
        )
        r_emb = ret_emb.retrieve(RetrievalRequest(question="Fractions question", verified_selected_grade=5))
        assert r_emb.status == "embedding_error"
        assert r_emb.error_code == "EMBEDDING_RATE_LIMITED"

        # 3. Qdrant failure returns retrieval_error
        ret_qd = GradeIsolatedRetriever(
            settings=settings,
            registry=registry,
            vector_store=store,
            embedder=_ControllableMockEmbedder(),
        )
        with patch.object(store, "search", side_effect=RuntimeError("Qdrant connection reset")):
            r_qd = ret_qd.retrieve(RetrievalRequest(question="Fractions question", verified_selected_grade=5))
        assert r_qd.status == "retrieval_error"

        # 4. Raw dict with invalid grade raises RetrievalValidationError
        with pytest.raises(RetrievalValidationError):
            ret_qd.retrieve({"question": "What is 1/2?", "verified_selected_grade": 99})
