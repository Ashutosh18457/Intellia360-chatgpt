"""Phase 7.2 unit tests for fail-closed production dataset tier enforcement."""

import hashlib
from pathlib import Path
import sqlite3
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from qdrant_client.models import PointStruct

from app.config import Settings
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.main import create_app
from app.rag.collections import resolve_collection_name
from app.rag.embedder import EmbeddingProvider
from app.rag.retriever import GradeIsolatedRetriever
from app.rag.vector_store import GradeIsolationError, QdrantVectorStore
from app.schemas.knowledge import DocumentMetadataInput, KnowledgeChunk
from app.schemas.retrieval import RetrievalRequest


class _MockTierEmbedder(EmbeddingProvider):
    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return "gemini-embedding-001"

    @property
    def dimension(self) -> int:
        return 768

    def count_tokens(self, text: str) -> int:
        return max(1, len(text.split()))

    def embed_document(self, text: str, *, title: str | None = None) -> list[float]:
        vec = [0.0] * 768
        vec[0] = 1.0
        return vec

    def embed_documents(self, texts, *, batch_size: int | None = None, title: str | None = None):
        return [self.embed_document(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        vec = [0.0] * 768
        vec[0] = 1.0
        return vec


def _make_settings(
    tmp_path: Path,
    *,
    app_env: str = "production",
    allow_non_prod: bool | None = None,
) -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV=app_env,  # type: ignore[arg-type]
        LOG_LEVEL="WARNING",
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=str(tmp_path / "qdrant"),
        DOCUMENT_REGISTRY_PATH=str(tmp_path / "registry" / "documents.db"),
        GEMINI_API_KEY="AIzaTestDummyKeyForOfflineTestsOnly123",
        AI_SERVICE_SHARED_SECRET="test-internal-shared-secret-32-bytes-minimum",
        ALLOW_NON_PRODUCTION_DATASETS=allow_non_prod,
        RETRIEVAL_MIN_SCORE=0.65,
    )


def _seed_doc(
    registry: SQLiteDocumentRegistry,
    *,
    doc_id: str,
    grade: str = "grade1",
    dataset_tier: str = "production",
    explicit_tier: bool = True,
    approve_production: bool = False,
) -> None:
    meta_kwargs: dict[str, object] = {
        "document_id": doc_id,
        "document_title": f"Title {doc_id}",
        "grade": grade,
        "subject": "math",
        "chapter": "Chapter 1",
        "lesson": "Lesson 1",
        "topic": "Addition",
    }
    if explicit_tier:
        meta_kwargs["dataset_tier"] = dataset_tier
    meta = DocumentMetadataInput(**meta_kwargs)  # type: ignore[arg-type]
    registry.begin_ingestion(
        attempt_id=f"att-{doc_id}",
        metadata=meta,
        source_filename=f"{doc_id}.pdf",
        file_hash=hashlib.sha256(doc_id.encode("utf-8")).hexdigest(),
        document_version=1,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        processing_configuration={},
        is_replacement=False,
        approve_production=approve_production,
    )
    registry.complete_ingestion(
        attempt_id=f"att-{doc_id}",
        grade=grade,  # type: ignore[arg-type]
        document_id=doc_id,
        total_pages=1,
        total_chunks=1,
        indexed_vectors=1,
    )


def test_production_env_rejects_allow_non_production_datasets_flag(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="ALLOW_NON_PRODUCTION_DATASETS cannot be enabled"):
        _make_settings(tmp_path, app_env="production", allow_non_prod=True)


def test_production_registry_positive_allowlist_and_legacy_rejection(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, app_env="production")
    registry = SQLiteDocumentRegistry(settings=settings)
    _seed_doc(registry, doc_id="doc-dev", dataset_tier="development")
    _seed_doc(registry, doc_id="doc-test", dataset_tier="test")
    # Default omitted dataset_tier (even with approve_production=True) & unapproved 'production' MUST remain unverified!
    _seed_doc(registry, doc_id="doc-default-omitted", explicit_tier=False, approve_production=True)
    _seed_doc(registry, doc_id="doc-prod-unapproved", dataset_tier="production", approve_production=False)
    _seed_doc(registry, doc_id="doc-prod", dataset_tier="production", approve_production=True)

    assert registry.get_document("grade1", "doc-default-omitted").dataset_tier_verified is False  # type: ignore[union-attr]
    assert registry.get_document("grade1", "doc-prod-unapproved").dataset_tier_verified is False  # type: ignore[union-attr]
    assert registry.get_document("grade1", "doc-prod").dataset_tier_verified is True  # type: ignore[union-attr]

    # Simulate legacy unclassified row defaulted silently to 'production' (dataset_tier_verified = 0)
    with sqlite3.connect(str(registry.db_path)) as conn:
        conn.execute(
            """
            INSERT INTO documents (
                grade, document_id, document_title, source_filename, file_hash,
                subject, chapter, lesson, topic, dataset_tier, dataset_tier_verified,
                document_version, embedding_provider, embedding_model, embedding_dimension,
                processing_configuration_json, total_pages, total_chunks, indexed_vectors,
                ingestion_status, created_at, updated_at
            ) VALUES (
                'grade1', 'doc-legacy-unverified', 'Legacy Doc', 'legacy.pdf', 'hash-leg',
                'math', 'C1', 'L1', 'T1', 'production', 0,
                1, 'gemini', 'gemini-embedding-001', 768, '{}', 1, 1, 1,
                'completed', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
            )
            """
        )

    versions = registry.get_authoritative_active_versions("grade1")
    tiers = registry.get_authoritative_active_tiers("grade1")
    assert versions == {"doc-prod": 1}
    assert tiers == {"doc-prod": "production"}

    # Production-only policy simulated via ALLOW_NON_PRODUCTION_DATASETS=False in dev also rejects unverified 'production'
    strict_dev_settings = _make_settings(tmp_path, app_env="development", allow_non_prod=False)
    strict_dev_registry = SQLiteDocumentRegistry(settings=strict_dev_settings)
    strict_versions = strict_dev_registry.get_authoritative_active_versions("grade1")
    assert strict_versions == {"doc-prod": 1}

    # Unverified legacy/default rows remain excluded in production until explicitly approved
    assert "doc-default-omitted" not in registry.get_authoritative_active_versions("grade1")
    assert "doc-prod-unapproved" not in registry.get_authoritative_active_versions("grade1")
    assert "doc-legacy-unverified" not in registry.get_authoritative_active_versions("grade1")

    # Explicit admin approval promotes only explicitly approved documents
    registry.approve_document_dataset_tier(
        grade="grade1", document_id="doc-legacy-unverified", dataset_tier="production"
    )
    assert registry.get_authoritative_active_versions("grade1") == {
        "doc-prod": 1,
        "doc-legacy-unverified": 1,
    }


def test_vector_store_and_retriever_fail_closed_on_tier_mismatch_or_missing_tier(
    tmp_path: Path,
) -> None:
    dev_settings = _make_settings(tmp_path, app_env="development")
    prod_settings = _make_settings(tmp_path, app_env="production")
    embedder = _MockTierEmbedder()
    registry = SQLiteDocumentRegistry(settings=prod_settings)

    with QdrantVectorStore(settings=prod_settings) as store:
        store.initialize_collections()

        text = "2 + 3 = 5. Addition puts numbers together."
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        _seed_doc(registry, doc_id="grade1-dev-only", grade="grade1", dataset_tier="development")
        chunk = KnowledgeChunk(
            document_id="grade1-dev-only",
            document_title="Grade 1 Dev Math",
            grade="grade1",
            subject="math",
            chapter="Chapter 1",
            lesson="Lesson 1",
            topic="Addition",
            page_number=1,
            chunk_id=str(uuid.uuid5(uuid.NAMESPACE_URL, "grade1:grade1-dev-only:0")),
            chunk_index=0,
            content_hash=content_hash,
            token_count=10,
            text=text,
            content_audience="student",
            dataset_tier="development",
        )
        store.upsert_chunks(
            grade="grade1",
            chunks=[chunk],
            embeddings=[embedder.embed_document(text)],
            document_version=1,
            is_active=True,
        )

        # 1. Production retriever sees empty allowed KB & avoids embedding calls
        prod_retriever = GradeIsolatedRetriever(
            settings=prod_settings,
            registry=registry,
            vector_store=store,
            embedder=embedder,
        )
        r_prod = prod_retriever.retrieve(
            RetrievalRequest(question="What is 2 + 3?", verified_selected_grade=1)
        )
        assert r_prod.status == "knowledge_base_empty"
        assert r_prod.citations == []

        # 2. Direct vector search under production settings filters out development vectors
        hits_prod = store.search(
            grade="grade1",
            query_vector=[1.0] + [0.0] * 767,
            allowed_dataset_tiers=("production",),
        )
        assert hits_prod.hits == []

        # 3. Registry vs Vector metadata tier disagreement fails closed
        _seed_doc(
            registry,
            doc_id="tampered-doc",
            grade="grade1",
            dataset_tier="production",
            approve_production=True,
        )
        col = resolve_collection_name("grade1")
        store.client.upsert(
            collection_name=col,
            points=[
                PointStruct(
                    id="11111111-1111-4111-8111-111111111111",
                    vector=[1.0] + [0.0] * 767,
                    payload={
                        "document_id": "tampered-doc",
                        "document_title": "Tampered Doc",
                        "grade": "grade1",
                        "subject": "math",
                        "chapter": "C1",
                        "lesson": "L1",
                        "topic": "T1",
                        "page_number": 1,
                        "chunk_id": "tampered-doc:1:0",
                        "chunk_index": 0,
                        "content_hash": "a" * 64,
                        "token_count": 10,
                        "text": "2 + 3 = 5",
                        "content_audience": "student",
                        "dataset_tier": "development",  # Disagrees with registry 'production'!
                        "embedding_provider": "gemini",
                        "embedding_model": "gemini-embedding-001",
                        "embedding_dimension": 768,
                        "indexed_at": "2026-01-01T00:00:00Z",
                        "document_version": 1,
                        "is_active": True,
                    },
                )
            ],
        )
        with pytest.raises(GradeIsolationError) as exc_info:
            store.search(
                grade="grade1",
                query_vector=[1.0] + [0.0] * 767,
                allowed_dataset_tiers=("production", "development"),
                authoritative_versions={"tampered-doc": 1},
                authoritative_dataset_tiers={"tampered-doc": "production"},
            )
        assert exc_info.value.code == "DATASET_TIER_MISMATCH"

        # 4. Missing dataset_tier in Qdrant payload fails closed even before Pydantic default
        store.client.upsert(
            collection_name=col,
            points=[
                PointStruct(
                    id="22222222-2222-4222-8222-222222222222",
                    vector=[1.0] + [0.0] * 767,
                    payload={
                        "document_id": "tampered-doc",
                        "document_title": "No Tier Doc",
                        "grade": "grade1",
                        "subject": "math",
                        "chapter": "C1",
                        "lesson": "L1",
                        "topic": "T1",
                        "page_number": 1,
                        "chunk_id": "no-tier:1:0",
                        "chunk_index": 0,
                        "content_hash": "b" * 64,
                        "token_count": 10,
                        "text": "2 + 3 = 5",
                        "content_audience": "student",
                        "embedding_provider": "gemini",
                        "embedding_model": "gemini-embedding-001",
                        "embedding_dimension": 768,
                        "indexed_at": "2026-01-01T00:00:00Z",
                        "document_version": 1,
                        "is_active": True,
                    },
                )
            ],
        )
        # Missing tier won't match positive filter; simulate direct hit check by querying without tier filter check?
        # Positive filter rejects it at Qdrant level (`hits == []`) AND payload check rejects if returned!
        hits_no_tier = store.search(
            grade="grade1",
            query_vector=[1.0] + [0.0] * 767,
            allowed_dataset_tiers=("production",),
        )
        assert all(h.point_id != "22222222-2222-4222-8222-222222222222" for h in hits_no_tier.hits)


def test_health_ready_reflects_production_dataset_availability_dynamically(tmp_path: Path) -> None:
    prod_settings = _make_settings(tmp_path, app_env="production")
    with QdrantVectorStore(settings=prod_settings) as store:
        store.initialize_collections()

    registry = SQLiteDocumentRegistry(settings=prod_settings)
    _seed_doc(registry, doc_id="only-dev", grade="grade1", dataset_tier="development")

    with TestClient(create_app(prod_settings)) as client:
        res_dev_only = client.get("/health/ready")
    assert res_dev_only.status_code == 200
    body = res_dev_only.json()
    assert body["ai_tutor_ready"] is False
    assert body["dataset_policy"]["active_development_documents"] == 1
    assert body["dataset_policy"]["active_production_documents"] == 0
    assert body["dataset_policy"]["active_allowed_documents"] == 0
    assert body["components"]["retrieval"]["status"] == "ready_empty_knowledge_base"

    # Dev env with same registry becomes ready cleanly
    dev_settings = _make_settings(tmp_path, app_env="development")
    with TestClient(create_app(dev_settings)) as dev_client:
        res_dev_mode = dev_client.get("/health/ready")
    assert res_dev_mode.status_code == 200
    assert res_dev_mode.json()["ai_tutor_ready"] is True

    # Adding unapproved production doc does NOT unlock production readiness until approved
    _seed_doc(registry, doc_id="real-prod", grade="grade1", dataset_tier="production", approve_production=False)
    with TestClient(create_app(prod_settings)) as prod_unapproved_client:
        res_unapp = prod_unapproved_client.get("/health/ready")
    assert res_unapp.status_code == 200
    assert res_unapp.json()["ai_tutor_ready"] is False
    assert res_unapp.json()["dataset_policy"]["active_production_documents"] == 0

    # Explicit production approval makes production mode ready cleanly
    registry.approve_document_dataset_tier(
        grade="grade1", document_id="real-prod", dataset_tier="production"
    )
    with TestClient(create_app(prod_settings)) as prod_client:
        res_prod_ready = prod_client.get("/health/ready")
    assert res_prod_ready.status_code == 200
    prod_body = res_prod_ready.json()
    assert prod_body["ai_tutor_ready"] is True
    assert prod_body["dataset_policy"]["production_dataset_ready"] is True
    assert prod_body["dataset_policy"]["active_production_documents"] == 1
