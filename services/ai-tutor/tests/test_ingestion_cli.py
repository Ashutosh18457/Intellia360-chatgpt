"""Tests for Phase 4 CLI scripts: ingest_document.py, list_documents.py, and delete_document.py."""

import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from app.config import Settings
from app.rag.embedder import EmbeddingProvider
from app.rag.vector_store import QdrantVectorStore
from scripts.delete_document import main as delete_cli_main
from scripts.ingest_document import main as ingest_cli_main
from scripts.list_documents import main as list_cli_main

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class _CliMockEmbedder(EmbeddingProvider):
    provider_name = "gemini"
    model_name = "gemini-embedding-001"
    dimension = 768

    def count_tokens(self, text: str) -> int:
        return max(1, len(text.split()))

    def embed_documents(self, texts, *, batch_size=None, title=None):
        return [
            [1.0 if i == idx % 16 else 0.0 for i in range(self.dimension)]
            for idx, _ in enumerate(texts)
        ]

    def embed_document(self, text: str, *, title: str | None = None) -> list[float]:
        return self.embed_documents([text], title=title)[0]

    def embed_query(self, text):
        return [1.0] + [0.0] * (self.dimension - 1)


def _cli_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        APP_ENV="test",
        LOG_LEVEL="WARNING",
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=str(tmp_path / "qdrant"),
        DOCUMENT_REGISTRY_PATH=str(tmp_path / "registry" / "documents.db"),
    )


def test_cli_dry_run_default_execute_list_and_delete(tmp_path: Path, capsys) -> None:
    settings = _cli_settings(tmp_path)
    reg_path = tmp_path / "registry" / "documents.db"

    with patch("scripts.ingest_document.get_settings", return_value=settings), patch(
        "scripts.list_documents.get_settings", return_value=settings
    ), patch("scripts.delete_document.get_settings", return_value=settings):
        # 1. Default invocation runs dry-run without calling Gemini
        rc_dry = ingest_cli_main(
            [
                "--file",
                str(FIXTURES / "sample_math_grade5.pdf"),
                "--document-id",
                "cli-g5-pdf",
                "--title",
                "CLI Synthetic Grade 5",
                "--grade",
                "grade5",
                "--subject",
                "math",
                "--chapter",
                "Chapter 2",
                "--lesson",
                "Lesson 1",
                "--topic",
                "Fractions",
                "--registry-path",
                str(reg_path),
                "--collection-prefix",
                "test_cli_",
                "--json",
            ]
        )
        assert rc_dry == 0
        dry_json = json.loads(capsys.readouterr().out)
        assert dry_json["dry_run"] is True
        assert dry_json["gemini_embedding_api_called"] is False
        assert not reg_path.exists()

        # 2. Live --execute with mocked Gemini embedder
        with patch(
            "app.ingestion.ingestion_service.create_embedding_provider",
            return_value=_CliMockEmbedder(),
        ):
            rc_exec = ingest_cli_main(
                [
                    "--file",
                    str(FIXTURES / "sample_math_grade5.pdf"),
                    "--document-id",
                    "cli-g5-pdf",
                    "--title",
                    "CLI Synthetic Grade 5",
                    "--grade",
                    "grade5",
                    "--subject",
                    "math",
                    "--chapter",
                    "Chapter 2",
                    "--lesson",
                    "Lesson 1",
                    "--topic",
                    "Fractions",
                    "--execute",
                    "--init-collections",
                    "--registry-path",
                    str(reg_path),
                    "--collection-prefix",
                    "test_cli_",
                    "--json",
                ]
            )
        assert rc_exec == 0
        exec_json = json.loads(capsys.readouterr().out)
        assert exec_json["success"] is True
        assert exec_json["action"] == "ingested"
        assert exec_json["indexed_vectors"] >= 2

        # 3. list_documents.py displays registered doc + Qdrant points
        rc_list = list_cli_main(
            [
                "--grade",
                "grade5",
                "--registry-path",
                str(reg_path),
                "--collection-prefix",
                "test_cli_",
                "--json",
            ]
        )
        assert rc_list == 0
        list_json = json.loads(capsys.readouterr().out)
        assert list_json["total_documents"] == 1
        assert list_json["documents"][0]["document_id"] == "cli-g5-pdf"
        assert list_json["collection_point_counts"]["test_cli_grade5"] >= 2

        # 4. delete_document.py fails cleanly without --confirm
        rc_del_no_confirm = delete_cli_main(
            [
                "--grade",
                "grade5",
                "--document-id",
                "cli-g5-pdf",
                "--registry-path",
                str(reg_path),
                "--collection-prefix",
                "test_cli_",
                "--json",
            ]
        )
        assert rc_del_no_confirm == 1
        err_json = json.loads(capsys.readouterr().err)
        assert err_json["code"] == "DELETION_CONFIRMATION_REQUIRED"

        # 5. delete_document.py succeeds with --confirm
        rc_del = delete_cli_main(
            [
                "--grade",
                "grade5",
                "--document-id",
                "cli-g5-pdf",
                "--confirm",
                "--registry-path",
                str(reg_path),
                "--collection-prefix",
                "test_cli_",
                "--json",
            ]
        )
        assert rc_del == 0
        del_json = json.loads(capsys.readouterr().out)
        assert del_json["success"] is True
        assert del_json["collection_points_after"] == 0
        assert del_json["registry_record_removed"] is True

        with QdrantVectorStore(settings=settings, collection_prefix="test_cli_") as store:
            assert store.count_points(grade="grade5") == 0
