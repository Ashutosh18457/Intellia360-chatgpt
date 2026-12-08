"""Targeted Phase 4 consistency and 6-stage crash-recovery audit tests."""

from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from app.config import Settings
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.ingestion.ingestion_service import KnowledgeIngestionService
from app.ingestion.pipeline import process_document
from app.rag.embedder import EmbeddingProvider
from app.rag.vector_store import GradeIsolationError, QdrantVectorStore
from app.schemas.knowledge import DocumentMetadataInput


class _ConsistentAuditEmbedder(EmbeddingProvider):
    provider_name = "gemini"
    model_name = "gemini-embedding-001"
    dimension = 768

    def count_tokens(self, text: str) -> int:
        return max(1, len(text.split()))

    def embed_document(self, text: str, *, title: str | None = None) -> list[float]:
        return self.embed_documents([text], title=title)[0]

    def embed_documents(self, texts, *, batch_size=None, title=None):
        vectors = []
        for _ in texts:
            vec = np.zeros(self.dimension, dtype=np.float32)
            vec[0] = 1.0
            vectors.append(vec.tolist())
        return vectors

    def embed_query(self, text: str) -> list[float]:
        vec = np.zeros(self.dimension, dtype=np.float32)
        vec[0] = 1.0
        return vec.tolist()


class _CrashInterrupt(BaseException):
    """Simulates a hard process interruption bypassing standard Exception rollback handlers."""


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


def _meta(grade: str = "grade5", doc_id: str = "target-doc", topic: str = "Fractions") -> dict[str, str]:
    return {
        "document_id": doc_id,
        "document_title": f"Synthetic {grade} {topic}",
        "grade": grade,
        "subject": "math",
        "chapter": "Chapter 1",
        "lesson": "Lesson 1",
        "topic": topic,
    }


def _seed_v1_and_unrelated(
    *,
    doc_path: Path,
    other_same_grade: Path,
    other_grade_doc: Path,
    service: KnowledgeIngestionService,
) -> tuple[int, int, int]:
    doc_path.write_text(
        "\n\n".join(f"V1 Paragraph {i}: Original valid lesson content on unit fractions {i}/8." for i in range(1, 7)),
        encoding="utf-8",
    )
    other_same_grade.write_text("Unrelated same-grade geometry facts about squares.", encoding="utf-8")
    other_grade_doc.write_text("Unrelated grade2 arithmetic facts 2 + 2 = 4.", encoding="utf-8")

    r_v1 = service.ingest_document(doc_path, _meta("grade5", "target-doc", "Fractions V1"), dry_run=False)
    r_same = service.ingest_document(other_same_grade, _meta("grade5", "unrelated-g5", "Squares"), dry_run=False)
    r_other = service.ingest_document(other_grade_doc, _meta("grade2", "unrelated-g2", "Addition"), dry_run=False)
    return r_v1.indexed_vectors, r_same.indexed_vectors, r_other.indexed_vectors


def _assert_unrelated_intact(
    store: QdrantVectorStore,
    registry: SQLiteDocumentRegistry,
    same_cnt: int,
    other_cnt: int,
) -> None:
    assert store.count_document_points(grade="grade5", document_id="unrelated-g5", active_only=True) == same_cnt
    assert store.count_document_points(grade="grade2", document_id="unrelated-g2", active_only=True) == other_cnt
    assert registry.get_document("grade5", "unrelated-g5").ingestion_status == "completed"
    assert registry.get_document("grade2", "unrelated-g2").ingestion_status == "completed"


@pytest.mark.parametrize(
    "crash_stage",
    [
        "after_register_attempt",
        "after_partial_inactive_vectors",
        "after_all_inactive_vectors",
        "after_activate_before_registry_commit",
        "after_registry_commit_before_delete_old",
        "after_delete_old_before_clear_cleanup",
    ],
)
def test_replacement_interruption_at_every_stage_recovers_cleanly_and_is_idempotent(
    tmp_path: Path, crash_stage: str
) -> None:
    settings = _settings(tmp_path)
    embedder = _ConsistentAuditEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)
    doc_path = tmp_path / "target.txt"
    other_same = tmp_path / "other_same.txt"
    other_grade = tmp_path / "other_grade.txt"

    with QdrantVectorStore(settings=settings, collection_prefix="test_crash_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        v1_cnt, same_cnt, other_cnt = _seed_v1_and_unrelated(
            doc_path=doc_path,
            other_same_grade=other_same,
            other_grade_doc=other_grade,
            service=service,
        )

        # Prepare updated v2 content
        doc_path.write_text(
            "\n\n".join(f"V2 Paragraph {i}: Replacement lesson content on decimals 0.{i}." for i in range(1, 7)),
            encoding="utf-8",
        )
        v2_meta = _meta("grade5", "target-doc", "Decimals V2")

        orig_begin = registry.begin_ingestion
        orig_upsert = store.upsert_chunks
        orig_activate = store.activate_document_version
        orig_complete = registry.complete_ingestion
        orig_delete_ver = store.delete_document_version
        orig_clear = registry.clear_pending_cleanup

        upsert_calls = {"n": 0}

        def hook_begin(*args, **kwargs):
            res = orig_begin(*args, **kwargs)
            if crash_stage == "after_register_attempt":
                raise _CrashInterrupt("crash after register")
            return res

        def hook_upsert(*args, **kwargs):
            res = orig_upsert(*args, **kwargs)
            upsert_calls["n"] += 1
            if crash_stage == "after_partial_inactive_vectors" and upsert_calls["n"] == 1:
                raise _CrashInterrupt("crash after batch 1 inactive upsert")
            return res

        def hook_activate(*args, **kwargs):
            if crash_stage == "after_all_inactive_vectors":
                raise _CrashInterrupt("crash after all inactive vectors before activate")
            res = orig_activate(*args, **kwargs)
            if crash_stage == "after_activate_before_registry_commit":
                raise _CrashInterrupt("crash after activating v2 before SQLite commit")
            return res

        def hook_complete(*args, **kwargs):
            res = orig_complete(*args, **kwargs)
            if crash_stage == "after_registry_commit_before_delete_old":
                raise _CrashInterrupt("crash after SQLite commit before deleting v1")
            return res

        def hook_delete_ver(*args, **kwargs):
            res = orig_delete_ver(*args, **kwargs)
            if crash_stage == "after_delete_old_before_clear_cleanup":
                raise _CrashInterrupt("crash after deleting v1 before clearing pending_cleanup")
            return res

        with patch.object(registry, "begin_ingestion", side_effect=hook_begin), patch.object(
            store, "upsert_chunks", side_effect=hook_upsert
        ), patch.object(store, "activate_document_version", side_effect=hook_activate), patch.object(
            registry, "complete_ingestion", side_effect=hook_complete
        ), patch.object(
            store, "delete_document_version", side_effect=hook_delete_ver
        ):
            with pytest.raises(_CrashInterrupt):
                service.ingest_document(doc_path, v2_meta, dry_run=False, replace=True)

        # Immediately check trusted retrieval BEFORE running reconciliation:
        # Must NEVER mix v1 and v2, and MUST NEVER return empty when a committed version exists!
        pre_rec_hits = service.search_trusted_knowledge(
            grade="grade5",
            query_vector=embedder.embed_query("lesson"),
            limit=50,
        )
        target_hits = [h for h in pre_rec_hits.hits if h.metadata.document_id == "target-doc"]
        versions_seen = {h.metadata.document_version for h in target_hits}
        if crash_stage in (
            "after_registry_commit_before_delete_old",
            "after_delete_old_before_clear_cleanup",
        ):
            assert versions_seen == {2}
            assert len(target_hits) >= 2
        else:
            # v1 MUST still be intact and exclusive even when crash happened after activate_document_version(v2)!
            assert versions_seen == {1}
            assert len(target_hits) == v1_cnt
            assert store.count_document_points(grade="grade5", document_id="target-doc", document_version=1) == v1_cnt

        # Run reconciliation once
        actions_1 = service.reconcile_interrupted_ingestions()
        assert len(actions_1) >= 1

        # Repeated reconciliation MUST be idempotent
        actions_2 = service.reconcile_interrupted_ingestions()
        assert actions_2 == []

        # Verify final consistent converged state
        final_rec = registry.get_document("grade5", "target-doc")
        assert final_rec is not None
        assert final_rec.ingestion_status == "completed"
        assert final_rec.pending_cleanup_version is None
        assert registry.list_interrupted_attempts() == []

        if crash_stage in (
            "after_registry_commit_before_delete_old",
            "after_delete_old_before_clear_cleanup",
        ):
            assert final_rec.document_version == 2
            assert store.count_document_points(grade="grade5", document_id="target-doc", document_version=1) == 0
            assert store.count_document_points(grade="grade5", document_id="target-doc", document_version=2, active_only=True) == final_rec.indexed_vectors
        else:
            assert final_rec.document_version == 1
            assert store.count_document_points(grade="grade5", document_id="target-doc", document_version=2) == 0
            assert store.count_document_points(grade="grade5", document_id="target-doc", document_version=1, active_only=True) == v1_cnt

        _assert_unrelated_intact(store, registry, same_cnt, other_cnt)


def test_post_commit_cleanup_failure_never_rolls_back_committed_replacement(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    embedder = _ConsistentAuditEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)
    doc_path = tmp_path / "target.txt"
    doc_path.write_text("V1 content about prime numbers 2, 3, 5, 7.", encoding="utf-8")

    with QdrantVectorStore(settings=settings, collection_prefix="test_post_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )
        service.ingest_document(doc_path, _meta("grade4", "prime-doc"), dry_run=False)

        doc_path.write_text("V2 updated content about composite numbers 4, 6, 8, 9.", encoding="utf-8")
        with patch.object(
            store,
            "delete_document_version",
            side_effect=RuntimeError("Transient Qdrant delete timeout after SQLite commit"),
        ):
            report = service.ingest_document(doc_path, _meta("grade4", "prime-doc"), dry_run=False, replace=True)

        assert report.success is True
        assert report.document_version == 2
        assert any("deferred cleanup" in w for w in report.warnings)

        # Authoritative search serves ONLY v2 even before reconciliation deletes orphan v1.
        hits = service.search_trusted_knowledge(grade="grade4", query_vector=embedder.embed_query("numbers"), limit=10)
        assert {h.metadata.document_version for h in hits.hits} == {2}
        assert registry.get_document("grade4", "prime-doc").pending_cleanup_version == 1

        # Reconciliation cleans orphan v1 cleanly and clears pending_cleanup_version.
        actions = service.reconcile_interrupted_ingestions()
        assert len(actions) == 1
        assert actions[0]["type"] == "cleaned_superseded_version"
        assert store.count_document_points(grade="grade4", document_id="prime-doc", document_version=1) == 0
        assert registry.get_document("grade4", "prime-doc").pending_cleanup_version is None


def test_failed_unregistered_and_inactive_vectors_cannot_be_retrieved_and_interrupted_delete_reconciles(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    embedder = _ConsistentAuditEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)

    valid_doc = tmp_path / "valid.txt"
    failed_doc = tmp_path / "failed.txt"
    orphan_doc = tmp_path / "orphan.txt"
    deleting_doc = tmp_path / "deleting.txt"
    valid_doc.write_text("Valid grade7 ratio lesson.", encoding="utf-8")
    failed_doc.write_text("Failed document text should never be retrieved.", encoding="utf-8")
    orphan_doc.write_text("Unregistered rogue vector text.", encoding="utf-8")
    deleting_doc.write_text("Interrupted delete document text.", encoding="utf-8")

    with QdrantVectorStore(settings=settings, collection_prefix="test_trust_") as store:
        store.initialize_collections()
        service = KnowledgeIngestionService(
            settings=settings, registry=registry, vector_store=store, embedder=embedder
        )

        # 1. Legitimate active v1 document
        service.ingest_document(valid_doc, _meta("grade7", "valid-g7"), dry_run=False)

        # 2. Simulate an orphan inactive v2 point for valid-g7 in Qdrant -> never retrieved
        v2_proc = process_document(valid_doc, _meta("grade7", "valid-g7"), settings=settings)
        store.upsert_chunks(
            grade="grade7",
            chunks=v2_proc.chunks,
            embeddings=embedder.embed_documents([c.text for c in v2_proc.chunks]),
            document_version=2,
            is_active=False,
        )

        # 3. Document marked `failed` in registry even though an orphan is_active=True vector exists in Qdrant
        fail_proc = process_document(failed_doc, _meta("grade7", "failed-g7"), settings=settings)
        registry.begin_ingestion(
            attempt_id="att-fail",
            metadata=fail_proc.metadata,
            source_filename="failed.txt",
            file_hash="h-fail",
            document_version=1,
            embedding_provider="gemini",
            embedding_model="gemini-embedding-001",
            embedding_dimension=768,
            processing_configuration={},
            is_replacement=False,
        )
        store.upsert_chunks(
            grade="grade7",
            chunks=fail_proc.chunks,
            embeddings=embedder.embed_documents([c.text for c in fail_proc.chunks]),
            document_version=1,
            is_active=True,
        )
        registry.fail_or_rollback_ingestion(
            attempt_id="att-fail",
            grade="grade7",
            document_id="failed-g7",
            error_summary="Simulated permanent error",
        )

        # 4. Completely unregistered vector pushed directly to Qdrant
        orphan_proc = process_document(orphan_doc, _meta("grade7", "orphan-unregistered"), settings=settings)
        store.upsert_chunks(
            grade="grade7",
            chunks=orphan_proc.chunks,
            embeddings=embedder.embed_documents([c.text for c in orphan_proc.chunks]),
            document_version=1,
            is_active=True,
        )

        # 5. Document stuck in `deleting` state after interrupted delete
        service.ingest_document(deleting_doc, _meta("grade7", "deleting-g7"), dry_run=False)
        registry.mark_deleting(grade="grade7", document_id="deleting-g7")

        # Trusted retrieval MUST return ONLY `valid-g7` v1!
        assert registry.get_authoritative_active_versions("grade7") == {"valid-g7": 1}
        trusted = service.search_trusted_knowledge(
            grade="grade7",
            query_vector=embedder.embed_query("math"),
            limit=20,
        )
        assert [(h.metadata.document_id, h.metadata.document_version) for h in trusted.hits] == [("valid-g7", 1)]

        # Also verify fail-closed defense-in-depth if query_points somehow returned an unregistered/wrong-version point.
        unfiltered = store.client.query_points(
            collection_name="test_trust_grade7",
            query=embedder.embed_query("math"),
            limit=20,
            with_payload=True,
        )
        with patch.object(store.client, "query_points", return_value=unfiltered):
            with pytest.raises(GradeIsolationError) as exc_fail_closed:
                store.search(
                    grade="grade7",
                    query_vector=embedder.embed_query("math"),
                    limit=20,
                    authoritative_versions={"valid-g7": 1},
                )
        assert exc_fail_closed.value.code in (
            "INACTIVE_VECTOR_LEAK",
            "UNREGISTERED_OR_INACTIVE_DOCUMENT",
            "STALE_OR_UNCOMMITTED_VERSION_LEAK",
        )

        # Interrupted deletion reconciles cleanly and idempotently without touching `valid-g7`
        actions = service.reconcile_interrupted_ingestions()
        assert any(a["type"] == "completed_interrupted_deletion" and a["document_id"] == "deleting-g7" for a in actions)
        assert registry.get_document("grade7", "deleting-g7") is None
        assert store.count_document_points(grade="grade7", document_id="deleting-g7") == 0
        assert store.count_document_points(grade="grade7", document_id="valid-g7", document_version=1, active_only=True) == 1
        assert service.reconcile_interrupted_ingestions() == []
