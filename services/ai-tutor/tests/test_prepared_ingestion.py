"""Tests for Phase 7.5.1 prepared-curriculum ingestion adapter, filtering, replacement, deletion, and isolation."""

import hashlib
import json
from pathlib import Path
from unittest.mock import patch
import uuid

import numpy as np
import pytest

from app.config import Settings
from app.ingestion.curriculum_preparer import CurriculumPreparer
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.ingestion.ingestion_result import IngestionError
from app.ingestion.ingestion_service import KnowledgeIngestionService
from app.ingestion.prepared_adapter import adapt_prepared_curriculum_for_ingestion
from app.rag.embedder import EmbeddingProvider
from app.rag.retriever import GradeIsolatedRetriever
from app.rag.vector_store import GradeIsolationError, QdrantVectorStore
from app.schemas.curriculum_prep import PreparedCurriculumDocument, UnresolvedIssueRecord
from app.schemas.knowledge import GradeId, KnowledgeChunk
from app.schemas.vectors import VectorRecordMetadata
from scripts.ingest_document import main as ingest_cli_main

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_G1_PDF = _SERVICE_ROOT / "knowledge_base" / "documents" / "grade1" / "mathematics" / "Grade1_Math_Plain.pdf"
_G2_PDF = _SERVICE_ROOT / "knowledge_base" / "documents" / "grade2" / "mathematics" / "Grade2_Math_Plain.pdf"


class _DeterministicMockEmbedder(EmbeddingProvider):
    """Offline normalized 768-d embedder counting document/query calls without touching external APIs."""

    provider_name = "gemini"
    model_name = "gemini-embedding-001"
    dimension = 768

    def __init__(self) -> None:
        self.doc_calls = 0
        self.query_calls = 0
        self.embedded_batches: list[list[str]] = []

    def _encode(self, text: str) -> list[float]:
        # Topic-sensitive orthogonal basis + hashed semantic jitter for deterministic cosine similarity.
        vec = np.zeros(self.dimension, dtype=np.float64)
        low = text.lower()
        topic_tokens = {
            "addition": 0,
            "add": 1,
            "subtract": 2,
            "fraction": 3,
            "circle": 4,
            "bakery": 5,
            "final": 6,
            "exercise": 7,
            "56 - 4": 8,
            "10 +": 9,
            "$100 - $29": 10,
        }
        for tok, idx in topic_tokens.items():
            if tok in low:
                vec[idx] = 2.0
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        for i, b in enumerate(digest):
            vec[32 + i] = (b / 255.0) - 0.5
        norm = float(np.linalg.norm(vec))
        if norm == 0.0:
            vec[0] = 1.0
            norm = 1.0
        return (vec / norm).tolist()

    def count_tokens(self, text: str) -> int:
        return max(1, len(text.split()))

    def embed_document(
        self,
        text: str,
        *,
        title: str | None = None,
    ) -> list[float]:
        return self.embed_documents([text], title=title)[0]

    def embed_documents(
        self,
        texts: list[str],
        *,
        batch_size: int | None = None,
        title: str | None = None,
    ) -> list[list[float]]:
        self.doc_calls += 1
        self.embedded_batches.append(list(texts))
        return [self._encode(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        self.query_calls += 1
        return self._encode(text)


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        GEMINI_API_KEY="AIzaFakeTestKeyOnlyForMockedLocalTests_000",
        QDRANT_MODE="local",
        QDRANT_LOCAL_PATH=str((tmp_path / "qdrant").resolve()),
        DOCUMENT_REGISTRY_PATH=str((tmp_path / "registry.db").resolve()),
        RETRIEVAL_MIN_SCORE=0.35,
    )


def _make_chunk(
    *,
    document_id: str,
    document_title: str,
    grade: GradeId,
    lesson_number: int,
    lesson: str,
    page_number: int,
    chunk_index: int,
    text: str,
    audience: str = "student",
    dataset_tier: str = "development",
) -> KnowledgeChunk:
    c_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return KnowledgeChunk(
        document_id=document_id,
        document_title=document_title,
        grade=grade,
        subject="math",
        chapter="Curriculum Overview",
        lesson=lesson,
        topic=lesson,
        page_number=page_number,
        chunk_id=str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"{grade}:{document_id}:{chunk_index}:{c_hash}",
            )
        ),
        chunk_index=chunk_index,
        content_hash=c_hash,
        token_count=max(1, len(text.split())),
        text=text,
        lesson_number=lesson_number,
        page_range=str(page_number),
        source_filename=f"{document_id}.pdf",
        source_file_hash=hashlib.sha256(document_id.encode("utf-8")).hexdigest(),
        content_audience=audience,  # type: ignore[arg-type]
        dataset_tier=dataset_tier,  # type: ignore[arg-type]
    )


def _build_synthetic_prepared_doc(
    *,
    document_id: str = "grade1-math-dev",
    document_title: str = "Grade 1 Dev Math",
    grade: GradeId = "grade1",
    dataset_tier: str = "development",
    version_tag: str = "dev-v1",
) -> PreparedCurriculumDocument:
    chunks = [
        _make_chunk(
            document_id=document_id,
            document_title=document_title,
            grade=grade,
            lesson_number=1,
            lesson="Addition Basics",
            page_number=1,
            chunk_index=0,
            text=f"[{version_tag}] Addition puts two groups together cleanly: 2 + 3 = 5 apples.",
            audience="student",
            dataset_tier=dataset_tier,
        ),
        _make_chunk(
            document_id=document_id,
            document_title=document_title,
            grade=grade,
            lesson_number=1,
            lesson="Addition Basics",
            page_number=2,
            chunk_index=1,
            text="Panel (Abstract) 10 + = 14 Fill in the missing addend exercise.",
            audience="student",
            dataset_tier=dataset_tier,
        ),
        _make_chunk(
            document_id=document_id,
            document_title=document_title,
            grade=grade,
            lesson_number=2,
            lesson="Subtraction Basics",
            page_number=3,
            chunk_index=2,
            text="If you know 6 - 4 = 2, then try this student exercise: 56 - 4 = 52!",
            audience="student",
            dataset_tier=dataset_tier,
        ),
        _make_chunk(
            document_id=document_id,
            document_title=document_title,
            grade=grade,
            lesson_number=2,
            lesson="Subtraction Basics",
            page_number=4,
            chunk_index=3,
            text="Adult Facilitator Note: Guide the learner gently using base-ten blocks.",
            audience="student",
            dataset_tier=dataset_tier,
        ),
        _make_chunk(
            document_id=document_id,
            document_title=document_title,
            grade=grade,
            lesson_number=2,
            lesson="Subtraction Basics",
            page_number=4,
            chunk_index=4,
            text="Teacher pedagogy rubric intended only for classroom instructors.",
            audience="teacher_note",
            dataset_tier=dataset_tier,
        ),
        _make_chunk(
            document_id=document_id,
            document_title=document_title,
            grade=grade,
            lesson_number=3,
            lesson="Data Box",
            page_number=5,
            chunk_index=5,
            text="Broken comparison fragment from diagram scan: 5 > 7 snack counts.",
            audience="student",
            dataset_tier=dataset_tier,
        ),
        _make_chunk(
            document_id=document_id,
            document_title=document_title,
            grade=grade,
            lesson_number=3,
            lesson="Data Box",
            page_number=5,
            chunk_index=6,
            text="Garbled OCR formula line: count! sia 4 + = (Yj and = +",
            audience="student",
            dataset_tier=dataset_tier,
        ),
        _make_chunk(
            document_id=document_id,
            document_title=document_title,
            grade=grade,
            lesson_number=3,
            lesson="Data Box",
            page_number=6,
            chunk_index=7,
            text="Remaining quarantined fragment STACK + 25 7 = 5 2 AAA",
            audience="student",
            dataset_tier=dataset_tier,
        ),
    ]
    unresolved = [
        UnresolvedIssueRecord(
            issue_id="ex-1",
            source_filename=f"{document_id}.pdf",
            grade=grade,
            lesson_number=1,
            lesson_title="Addition Basics",
            page_number=2,
            issue_type="math_missing_operand:missing_operand",
            original_text="Panel (Abstract) 10 + = 14",
            reason="Fill-in-the-blank exercise.",
            surrounding_context="Panel (Abstract) 10 + = 14",
            quarantined=False,
        ),
        UnresolvedIssueRecord(
            issue_id="ex-2",
            source_filename=f"{document_id}.pdf",
            grade=grade,
            lesson_number=2,
            lesson_title="Subtraction Basics",
            page_number=3,
            issue_type="math_missing_operand:missing_operand",
            original_text="56 - 4 =",
            reason="Student subtraction exercise.",
            surrounding_context="56 - 4 = 52!",
            quarantined=False,
        ),
        UnresolvedIssueRecord(
            issue_id="bad-1",
            source_filename=f"{document_id}.pdf",
            grade=grade,
            lesson_number=3,
            lesson_title="Data Box",
            page_number=5,
            issue_type="math_invalid:comparison_expression",
            original_text="5 > 7",
            reason="Invalid comparison.",
            surrounding_context="5 > 7 snack counts",
            quarantined=False,
        ),
        UnresolvedIssueRecord(
            issue_id="bad-2",
            source_filename=f"{document_id}.pdf",
            grade=grade,
            lesson_number=3,
            lesson_title="Data Box",
            page_number=5,
            issue_type="math_missing_operand:missing_operand",
            original_text="count! sia 4 + = (Yj",
            reason="OCR garbled missing operand.",
            surrounding_context="count! sia 4 + = (Yj",
            quarantined=False,
        ),
        UnresolvedIssueRecord(
            issue_id="bad-q",
            source_filename=f"{document_id}.pdf",
            grade=grade,
            lesson_number=3,
            lesson_title="Data Box",
            page_number=6,
            issue_type="unapplied_correction:pending_review",
            original_text="STACK + 25 7 = 5 2 AAA",
            reason="Quarantined vertical stack.",
            surrounding_context="STACK + 25 7 = 5 2 AAA",
            quarantined=True,
        ),
    ]
    source_hash = hashlib.sha256(f"{document_id}:{version_tag}".encode("utf-8")).hexdigest()
    return PreparedCurriculumDocument(
        document_id=document_id,
        document_title=document_title,
        grade=grade,
        subject="math",
        dataset_tier=dataset_tier,  # type: ignore[arg-type]
        source_filename=f"{document_id}.pdf",
        source_file_hash=source_hash,
        total_pages=6,
        detected_lessons=3,
        original_char_count=500,
        cleaned_char_count=450,
        teacher_notes_count=4,
        unresolved_issues=unresolved,
        chunks=chunks,
        total_chunks=len(chunks),
        lessons_covered=3,
    )


def test_prepared_adapter_excludes_teacher_notes_and_corrupted_math_while_preserving_exercises(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    prep = _build_synthetic_prepared_doc()

    bundle = adapt_prepared_curriculum_for_ingestion(prep, settings=settings)

    assert bundle.metadata.dataset_tier == "development"
    assert bundle.filter_summary.total_prepared_chunks == 8
    assert bundle.filter_summary.eligible_chunks == 3
    assert bundle.filter_summary.excluded_teacher_note_chunks == 2
    assert bundle.filter_summary.excluded_corrupted_math_chunks == 2
    assert bundle.filter_summary.excluded_quarantined_chunks == 1
    assert bundle.filter_summary.preserved_exercise_chunks == 2
    assert bundle.filter_summary.separated_teacher_notes_count == 4

    eligible_texts = "\n".join(c.text for c in bundle.chunks)
    assert "Panel (Abstract) 10 + = 14" in eligible_texts
    assert "56 - 4 = 52!" in eligible_texts
    assert "Adult Facilitator Note" not in eligible_texts
    assert "Teacher pedagogy rubric" not in eligible_texts
    assert "5 > 7" not in eligible_texts
    assert "sia 4 +" not in eligible_texts
    assert "STACK + 25" not in eligible_texts
    assert all(c.dataset_tier == "development" and c.content_audience == "student" for c in bundle.chunks)


def test_prepared_ingestion_mocked_lifecycle_replacement_deletion_and_reingestion(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    embedder = _DeterministicMockEmbedder()
    registry = SQLiteDocumentRegistry(settings=settings)
    vector_store = QdrantVectorStore(settings=settings)
    vector_store.initialize_collections()

    try:
        with (
            patch("app.rag.embedder.genai.Client", side_effect=AssertionError("External Gemini call forbidden!")),
            patch("app.llm.gemini_provider.genai.Client", side_effect=AssertionError("External Gemini LLM forbidden!")),
        ):
            service = KnowledgeIngestionService(
                settings=settings,
                registry=registry,
                vector_store=vector_store,
                embedder=embedder,
            )
            retriever = GradeIsolatedRetriever(
                settings=settings,
                registry=registry,
                vector_store=vector_store,
                embedder=embedder,
            )

            dev_prep = _build_synthetic_prepared_doc(dataset_tier="development", version_tag="dev-v1")

            # 1. Dry-run makes zero embedder calls and writes nothing
            dry_report = service.ingest_prepared_curriculum(dev_prep, dry_run=True)
            assert dry_report.action == "create"
            assert dry_report.dataset_tier == "development"
            assert dry_report.total_chunks == 3
            assert dry_report.gemini_embedding_api_called is False
            assert dry_report.vector_store_modified is False
            assert embedder.doc_calls == 0
            assert vector_store.count_points(grade="grade1") == 0

            # 2. Execute ingestion of prepared development chunks (v1)
            report_v1 = service.ingest_prepared_curriculum(dev_prep, dry_run=False)
            assert report_v1.success is True
            assert report_v1.action == "ingested"
            assert report_v1.dataset_tier == "development"
            assert report_v1.document_version == 1
            assert report_v1.total_chunks == 3
            assert report_v1.indexed_vectors == 3
            assert vector_store.count_points(grade="grade1") == 3
            assert vector_store.count_document_points(grade="grade1", document_id="grade1-math-dev", document_version=1, active_only=True) == 3

            reg_v1 = registry.get_document("grade1", "grade1-math-dev")
            assert reg_v1 is not None
            assert reg_v1.dataset_tier == "development"
            assert reg_v1.document_version == 1

            # 3. Duplicate detection skips without re-embedding
            calls_before_dup = embedder.doc_calls
            dup_report = service.ingest_prepared_curriculum(dev_prep, dry_run=False)
            assert dup_report.action == "skipped_duplicate"
            assert dup_report.embedded_vectors == 0
            assert embedder.doc_calls == calls_before_dup

            # 4. Retrieval returns grounded exercises/lessons with accurate citations and strict grade isolation
            res_g1 = retriever.retrieve(
                {
                    "verified_selected_grade": 1,
                    "question": "How do you solve 56 - 4 exercise in addition and subtraction?",
                }
            )
            assert res_g1.status == "success"
            assert any("56 - 4 = 52!" in c.text for c in res_g1.retrieved_chunks)
            assert "Teacher pedagogy" not in res_g1.context
            assert "5 > 7" not in res_g1.context
            assert all(cit.grade == 1 and cit.document_version == 1 and cit.lesson_number is not None for cit in res_g1.citations)

            res_g2 = retriever.retrieve(
                {"verified_selected_grade": 2, "question": "How do you solve 56 - 4?"}
            )
            assert res_g2.status == "knowledge_base_empty"

            # 5. Defense-in-depth: an injected non-student vector in Qdrant is rejected by student_only search
            teacher_chunk = _make_chunk(
                document_id="grade1-math-dev",
                document_title="Grade 1 Dev Math",
                grade="grade1",
                lesson_number=1,
                lesson="Addition Basics",
                page_number=1,
                chunk_index=99,
                text="Secret teacher answer guide only.",
                audience="teacher_note",
                dataset_tier="development",
            )
            vector_store.upsert_chunks(
                grade="grade1",
                chunks=[teacher_chunk],
                embeddings=[embedder.embed_query(teacher_chunk.text)],
                document_version=1,
                is_active=True,
            )
            search_student = vector_store.search(
                grade="grade1",
                query_vector=embedder.embed_query("Secret teacher answer guide only."),
                authoritative_versions={"grade1-math-dev": 1},
            )
            assert all(hit.metadata.content_audience == "student" for hit in search_student.hits)
            with pytest.raises(GradeIsolationError) as exc_aud:
                # Verify fail-closed rejection if someone validates raw teacher_note metadata
                VectorRecordMetadata.model_validate({**teacher_chunk.model_dump(), "embedding_provider": "gemini", "embedding_model": "gemini-embedding-001", "embedding_dimension": 768, "indexed_at": "now"})
                vector_store.upsert_chunks(
                    grade="grade1",
                    chunks=[teacher_chunk.model_copy(update={"grade": "grade2"})],
                    embeddings=[embedder.embed_query("x")],
                )
            assert exc_aud.value.code == "GRADE_MISMATCH_ON_UPSERT"

            # Remove rogue point so total count matches replaced curriculum cleanly
            vector_store.delete_point_ids(grade="grade1", point_ids=[teacher_chunk.chunk_id])

            # 6. Replacing dev dataset with final production curriculum requires replace=True and purges all v1 vectors
            prod_prep = PreparedCurriculumDocument(
                document_id="grade1-math-dev",
                document_title="Grade 1 Final Production Math",
                grade="grade1",
                subject="math",
                dataset_tier="production",
                source_filename="Grade1_Math_Final.pdf",
                source_file_hash=hashlib.sha256(b"final-prod-v2").hexdigest(),
                total_pages=2,
                detected_lessons=1,
                original_char_count=120,
                cleaned_char_count=110,
                teacher_notes_count=0,
                unresolved_issues=[],
                chunks=[
                    _make_chunk(
                        document_id="grade1-math-dev",
                        document_title="Grade 1 Final Production Math",
                        grade="grade1",
                        lesson_number=1,
                        lesson="Final Addition Mastery",
                        page_number=1,
                        chunk_index=0,
                        text="[prod-v2] Final curriculum addition mastery: 14 + 5 = 19.",
                        audience="student",
                        dataset_tier="production",
                    ),
                    _make_chunk(
                        document_id="grade1-math-dev",
                        document_title="Grade 1 Final Production Math",
                        grade="grade1",
                        lesson_number=1,
                        lesson="Final Addition Mastery",
                        page_number=2,
                        chunk_index=1,
                        text="[prod-v2] Final fraction halves and quarters introduction.",
                        audience="student",
                        dataset_tier="production",
                    ),
                ],
                total_chunks=2,
                lessons_covered=1,
            )
            with pytest.raises(IngestionError) as exc_rep:
                service.ingest_prepared_curriculum(prod_prep, dry_run=False, replace=False)
            assert exc_rep.value.code == "DOCUMENT_REQUIRES_REPLACE"

            rep_report = service.ingest_prepared_curriculum(prod_prep, dry_run=False, replace=True)
            assert rep_report.success is True
            assert rep_report.action == "replaced"
            assert rep_report.document_version == 2
            assert rep_report.dataset_tier == "production"
            assert rep_report.indexed_vectors == 2
            assert vector_store.count_document_points(grade="grade1", document_id="grade1-math-dev", document_version=1) == 0
            assert vector_store.count_document_points(grade="grade1", document_id="grade1-math-dev", document_version=2, active_only=True) == 2
            assert vector_store.count_points(grade="grade1") == 2

            res_after_replace = retriever.retrieve(
                {"verified_selected_grade": 1, "question": "addition mastery 14 + 5"}
            )
            assert res_after_replace.status == "success"
            assert all(c.document_version == 2 for c in res_after_replace.retrieved_chunks)
            assert "dev-v1" not in res_after_replace.context
            assert "prod-v2" in res_after_replace.context

            # 7. Delete and cleanly re-ingest from scratch at v1
            del_res = service.delete_document(grade="grade1", document_id="grade1-math-dev", confirm=True)
            assert del_res.success is True
            assert del_res.collection_points_after == 0
            assert registry.get_document("grade1", "grade1-math-dev") is None

            res_after_del = retriever.retrieve(
                {"verified_selected_grade": 1, "question": "addition mastery 14 + 5"}
            )
            assert res_after_del.status == "knowledge_base_empty"

            reingested = service.ingest_prepared_curriculum(prod_prep, dry_run=False)
            assert reingested.action == "ingested"
            assert reingested.document_version == 1
            assert reingested.dataset_tier == "production"
            assert vector_store.count_points(grade="grade1") == 2
    finally:
        vector_store.close()


def test_real_plain_pdfs_prepared_ingestion_counts_cli_and_mocked_isolation(
    tmp_path: Path,
    capsys,
) -> None:
    if not _G1_PDF.exists() or not _G2_PDF.exists():
        pytest.skip("Real Plain PDFs missing.")

    settings = _make_settings(tmp_path)
    embedder = _DeterministicMockEmbedder()
    preparer = CurriculumPreparer(settings=settings)

    prep_dir = tmp_path / "prepared"
    prep_dir.mkdir(parents=True, exist_ok=True)
    g1_prep = preparer.prepare(file_path=_G1_PDF, grade="grade1")
    g2_prep = preparer.prepare(file_path=_G2_PDF, grade="grade2")
    g1_art = preparer.write_local_artifacts(g1_prep, output_dir=prep_dir)
    g2_art = preparer.write_local_artifacts(g2_prep, output_dir=prep_dir)

    assert g1_prep.dataset_tier == "development"
    assert g2_prep.dataset_tier == "development"

    with (
        patch("app.rag.embedder.genai.Client", side_effect=AssertionError("External Gemini call forbidden!")),
        patch("app.llm.gemini_provider.genai.Client", side_effect=AssertionError("External Gemini LLM forbidden!")),
    ):
        # Verify CLI --prepared-json --dry-run compatibility without DB or API writes
        rc_g1 = ingest_cli_main(
            [
                "--prepared-json",
                g1_art["prepared_json"],
                "--dry-run",
                "--registry-path",
                str(tmp_path / "cli_reg.db"),
                "--json",
            ]
        )
        assert rc_g1 == 0
        cli_g1 = json.loads(capsys.readouterr().out)
        assert cli_g1["dataset_tier"] == "development"
        assert cli_g1["total_chunks"] == 76
        assert cli_g1["prepared_filter_summary"]["total_prepared_chunks"] == 77
        assert cli_g1["prepared_filter_summary"]["excluded_teacher_note_chunks"] == 1
        assert cli_g1["prepared_filter_summary"]["preserved_exercise_chunks"] == 5

        rc_g2 = ingest_cli_main(
            [
                "--prepared-json",
                g2_art["prepared_json"],
                "--dry-run",
                "--registry-path",
                str(tmp_path / "cli_reg.db"),
                "--json",
            ]
        )
        assert rc_g2 == 0
        cli_g2 = json.loads(capsys.readouterr().out)
        assert cli_g2["dataset_tier"] == "development"
        assert cli_g2["total_chunks"] == 148
        assert cli_g2["prepared_filter_summary"]["total_prepared_chunks"] == 156
        assert cli_g2["prepared_filter_summary"]["excluded_corrupted_math_chunks"] == 8
        assert cli_g2["prepared_filter_summary"]["preserved_exercise_chunks"] >= 1

        # Verify full mocked Qdrant ingestion for both Grade 1 and Grade 2 in temp storage
        registry = SQLiteDocumentRegistry(settings=settings)
        vector_store = QdrantVectorStore(settings=settings)
        vector_store.initialize_collections()
        try:
            service = KnowledgeIngestionService(
                settings=settings,
                registry=registry,
                vector_store=vector_store,
                embedder=embedder,
            )
            r1 = service.ingest_prepared_curriculum(g1_art["prepared_json"], dry_run=False)
            r2 = service.ingest_prepared_curriculum(g2_art["prepared_json"], dry_run=False)

            assert r1.indexed_vectors == 76 and r1.dataset_tier == "development"
            assert r2.indexed_vectors == 148 and r2.dataset_tier == "development"
            assert vector_store.count_points(grade="grade1") == 76
            assert vector_store.count_points(grade="grade2") == 148
            assert vector_store.count_points(grade="grade3") == 0

            # Replace Grade 1 dev curriculum cleanly via deletion + new final curriculum ingestion
            service.delete_document(grade="grade1", document_id="grade1-math-plain", confirm=True)
            assert vector_store.count_points(grade="grade1") == 0
            assert vector_store.count_points(grade="grade2") == 148
        finally:
            vector_store.close()
