"""End-to-end tests for the Phase 2 document-processing pipeline and inspection CLI."""

from pathlib import Path

from app.ingestion.pipeline import process_document, process_document_safe
from scripts.inspect_document import main as inspect_cli_main

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _meta(doc_id: str = "g5-math-wb", grade: str = "grade5") -> dict[str, str]:
    return {
        "document_id": doc_id,
        "document_title": "Synthetic Fractions and Exponents",
        "grade": grade,
        "subject": "math",
        "chapter": "Chapter 2: Fractions and Decimals",
        "lesson": "Lesson 1: Operations",
        "topic": "Fractions, Negatives, and Exponents",
    }


def test_complete_pipeline_pdf_produces_summary_and_chunks() -> None:
    result = process_document(FIXTURES / "sample_math_grade5.pdf", _meta())

    assert result.success is True
    assert result.summary.document_id == "g5-math-wb"
    assert result.summary.grade == "grade5"
    assert result.summary.subject == "math"
    assert result.summary.total_pages == 3
    assert result.summary.pages_containing_text == 2  # Page 2 had only repeated header/footer
    assert result.summary.total_chunks >= 2
    assert result.summary.min_chunk_token_count >= 1
    assert result.summary.max_chunk_token_count <= 200
    assert result.summary.average_chunk_token_count >= result.summary.min_chunk_token_count
    assert result.summary.errors == []

    for chunk in result.chunks:
        assert chunk.grade == "grade5"
        assert chunk.subject == "math"
        assert chunk.page_number in (1, 3)
        assert len(chunk.content_hash) == 64


def test_repeated_pipeline_processing_is_consistent() -> None:
    run1 = process_document(FIXTURES / "sample_math_grade5.md", _meta("g5-md", "grade5"))
    run2 = process_document(FIXTURES / "sample_math_grade5.md", _meta("g5-md", "grade5"))

    assert [c.chunk_id for c in run1.chunks] == [c.chunk_id for c in run2.chunks]
    assert [c.content_hash for c in run1.chunks] == [c.content_hash for c in run2.chunks]
    assert [c.text for c in run1.chunks] == [c.text for c in run2.chunks]


def test_safe_pipeline_returns_structured_error_for_scanned_pdf() -> None:
    result, err = process_document_safe(FIXTURES / "scanned_empty.pdf", _meta())
    assert result is None
    assert err is not None
    assert err.code == "SCANNED_PDF_NO_TEXT"


def test_inspection_cli_succeeds_and_exports_json(tmp_path: Path, capsys) -> None:
    out_json = tmp_path / "inspect.inspection.json"
    exit_code = inspect_cli_main(
        [
            str(FIXTURES / "sample_math_grade4.txt"),
            "--document-id",
            "g4-cli-test",
            "--title",
            "Grade 4 Fractions",
            "--grade",
            "grade4",
            "--subject",
            "math",
            "--chapter",
            "Chapter 1",
            "--lesson",
            "Lesson 1",
            "--topic",
            "Fractions and Decimals",
            "--samples",
            "2",
            "--json-out",
            str(out_json),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "=== DOCUMENT METADATA ===" in captured.out
    assert "Grade         : grade4" in captured.out
    assert out_json.exists()
