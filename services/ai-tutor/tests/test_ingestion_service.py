"""End-to-end tests for Phase 4 ingestion, dry-run mode, multi-lesson metadata, deletion, and live Gemini."""

import json
import os
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from app.config import Settings
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.ingestion.ingestion_result import IngestionError
from app.ingestion.ingestion_service import KnowledgeIngestionService
from app.rag.embedder import EmbeddingProvider, create_embedding_provider
from app.rag.vector_store import QdrantVectorStore
from app.schemas.ingestion import DryRunReport, PageLessonMapping

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class _SpyEmbedder(EmbeddingProvider):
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
        for idx, _ in enumerate(texts):
            vec = np.zeros(self.dimension, dtype=np.float32)
            vec[(idx % 64)] = 1.0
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


def test_dry_run_makes_zero_gemini_calls_and_zero_db_writes(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    spy_embedder = _SpyEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)
    with QdrantVectorStore(settings=settings, collection_prefix="test_dry_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=spy_embedder
        )

        # Even without GEMINI_API_KEY configured, dry-run must never fail on API key.
        with patch("app.ingestion.ingestion_service.create_embedding_provider") as factory_mock:
            report = service.ingest_document(
                FIXTURES / "sample_math_grade5.pdf",
                {
                    "document_id": "g5-sample-pdf",
                    "document_title": "Synthetic Grade 5 PDF",
                    "grade": "grade5",
                    "subject": "math",
                    "chapter": "Chapter 2",
                    "lesson": "Lesson 1",
                    "topic": "Fractions",
                },
                dry_run=True,
            )

        assert isinstance(report, DryRunReport)
        assert report.dry_run is True
        assert report.action == "create"
        assert report.token_count_source == "local_hf_tokenizer_estimate"
        assert report.gemini_embedding_api_called is False
        assert report.gemini_native_token_counts_called is False
        assert report.registry_modified is False
        assert report.vector_store_modified is False
        assert spy_embedder.embed_calls == 0
        assert spy_embedder.count_calls == 0
        factory_mock.assert_not_called()
        assert registry.list_documents() == []
        assert store.count_points(grade="grade5") == 0


def test_multi_lesson_page_overrides_and_manifest_assign_distinct_lesson_metadata(tmp_path: Path) -> None:
    multi_page_txt = tmp_path / "multi_lesson.txt"
    multi_page_txt.write_text(
        "Lesson one covers whole number addition such as 12 + 15 = 27.\f"
        "Lesson two covers whole number subtraction such as 27 - 15 = 12.",
        encoding="utf-8",
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "file_path": "multi_lesson.txt",
                "metadata": {
                    "document_id": "g3-multi-lesson",
                    "document_title": "Grade 3 Arithmetic Unit",
                    "grade": "grade3",
                    "subject": "math",
                    "chapter": "Chapter 1",
                    "lesson": "Lesson 1: Addition",
                    "topic": "Addition Basics",
                },
                "page_overrides": [
                    {
                        "start_page": 2,
                        "end_page": 2,
                        "lesson": "Lesson 2: Subtraction",
                        "topic": "Subtraction Basics",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    settings = _make_settings(tmp_path)
    embedder = _SpyEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)
    with QdrantVectorStore(settings=settings, collection_prefix="test_multi_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        res = service.ingest_manifest(manifest_path, dry_run=False)
        assert res.success is True
        assert res.total_pages == 2
        assert res.indexed_vectors == 2

        search_all = store.search(grade="grade3", query_vector=embedder.embed_query("math"), limit=10)
        by_page = {hit.metadata.page_number: hit.metadata for hit in search_all.hits}
        assert by_page[1].lesson == "Lesson 1: Addition"
        assert by_page[1].topic == "Addition Basics"
        assert by_page[2].lesson == "Lesson 2: Subtraction"
        assert by_page[2].topic == "Subtraction Basics"

        # Page override exceeding document page count must be rejected.
        with pytest.raises(Exception):
            service.ingest_document(
                multi_page_txt,
                {
                    "document_id": "bad-override",
                    "document_title": "Bad",
                    "grade": "grade3",
                    "subject": "math",
                    "chapter": "C1",
                    "lesson": "L1",
                    "topic": "T1",
                },
                page_overrides=[PageLessonMapping(start_page=3, end_page=4, lesson="Lesson 3")],
                dry_run=True,
            )


def test_ingestion_replacement_and_grade_scoped_deletion_preserve_other_docs_and_grades(tmp_path: Path) -> None:
    doc_a = tmp_path / "doc_a.md"
    doc_b = tmp_path / "doc_b.txt"
    doc_c = tmp_path / "doc_c.txt"
    doc_a.write_text("# Algebra Intro\n\nSolve 2x + 3 = 11 for x = 4.", encoding="utf-8")
    doc_b.write_text("Linear equations graph straight lines on coordinate planes.", encoding="utf-8")
    doc_c.write_text("Grade 2 counting by twos: 2, 4, 6, 8, 10.", encoding="utf-8")

    settings = _make_settings(tmp_path)
    embedder = _SpyEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)
    with QdrantVectorStore(settings=settings, collection_prefix="test_del_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )

        service.ingest_document(
            doc_a,
            {
                "document_id": "doc-a",
                "document_title": "Algebra Intro",
                "grade": "grade8",
                "subject": "math",
                "chapter": "Chapter 1",
                "lesson": "Lesson 1",
                "topic": "Linear Equations",
            },
            dry_run=False,
        )
        service.ingest_document(
            doc_b,
            {
                "document_id": "doc-b",
                "document_title": "Graphing Lines",
                "grade": "grade8",
                "subject": "math",
                "chapter": "Chapter 2",
                "lesson": "Lesson 1",
                "topic": "Graphs",
            },
            dry_run=False,
        )
        service.ingest_document(
            doc_c,
            {
                "document_id": "doc-a",  # Same document_id in grade2 must survive deletion in grade8
                "document_title": "Skip Counting",
                "grade": "grade2",
                "subject": "math",
                "chapter": "Chapter 1",
                "lesson": "Lesson 1",
                "topic": "Counting",
            },
            dry_run=False,
        )

        # Replace doc-a in grade8
        doc_a.write_text("# Algebra Intro\n\nSolve 3x + 3 = 15 so x = 4.", encoding="utf-8")
        rep = service.ingest_document(
            doc_a,
            {
                "document_id": "doc-a",
                "document_title": "Algebra Intro",
                "grade": "grade8",
                "subject": "math",
                "chapter": "Chapter 1",
                "lesson": "Lesson 1",
                "topic": "Linear Equations",
            },
            dry_run=False,
            replace=True,
        )
        assert rep.document_version == 2
        assert store.count_document_points(grade="grade8", document_id="doc-a", document_version=1) == 0
        assert store.count_document_points(grade="grade8", document_id="doc-a", document_version=2) == rep.indexed_vectors

        # Unconfirmed delete must be rejected.
        with pytest.raises(IngestionError) as exc_del:
            service.delete_document(grade="grade8", document_id="doc-a", confirm=False)
        assert exc_del.value.code == "DELETION_CONFIRMATION_REQUIRED"

        # Confirmed delete removes only doc-a in grade8, preserving doc-b in grade8 and doc-a in grade2.
        deleted = service.delete_document(grade="grade8", document_id="doc-a", confirm=True)
        assert deleted.success is True
        assert deleted.registry_record_removed is True
        assert store.count_document_points(grade="grade8", document_id="doc-a") == 0
        assert store.count_document_points(grade="grade8", document_id="doc-b") >= 1
        assert store.count_document_points(grade="grade2", document_id="doc-a") >= 1
        assert registry.get_document("grade2", "doc-a") is not None
        assert registry.get_document("grade8", "doc-a") is None


def test_live_gemini_synthetic_ingestion_lifecycle_and_health_check(tmp_path: Path) -> None:
    """Live synthetic Phase 4 check against real Gemini Embedding API into isolated tmp_path storage."""
    live_settings = Settings(
        APP_ENV="test",
        LOG_LEVEL="WARNING",
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=str(tmp_path / "qdrant"),
        DOCUMENT_REGISTRY_PATH=str(tmp_path / "registry" / "documents.db"),
    )
    if (
        live_settings.GEMINI_API_KEY is None
        or not live_settings.GEMINI_API_KEY.get_secret_value().strip()
        or os.getenv("SKIP_LIVE_GEMINI_TESTS") == "1"
    ):
        pytest.skip("GEMINI_API_KEY not configured for live Gemini ingestion verification.")

    synthetic_doc = tmp_path / "synthetic_fractions.txt"
    synthetic_doc.write_text(
        "Synthetic Grade 5 Math: Adding Unlike Fractions. Find the least common denominator before adding numerators. "
        "For example, 1/2 + 1/3 = 3/6 + 2/6 = 5/6.",
        encoding="utf-8",
    )

    embedder = create_embedding_provider(live_settings)
    registry = SQLiteDocumentRegistry(settings=live_settings)
    meta = {
        "document_id": "synthetic-live-g5",
        "document_title": "Synthetic Live Fractions Lesson",
        "grade": "grade5",
        "subject": "math",
        "chapter": "Chapter 3",
        "lesson": "Lesson 1",
        "topic": "Unlike Fractions",
    }

    with QdrantVectorStore(settings=live_settings, collection_prefix="test_live_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=live_settings, registry=registry, vector_store=store, embedder=embedder
        )

        # 1. Dry-run
        preview = service.ingest_document(synthetic_doc, meta, dry_run=True)
        assert isinstance(preview, DryRunReport)
        assert preview.gemini_embedding_api_called is False

        # 2. Live execute with real Gemini embeddings + native count_tokens
        res = service.ingest_document(synthetic_doc, meta, dry_run=False)
        assert res.success is True
        assert res.action == "ingested"
        assert res.embedding_dimension == 768
        assert res.token_count_source == "gemini_native"
        assert res.gemini_native_token_counts_checked is True
        assert res.indexed_vectors >= 1

        # 3. Duplicate check skips live API call
        dup_res = service.ingest_document(synthetic_doc, meta, dry_run=False)
        assert dup_res.action == "skipped_duplicate"

        # 4. Replacement with updated synthetic content
        synthetic_doc.write_text(
            "Synthetic Grade 5 Math Updated: Subtracting Unlike Fractions. Convert both fractions to a common denominator "
            "and subtract numerators: 3/4 - 1/2 = 3/4 - 2/4 = 1/4.",
            encoding="utf-8",
        )
        rep = service.ingest_document(synthetic_doc, meta, dry_run=False, replace=True)
        assert rep.action == "replaced"
        assert rep.document_version == 2

        # 5. Query with real query embedding inside grade5 only
        q_vec = embedder.embed_query("How do you subtract fractions with unlike denominators?")
        hits = store.search(grade="grade5", query_vector=q_vec, limit=3)
        assert len(hits.hits) >= 1
        assert hits.hits[0].metadata.document_version == 2

        # 6. Confirmed deletion removes test points cleanly
        del_res = service.delete_document(grade="grade5", document_id="synthetic-live-g5", confirm=True)
        assert del_res.success is True
        assert store.count_points(grade="grade5") == 0
