"""Integration tests for Phase 5 retrieval CLIs, threshold evaluation, and live Gemini retrieval."""

import json
import os
from pathlib import Path
from unittest.mock import patch

from app.config import Settings
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.ingestion.ingestion_service import KnowledgeIngestionService
from app.rag.embedder import create_embedding_provider
from app.rag.retriever import GradeIsolatedRetriever
from app.rag.vector_store import QdrantVectorStore
from app.schemas.retrieval import RetrievalRequest
from scripts.evaluate_retrieval import run_evaluation
from scripts.retrieve_knowledge import main as retrieve_cli_main


def test_offline_evaluation_suite_reports_zero_leakage_and_all_metrics() -> None:
    report = run_evaluation(mode="mock")
    assert report["mode"] == "mock"
    assert report["isolated_storage"] is True
    assert report["dataset_summary"]["total_cases"] >= 60
    assert report["dataset_summary"]["calibration_cases"] == 24
    assert report["dataset_summary"]["held_out_cases"] == 40
    assert report["api_usage"]["embed_query_calls"] == report["dataset_summary"]["unique_queries_embedded"]
    assert report["configured_default_threshold"] == 0.65
    assert len(report["calibration_results"]) == 6
    assert len(report["held_out_results"]) == 6

    for row in [*report["calibration_results"], *report["held_out_results"]]:
        assert row["grade_leakage_count"] == 0
        assert row["untrusted_document_leakage_count"] == 0
        assert row["insufficient_context_detection_rate"] == 1.0
        assert row["false_acceptance_rate"] == 0.0
        assert row["hit_rate_at_k"] == 1.0
        assert row["mrr"] == 1.0


def test_retrieve_knowledge_cli_validation_and_read_only_execution(tmp_path: Path, capsys) -> None:
    settings = Settings(
        _env_file=None,
        APP_ENV="test",
        LOG_LEVEL="WARNING",
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=str(tmp_path / "qdrant"),
        DOCUMENT_REGISTRY_PATH=str(tmp_path / "registry" / "documents.db"),
    )
    registry = SQLiteDocumentRegistry(settings=settings)
    with QdrantVectorStore(settings=settings, collection_prefix="test_rcli_") as store:
        store.initialize_collections()

    with patch("scripts.retrieve_knowledge.get_settings", return_value=settings):
        # 1. Invalid grade fails cleanly without hitting Qdrant or Gemini
        rc_bad = retrieve_cli_main(["--question", "What is 1/2?", "--grade", "13", "--json"])
        assert rc_bad == 1
        err_json = json.loads(capsys.readouterr().err)
        assert err_json["error_code"] == "INVALID_RETRIEVAL_REQUEST"

        # 2. Empty knowledge base returns knowledge_base_empty cleanly without Gemini API calls
        rc_empty = retrieve_cli_main(
            [
                "--question",
                "How do I add fractions?",
                "--grade",
                "5",
                "--registry-path",
                str(tmp_path / "registry" / "documents.db"),
                "--collection-prefix",
                "test_rcli_",
                "--json",
            ]
        )
        assert rc_empty == 0
        empty_json = json.loads(capsys.readouterr().out)
        assert empty_json["status"] == "knowledge_base_empty"
        assert empty_json["citations"] == []


def test_live_gemini_end_to_end_retrieval_isolation_and_evaluation(tmp_path: Path) -> None:
    """Live synthetic Phase 5 integration check using real Gemini RETRIEVAL_QUERY & isolated Qdrant."""
    live_settings = Settings(
        APP_ENV="test",
        LOG_LEVEL="WARNING",
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=str(tmp_path / "qdrant"),
        DOCUMENT_REGISTRY_PATH=str(tmp_path / "registry" / "documents.db"),
        RETRIEVAL_MIN_SCORE=0.65,
    )
    if (
        live_settings.GEMINI_API_KEY is None
        or not live_settings.GEMINI_API_KEY.get_secret_value().strip()
        or os.getenv("SKIP_LIVE_GEMINI_TESTS") == "1"
    ):
        import pytest

        pytest.skip("GEMINI_API_KEY not configured for live Gemini retrieval verification.")

    g2_doc = tmp_path / "g2_math.txt"
    g5_doc = tmp_path / "g5_math.txt"
    g2_doc.write_text(
        "Grade 2 Fractions Introduction: Cutting a pie into 2 equal pieces makes halves (1/2) "
        "and cutting into 4 equal pieces makes quarters (1/4).",
        encoding="utf-8",
    )
    g5_doc.write_text(
        "Grade 5 Adding Unlike Fractions: To compute 3/4 + 1/2, find the least common denominator (4). "
        "Rewrite 1/2 as 2/4 and add numerators: 3/4 + 2/4 = 5/4 = 1 1/4.",
        encoding="utf-8",
    )

    embedder = create_embedding_provider(live_settings)
    registry = SQLiteDocumentRegistry(settings=live_settings)
    with QdrantVectorStore(settings=live_settings, collection_prefix="test_live5_") as store:
        store.initialize_collections()
        ingestion = KnowledgeIngestionService(
            settings=live_settings, registry=registry, vector_store=store, embedder=embedder
        )
        ingestion.ingest_document(
            g2_doc,
            {
                "document_id": "live-g2-frac",
                "document_title": "Synthetic Grade 2 Math",
                "grade": "grade2",
                "subject": "math",
                "chapter": "Chapter 4",
                "lesson": "Halves and Quarters",
                "topic": "Visual Fractions",
            },
            dry_run=False,
        )
        ingestion.ingest_document(
            g5_doc,
            {
                "document_id": "live-g5-frac",
                "document_title": "Synthetic Grade 5 Math",
                "grade": "grade5",
                "subject": "math",
                "chapter": "Chapter 2",
                "lesson": "Unlike Denominators",
                "topic": "Fraction Addition",
            },
            dry_run=False,
        )

        retriever = GradeIsolatedRetriever(
            settings=live_settings,
            registry=registry,
            vector_store=store,
            embedder=embedder,
            collection_prefix="test_live5_",
        )

        # Relevant Grade 5 question retrieves Grade 5 only
        res_g5 = retriever.retrieve(
            RetrievalRequest(
                question="How do I find the least common denominator to add 3/4 + 1/2?",
                verified_selected_grade=5,
                subject="math",
            )
        )
        assert res_g5.status == "success"
        assert [c.document_id for c in res_g5.retrieved_chunks] == ["live-g5-frac"]
        assert res_g5.citations[0].grade == 5
        assert res_g5.embedding_latency_ms > 0.0

        # Out-of-curriculum Grade 5 question triggers insufficient_context
        res_irrel = retriever.retrieve(
            RetrievalRequest(
                question="Who invented the steam locomotive and how do pizza ovens work?",
                verified_selected_grade=5,
            )
        )
        assert res_irrel.status == "insufficient_context"
        assert res_irrel.citations == []

        # Grade 8 has 0 documents -> knowledge_base_empty
        res_empty = retriever.retrieve(
            RetrievalRequest(
                question="Solve 2x + 5 = 15.",
                verified_selected_grade=8,
            )
        )
        assert res_empty.status == "knowledge_base_empty"
