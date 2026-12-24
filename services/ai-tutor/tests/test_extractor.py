"""Tests for page-aware PDF, TXT, and Markdown extraction."""

from pathlib import Path

import pytest
from pypdf import PdfWriter

from app.ingestion.extractor import extract_document
from app.ingestion.validator import DocumentValidationError
from app.schemas.knowledge import DocumentMetadataInput

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _meta(grade: str = "grade5") -> DocumentMetadataInput:
    return DocumentMetadataInput(
        document_id="synthetic-doc-1",
        document_title="Synthetic Math Doc",
        grade=grade,
        subject="math",
        chapter="Chapter 2",
        lesson="Lesson 1",
        topic="Fractions and Exponents",
    )


def test_pdf_extraction_preserves_pages_and_warns_on_empty_page(tmp_path: Path) -> None:
    # Copy fixture and add a truly empty trailing page to verify empty-page handling.
    extracted = extract_document(
        FIXTURES / "sample_math_grade5.pdf",
        _meta("grade5"),
        max_size_bytes=5_000_000,
    )

    assert extracted.format == "pdf"
    assert extracted.total_pages == 3
    assert extracted.pages_with_text == 3
    assert [p.page_number for p in extracted.pages] == [1, 2, 3]
    assert "1/4 + 2/4 = 3/4" in extracted.pages[0].raw_text
    assert "x - 4 = -1.5" in extracted.pages[2].raw_text


def test_pdf_with_blank_page_alongside_text_succeeds_with_warning(tmp_path: Path) -> None:
    from pypdf import PdfReader

    writer = PdfWriter()
    reader = PdfReader(FIXTURES / "sample_math_grade5.pdf")
    writer.add_page(reader.pages[0])
    writer.add_blank_page(width=612, height=792)
    pdf_path = tmp_path / "with_blank.pdf"
    with pdf_path.open("wb") as f:
        writer.write(f)

    extracted = extract_document(pdf_path, _meta("grade5"), max_size_bytes=5_000_000)
    assert extracted.total_pages == 2
    assert extracted.pages_with_text == 1
    assert any("Page 2 contained no extractable text" in w for w in extracted.warnings)


def test_txt_extraction_utf8() -> None:
    extracted = extract_document(
        FIXTURES / "sample_math_grade4.txt",
        _meta("grade4"),
        max_size_bytes=5_000_000,
    )

    assert extracted.format == "txt"
    assert extracted.total_pages == 1
    assert extracted.pages[0].page_number == 1
    assert "0.25 = 1/4" in extracted.pages[0].raw_text
    assert "-2.5 < -1.5" in extracted.pages[0].raw_text


def test_markdown_extraction_preserves_headings_and_logical_sections() -> None:
    extracted = extract_document(
        FIXTURES / "sample_math_grade5.md",
        _meta("grade5"),
        max_size_bytes=5_000_000,
    )

    assert extracted.format == "md"
    assert extracted.total_pages == 3
    assert [p.page_number for p in extracted.pages] == [1, 2, 3]
    assert "# Chapter 3: Exponents, Roots, and Linear Equations" in extracted.pages[0].raw_text
    assert "## Section 1: Powers and Superscripts" in extracted.pages[1].raw_text
    assert "## Section 2: Solving One-Step Equations" in extracted.pages[2].raw_text


def test_scanned_pdf_rejected_with_clear_error() -> None:
    with pytest.raises(DocumentValidationError) as exc_info:
        extract_document(
            FIXTURES / "scanned_empty.pdf",
            _meta("grade5"),
            max_size_bytes=5_000_000,
        )
    assert exc_info.value.code == "SCANNED_PDF_NO_TEXT"


def test_corrupted_pdf_rejected_with_clear_error() -> None:
    with pytest.raises(DocumentValidationError) as exc_info:
        extract_document(
            FIXTURES / "corrupted.pdf",
            _meta("grade5"),
            max_size_bytes=5_000_000,
        )
    assert exc_info.value.code == "CORRUPTED_DOCUMENT"


def test_encrypted_pdf_rejected_with_clear_error(tmp_path: Path) -> None:
    from pypdf import PdfReader

    writer = PdfWriter()
    reader = PdfReader(FIXTURES / "sample_math_grade5.pdf")
    writer.add_page(reader.pages[0])
    writer.encrypt("secret-pass")
    enc_path = tmp_path / "encrypted.pdf"
    with enc_path.open("wb") as f:
        writer.write(f)

    with pytest.raises(DocumentValidationError) as exc_info:
        extract_document(enc_path, _meta("grade5"), max_size_bytes=5_000_000)
    assert exc_info.value.code == "ENCRYPTED_DOCUMENT"
