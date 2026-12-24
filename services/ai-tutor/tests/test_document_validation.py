"""Tests for document file, size, signature, format, and encoding validation."""

from pathlib import Path

import pytest

from app.ingestion.validator import DocumentValidationError, validate_document_file

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_valid_pdf_txt_md_pass_validation() -> None:
    fmt_pdf, raw_pdf = validate_document_file(
        FIXTURES / "sample_math_grade5.pdf",
        max_size_bytes=5_000_000,
    )
    fmt_txt, raw_txt = validate_document_file(
        FIXTURES / "sample_math_grade4.txt",
        max_size_bytes=5_000_000,
    )
    fmt_md, raw_md = validate_document_file(
        FIXTURES / "sample_math_grade5.md",
        max_size_bytes=5_000_000,
    )

    assert fmt_pdf == "pdf" and len(raw_pdf) > 0
    assert fmt_txt == "txt" and len(raw_txt) > 0
    assert fmt_md == "md" and len(raw_md) > 0


def test_empty_document_rejected() -> None:
    with pytest.raises(DocumentValidationError) as exc_info:
        validate_document_file(FIXTURES / "empty.txt", max_size_bytes=5_000_000)
    assert exc_info.value.code == "EMPTY_DOCUMENT"


def test_whitespace_only_text_rejected(tmp_path: Path) -> None:
    blank = tmp_path / "blank.txt"
    blank.write_text("   \n\t\n  ", encoding="utf-8")

    with pytest.raises(DocumentValidationError) as exc_info:
        validate_document_file(blank, max_size_bytes=5_000_000)
    assert exc_info.value.code == "EMPTY_DOCUMENT"


def test_unsupported_format_rejected(tmp_path: Path) -> None:
    unsupported = tmp_path / "lesson.docx"
    unsupported.write_bytes(b"PK\x03\x04fake-docx")

    with pytest.raises(DocumentValidationError) as exc_info:
        validate_document_file(unsupported, max_size_bytes=5_000_000)
    assert exc_info.value.code == "UNSUPPORTED_FORMAT"


def test_invalid_pdf_signature_rejected(tmp_path: Path) -> None:
    fake_pdf = tmp_path / "fake.pdf"
    fake_pdf.write_text("Not actually a PDF", encoding="utf-8")

    with pytest.raises(DocumentValidationError) as exc_info:
        validate_document_file(fake_pdf, max_size_bytes=5_000_000)
    assert exc_info.value.code == "INVALID_FILE_SIGNATURE"


def test_invalid_utf8_encoding_rejected() -> None:
    with pytest.raises(DocumentValidationError) as exc_info:
        validate_document_file(FIXTURES / "invalid_utf8.txt", max_size_bytes=5_000_000)
    assert exc_info.value.code == "INVALID_ENCODING"


def test_binary_null_bytes_in_text_file_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "binary_masquerade.txt"
    bad.write_bytes(b"math\x00\x01\x02")

    with pytest.raises(DocumentValidationError) as exc_info:
        validate_document_file(bad, max_size_bytes=5_000_000)
    assert exc_info.value.code == "INVALID_FILE_SIGNATURE"


def test_oversized_file_rejected() -> None:
    with pytest.raises(DocumentValidationError) as exc_info:
        validate_document_file(
            FIXTURES / "sample_math_grade4.txt",
            max_size_bytes=50,
        )
    assert exc_info.value.code == "FILE_TOO_LARGE"
