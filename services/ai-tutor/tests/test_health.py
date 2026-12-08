"""Tests for liveness, readiness, request IDs, and standardized error responses."""

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _make_settings(tmp_path: Path | None = None) -> Settings:
    qdrant_dir = str((tmp_path / "qdrant") if tmp_path else Path("./data/qdrant"))
    registry_db = str(
        (tmp_path / "registry" / "documents.db")
        if tmp_path
        else Path("./data/registry/documents.db")
    )
    return Settings(
        _env_file=None,
        APP_ENV="test",
        LOG_LEVEL="WARNING",
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=qdrant_dir,
        DOCUMENT_REGISTRY_PATH=registry_db,
    )


def test_health_live(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        response = client.get("/health/live")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "alive"
    assert payload["service"] == "Intellia AI Tutor"
    assert payload["version"] == "0.1.0"
    assert payload["environment"] == "test"
    assert "timestamp" in payload
    assert response.headers.get("X-Request-Id")


def test_health_ready_reports_foundation_and_uninitialized_components(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "foundation_ready"
    assert payload["ai_tutor_ready"] is False
    assert payload["phase"] == "phase_6_grounded_answer_generation"
    assert payload["foundation"]["lifespan_initialized"] is True
    assert payload["foundation"]["config_loaded"] is True
    assert payload["foundation"]["internal_auth_configured"] is False
    assert payload["components"]["embeddings"]["status"] == "not_initialized"
    assert payload["components"]["embeddings"]["provider"] == "gemini"
    assert payload["components"]["embeddings"]["api_key_configured"] is False
    assert payload["components"]["vector_store"]["mode"] == "local"
    assert payload["components"]["vector_store"]["connected"] is True
    assert payload["components"]["vector_store"]["grade_collections"]["initialized"] is False
    assert payload["components"]["document_registry"]["backend"] == "sqlite"
    assert payload["components"]["document_registry"]["configured"] is True
    assert payload["components"]["document_registry"]["initialized"] is False
    assert payload["components"]["document_registry"]["accessible"] is False
    assert payload["components"]["document_registry"]["database_exists"] is False
    assert payload["components"]["document_registry"]["status"] == "not_initialized"
    assert payload["components"]["ingestion"]["pipeline_available"] is True
    assert payload["components"]["ingestion"]["storage_ready"] is False
    assert payload["components"]["ingestion"]["status"] == "storage_not_initialized"
    assert payload["components"]["retrieval"]["pipeline_available"] is True
    assert payload["components"]["retrieval"]["storage_ready"] is False
    assert payload["components"]["retrieval"]["knowledge_available"] is False
    assert payload["components"]["retrieval"]["config_valid"] is True
    assert payload["components"]["retrieval"]["status"] == "storage_not_initialized"
    assert payload["components"]["llm"]["status"] == "not_initialized"
    assert payload["components"]["llm"]["provider"] == "gemini"
    assert payload["components"]["llm"]["configured_model"] == "gemini-3.5-flash-lite"
    assert payload["components"]["llm"]["api_key_configured"] is False
    assert payload["components"]["llm"]["auto_fallback"] is False
    assert payload["components"]["generation"]["pipeline_available"] is True
    assert payload["components"]["generation"]["status"] == "storage_not_initialized"
    assert payload["components"]["generation"]["single_turn_only"] is True


def test_health_ready_reports_unreachable_server_honestly(tmp_path: Path) -> None:
    server_settings = Settings(
        _env_file=None,
        APP_ENV="test",
        LOG_LEVEL="WARNING",
        QDRANT_MODE="server",
        QDRANT_URL="http://127.0.0.1:6333",
        DOCUMENT_REGISTRY_PATH=str(tmp_path / "registry" / "documents.db"),
    )
    app = create_app(server_settings)
    with patch(
        "app.rag.vector_store.QdrantVectorStore.check_connectivity",
        return_value=(False, "Connection refused"),
    ):
        with TestClient(app) as client:
            response = client.get("/health/ready")

    assert response.status_code == 200
    payload = response.json()
    assert payload["components"]["vector_store"]["status"] == "not_initialized"
    assert payload["components"]["vector_store"]["connected"] is False


def test_request_id_echo_and_standardized_not_found_error(tmp_path: Path) -> None:
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        response = client.get(
            "/non-existent-route",
            headers={"X-Request-Id": "req-test-123"},
        )

    assert response.status_code == 404
    assert response.headers.get("X-Request-Id") == "req-test-123"
    payload = response.json()
    assert payload["success"] is False
    assert payload["error"]["code"] == "HTTP_404"
    assert payload["error"]["request_id"] == "req-test-123"


def test_health_ready_reports_registry_counts_without_external_calls(tmp_path: Path) -> None:
    from app.ingestion.document_registry import SQLiteDocumentRegistry
    from app.schemas.knowledge import DocumentMetadataInput

    settings = _make_settings(tmp_path)
    registry = SQLiteDocumentRegistry(settings=settings)
    registry.begin_ingestion(
        attempt_id="att-h1",
        metadata=DocumentMetadataInput(
            document_id="doc-h1",
            document_title="Health Test Doc",
            grade="grade1",
            subject="math",
            chapter="C1",
            lesson="L1",
            topic="T1",
        ),
        source_filename="h1.txt",
        file_hash="hash-h1",
        document_version=1,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        processing_configuration={},
        is_replacement=False,
    )
    registry.complete_ingestion(
        attempt_id="att-h1",
        grade="grade1",
        document_id="doc-h1",
        total_pages=1,
        total_chunks=2,
        indexed_vectors=2,
    )

    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    payload = response.json()
    reg_info = payload["components"]["document_registry"]
    assert reg_info["configured"] is True
    assert reg_info["initialized"] is True
    assert reg_info["accessible"] is True
    assert reg_info["status"] == "ready"
    assert reg_info["database_exists"] is True
    assert reg_info["total_documents"] == 1
    assert reg_info["counts_by_status"] == {"completed": 1}
    # Vector collections were not initialized yet, so storage_ready must remain False
    assert payload["components"]["ingestion"]["pipeline_available"] is True
    assert payload["components"]["ingestion"]["registry_ready"] is True
    assert payload["components"]["ingestion"]["vector_store_ready"] is False
    assert payload["components"]["ingestion"]["storage_ready"] is False
    assert payload["components"]["ingestion"]["status"] == "storage_not_initialized"
    assert payload["ai_tutor_ready"] is False


def test_health_ready_distinguishes_initialized_storage_and_degraded_reconciliation(tmp_path: Path) -> None:
    from app.ingestion.document_registry import SQLiteDocumentRegistry
    from app.rag.vector_store import QdrantVectorStore
    from app.schemas.knowledge import DocumentMetadataInput

    settings = Settings(
        _env_file=None,
        APP_ENV="test",
        LOG_LEVEL="WARNING",
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=str(tmp_path / "qdrant"),
        DOCUMENT_REGISTRY_PATH=str(tmp_path / "registry" / "documents.db"),
        GEMINI_API_KEY="test-key-present-for-readiness-only",
    )
    with QdrantVectorStore(settings=settings) as store:
        store.initialize_collections()

    registry = SQLiteDocumentRegistry(settings=settings)
    with TestClient(create_app(settings)) as client:
        ok_payload = client.get("/health/ready").json()

    assert ok_payload["components"]["document_registry"]["status"] == "ready"
    assert ok_payload["components"]["ingestion"]["storage_ready"] is True
    assert ok_payload["components"]["ingestion"]["status"] == "ready"
    assert ok_payload["components"]["retrieval"]["status"] == "ready_empty_knowledge_base"
    assert ok_payload["components"]["retrieval"]["knowledge_available"] is False
    assert ok_payload["components"]["generation"]["status"] == "configured_empty_knowledge_base"
    assert ok_payload["ai_tutor_ready"] is False

    # Simulate an interrupted attempt in SQLite -> status must become needs_reconciliation / degraded
    registry.begin_ingestion(
        attempt_id="att-interrupted",
        metadata=DocumentMetadataInput(
            document_id="doc-stuck",
            document_title="Interrupted Doc",
            grade="grade2",
            subject="math",
            chapter="C1",
            lesson="L1",
            topic="T1",
        ),
        source_filename="stuck.txt",
        file_hash="hash-stuck",
        document_version=1,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        processing_configuration={},
        is_replacement=False,
    )
    with TestClient(create_app(settings)) as client:
        deg_payload = client.get("/health/ready").json()

    assert deg_payload["components"]["document_registry"]["status"] == "needs_reconciliation"
    assert deg_payload["components"]["document_registry"]["interrupted_attempts"] == 1
    assert deg_payload["components"]["ingestion"]["status"] == "degraded"
