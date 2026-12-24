"""Phase 7.5.1 regression tests for lesson-aware parsing, cleaning, math validation, corrections, and CLI."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from app.ingestion.cleaner import clean_curriculum_section, clean_text
from app.ingestion.curriculum_corrections import (
    apply_reviewed_corrections_to_span,
    can_apply_correction,
)
from app.ingestion.curriculum_preparer import CurriculumPreparer
from app.ingestion.extractor import extract_document, extract_document_lesson_aware
from app.ingestion.math_validator import validate_mathematical_content
from app.ingestion.validator import DocumentValidationError
from app.schemas.curriculum_prep import CorrectionProposal, HeadingDetectionConfig
from app.schemas.knowledge import DocumentMetadataInput
from scripts.prepare_curriculum import main as prepare_cli_main

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_G1_PDF = _SERVICE_ROOT / "knowledge_base" / "documents" / "grade1" / "mathematics" / "Grade1_Math_Plain.pdf"
_G2_PDF = _SERVICE_ROOT / "knowledge_base" / "documents" / "grade2" / "mathematics" / "Grade2_Math_Plain.pdf"


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _make_pdf_bytes(pages_ops: list[list[tuple[str, int, int, str]]]) -> bytes:
    """Build a minimal deterministic multi-page PDF with Helvetica (F1) & Helvetica-Bold (F2) fonts."""
    objects: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: F1 Helvetica, 4: F2 Helvetica-Bold
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    page_refs: list[str] = []
    next_id = 5
    page_objs: list[bytes] = []
    stream_objs: list[bytes] = []

    for ops in pages_ops:
        lines = ["BT"]
        for font_key, size, y_pos, txt in ops:
            lines.append(f"/{font_key} {size} Tf 1 0 0 1 72 {y_pos} Tm ({_pdf_escape(txt)}) Tj")
        lines.append("ET")
        stream_data = "\n".join(lines).encode("latin1")
        p_id = next_id
        s_id = next_id + 1
        next_id += 2
        page_refs.append(f"{p_id} 0 R")
        page_objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {s_id} 0 R >>".encode("ascii")
        )
        stream_objs.append(
            f"<< /Length {len(stream_data)} >>\nstream\n".encode("ascii") + stream_data + b"\nendstream"
        )

    objects.append(f"<< /Type /Pages /Kids [{' '.join(page_refs)}] /Count {len(page_refs)} >>".encode("ascii"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    for p_obj, s_obj in zip(page_objs, stream_objs):
        objects.append(p_obj)
        objects.append(s_obj)

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj_id, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _build_synthetic_reportlab_pdf(path: Path) -> None:
    """Create a multi-page synthetic curriculum PDF with mid-page lesson transitions and teacher notes."""
    pages_ops = [
        [
            ("F2", 18, 740, "Grade 1 Mathematics"),
            ("F2", 14, 710, "Addition Basics"),
            ("F1", 10, 690, "Adding apples together: 2 + 3 = 5."),
            ("F1", 10, 675, "Teacher Note: Encourage students to count on from 3."),
            ("F1", 10, 660, "="),
            ("F1", 10, 645, "24242=6"),
            ("F2", 14, 610, "Subtraction Basics"),
            ("F1", 10, 590, "Taking away oranges: 7 - 3 = 4."),
            ("F1", 10, 575, "Adult Facilitator Note: Remind students that taking away reduces the whole."),
        ],
        [
            ("F1", 10, 730, "Continuing subtraction examples on page two: 9 - 4 = 5."),
            ("F1", 10, 715, "Facilitator Note: Compare 9 - 4 = 5 with 5 + 4 = 9."),
            ("F2", 14, 680, "Telling Time"),
            ("F1", 10, 660, "The short hour hand points to 3 at 3:00."),
        ],
    ]
    path.write_bytes(_make_pdf_bytes(pages_ops))


def test_lesson_aware_parsing_midpage_multipage_and_backward_compatibility(tmp_path: Path) -> None:
    pdf_path = tmp_path / "synthetic_grade1.pdf"
    _build_synthetic_reportlab_pdf(pdf_path)

    meta = DocumentMetadataInput(
        document_id="syn-g1",
        document_title="Synthetic Grade 1",
        grade="grade1",
        subject="math",
        chapter="C1",
        lesson="All",
        topic="Math",
    )

    # 1. Existing page-based parser remains 100% backward compatible (2 pages)
    page_doc = extract_document(pdf_path, meta, max_size_bytes=5 * 1024 * 1024)
    assert page_doc.total_pages == 2
    assert len(page_doc.pages) == 2

    # 2. Lesson-aware parser handles mid-page transitions, multiple headings/page, and multi-page lessons
    cfg = HeadingDetectionConfig(
        enabled=True,
        heading_font_size=14.0,
        title_font_size=18.0,
        required_font_substring="Bold",
        expected_headings=["Addition Basics", "Subtraction Basics", "Telling Time"],
        fail_on_missing_headings=True,
    )
    _, sections = extract_document_lesson_aware(
        pdf_path, meta, max_size_bytes=5 * 1024 * 1024, heading_config=cfg
    )
    assert [s.lesson_title for s in sections] == ["Addition Basics", "Subtraction Basics", "Telling Time"]
    assert sections[0].page_range == "1"
    assert sections[1].start_page == 1 and sections[1].end_page == 2 and sections[1].page_range == "1-2"
    assert sections[2].page_range == "2"

    # 3. Missing / mismatched expected headings fail closed safely
    bad_cfg = HeadingDetectionConfig(
        enabled=True,
        heading_font_size=14.0,
        title_font_size=18.0,
        required_font_substring="Bold",
        expected_headings=["Addition Basics", "Missing Topic"],
        fail_on_missing_headings=True,
    )
    with pytest.raises(DocumentValidationError) as exc_miss:
        extract_document_lesson_aware(pdf_path, meta, max_size_bytes=5 * 1024 * 1024, heading_config=bad_cfg)
    assert exc_miss.value.code == "LESSON_BOUNDARIES_UNRELIABLE"

    # 4. PDF missing headings at configured font size fails cleanly
    wrong_font_cfg = HeadingDetectionConfig(
        enabled=True,
        heading_font_size=24.0,
        required_font_substring="Bold",
        fail_on_missing_headings=True,
    )
    with pytest.raises(DocumentValidationError) as exc_none:
        extract_document_lesson_aware(pdf_path, meta, max_size_bytes=5 * 1024 * 1024, heading_config=wrong_font_cfg)
    assert exc_none.value.code == "LESSON_BOUNDARIES_UNRELIABLE"


def test_math_validator_and_reviewed_correction_workflow(tmp_path: Path) -> None:
    pdf_path = tmp_path / "synthetic_grade1.pdf"
    _build_synthetic_reportlab_pdf(pdf_path)

    # Verify math validator categories safely without unrestricted eval
    sample_text = (
        "Valid math: 2 + 3 = 5 and 25 > 19.\n"
        "Broken div: 30 + 5 = 6.\n"
        "Missing operand: 4 gal + 3 gal + gal = 12 gal.\n"
        "Ambiguous OCR: 24242=6\n"
        "Unsupported unit/algebra: 2x + 5 = 15 and $1 = 100¢.\n"
    )
    items = validate_mathematical_content(
        text=sample_text,
        grade="grade1",
        lesson_number=1,
        lesson_title="Division Check",
        page_number=1,
    )
    statuses = {it.expression: it.status for it in items}
    assert statuses["2 + 3 = 5"] == "valid"
    assert statuses["25 > 19"] == "valid"
    assert statuses["30 + 5 = 6"] == "invalid"
    assert any(it.status == "missing_operand" and "gal" in it.expression for it in items)
    assert any(it.status == "ambiguous" and "24242=6" in it.expression for it in items)
    assert any(it.status == "unsupported" for it in items)

    # Approved+certain correction applies; pending/uncertain correction does NOT apply and quarantines cleanly
    approved = CorrectionProposal(
        correction_id="c-ok",
        source_filename="synthetic_grade1.pdf",
        grade="grade1",
        lesson="Addition Basics",
        lesson_number=1,
        page_number=1,
        original_text="24242=6",
        proposed_text="2 + 2 + 2 = 6",
        reason="Verified repeated addition.",
        surrounding_context="24242=6",
        review_status="approved",
        confidence="high",
        uncertain=False,
    )
    unapproved = CorrectionProposal(
        correction_id="c-bad",
        source_filename="synthetic_grade1.pdf",
        grade="grade1",
        lesson="Addition Basics",
        lesson_number=1,
        page_number=1,
        original_text="2 + 3 = 5",
        proposed_text="9 + 9 = 18",
        reason="Should NEVER apply because unapproved.",
        surrounding_context="Adding apples together: 2 + 3 = 5.",
        review_status="pending_review",
        confidence="low",
        uncertain=True,
        quarantine_if_unapplied=True,
    )
    assert can_apply_correction(approved) is True
    assert can_apply_correction(unapproved) is False

    repaired, applied, skipped, unresolved, q_frags = apply_reviewed_corrections_to_span(
        text="Adding apples together: 2 + 3 = 5.\n24242=6",
        source_filename="synthetic_grade1.pdf",
        grade="grade1",
        lesson_number=1,
        lesson_title="Addition Basics",
        page_number=1,
        proposals=[approved, unapproved],
    )
    assert "2 + 2 + 2 = 6" in repaired
    assert "9 + 9 = 18" not in repaired
    assert [c.correction_id for c in applied] == ["c-ok"]
    assert [c.correction_id for c in skipped] == ["c-bad"]
    assert len(unresolved) == 1 and len(q_frags) == 1


def test_teacher_notes_separated_zero_cross_lesson_and_deterministic(tmp_path: Path) -> None:
    pdf_path = tmp_path / "synthetic_grade1.pdf"
    _build_synthetic_reportlab_pdf(pdf_path)

    cfg = HeadingDetectionConfig(
        enabled=True,
        heading_font_size=14.0,
        title_font_size=18.0,
        required_font_substring="Bold",
        expected_headings=["Addition Basics", "Subtraction Basics", "Telling Time"],
        fail_on_missing_headings=True,
    )
    approved = CorrectionProposal(
        correction_id="c-ok",
        source_filename="synthetic_grade1.pdf",
        grade="grade1",
        lesson="Addition Basics",
        lesson_number=1,
        page_number=1,
        original_text="24242=6",
        proposed_text="2 + 2 + 2 = 6",
        reason="Verified repeated addition.",
        surrounding_context="24242=6",
        review_status="approved",
        confidence="high",
        uncertain=False,
    )

    preparer = CurriculumPreparer()
    p1 = preparer.prepare(file_path=pdf_path, grade="grade1", heading_config=cfg, corrections=[approved])
    p2 = preparer.prepare(file_path=pdf_path, grade="grade1", heading_config=cfg, corrections=[approved])

    assert p1.cross_lesson_chunks == 0
    assert p1.teacher_notes_count == 3
    assert {n.marker_type for n in p1.teacher_notes} == {"Teacher Note", "Facilitator Note", "Adult Facilitator Note"}
    for ch in p1.chunks:
        assert "Teacher Note:" not in ch.text
        assert "Facilitator Note:" not in ch.text
        assert ch.content_audience == "student"
        assert ch.grade == "grade1"
        assert ch.source_filename == "synthetic_grade1.pdf"
        assert len(ch.source_file_hash or "") == 64

    assert [c.chunk_id for c in p1.chunks] == [c.chunk_id for c in p2.chunks]
    assert [c.content_hash for c in p1.chunks] == [c.content_hash for c in p2.chunks]

    # Verify preserve valid math/negative/currency/comparison in cleaner without altering clean_text compatibility
    assert clean_text("5 - 8 = -3\n$4 + $5 = $9\n25 > 19") == "5 - 8 = -3\n$4 + $5 = $9\n25 > 19"


def test_real_plain_pdfs_dry_run_cli_and_no_external_api_or_qdrant_calls(tmp_path: Path, capsys) -> None:
    if not _G1_PDF.exists() or not _G2_PDF.exists():
        pytest.skip("Real Plain PDFs missing.")

    # Fail test immediately if any Gemini/Groq/Qdrant client gets instantiated during preparation!
    with (
        patch("app.rag.embedder.genai.Client", side_effect=AssertionError("Must not call Gemini embeddings!")),
        patch("app.llm.gemini_provider.genai.Client", side_effect=AssertionError("Must not call Gemini LLM!")),
        patch("app.rag.vector_store.QdrantClient", side_effect=AssertionError("Must not open/write Qdrant!")),
    ):
        rc_dry = prepare_cli_main(["--grade", "all", "--json"])
        assert rc_dry == 0
        out = json.loads(capsys.readouterr().out)
        assert out["mode"] == "dry_run"
        assert out["external_api_calls"] == 0
        assert out["qdrant_writes"] == 0
        docs = {d["grade"]: d for d in out["documents"]}
        assert docs["grade1"]["detected_lessons"] == 24
        assert docs["grade2"]["detected_lessons"] == 40
        assert docs["grade1"]["cross_lesson_chunks"] == 0
        assert docs["grade2"]["cross_lesson_chunks"] == 0

        # Execute local derivative output strictly inside tmp_path
        rc_exec = prepare_cli_main(["--grade", "grade1", "--execute", "--output-dir", str(tmp_path / "out"), "--json"])
        assert rc_exec == 0
        exec_out = json.loads(capsys.readouterr().out)
        assert exec_out["mode"] == "execute"
        art = exec_out["documents"][0]["artifacts"]
        assert Path(art["prepared_json"]).exists()
        assert Path(art["chunks_jsonl"]).exists()
        assert Path(art["teacher_notes_jsonl"]).exists()
        assert Path(art["corrections_review_json"]).exists()
