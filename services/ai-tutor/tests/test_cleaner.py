"""Tests for educational text cleaning and mathematical content preservation."""

from app.ingestion.cleaner import clean_pages, clean_text
from app.schemas.knowledge import ExtractedPage


def test_preserves_mathematical_symbols_superscripts_fractions_and_negatives() -> None:
    raw = (
        "## Lesson: Powers, Fractions, and Negatives\r\n"
        "1. Superscripts: x² + y³ = z², 5^2 = 25 cm².\r\n"
        "2. Fractions: ½ + ¼ = ¾ and 3/4 + 1/8 = 7/8.\r\n"
        "3. Negative & decimal values: -5.25 + (-3.75) = -9.00, -12 < -4.\r\n"
        "4. Symbols: a × b ÷ c ≠ 0, √16 = 4, x ≤ y ≥ 2.\r\n"
        "Example 1: Solve 2x - 5 = 9.\r\n"
        "Question: What is 3/4 of 20?\r\n"
        "Answer: 15.\r\n"
    )

    cleaned = clean_text(raw)

    for expected in (
        "## Lesson: Powers, Fractions, and Negatives",
        "x² + y³ = z²",
        "5^2 = 25 cm²",
        "½ + ¼ = ¾",
        "3/4 + 1/8 = 7/8",
        "-5.25 + (-3.75) = -9.00",
        "-12 < -4",
        "a × b ÷ c ≠ 0",
        "√16 = 4",
        "x ≤ y ≥ 2",
        "Example 1: Solve 2x - 5 = 9.",
        "Question: What is 3/4 of 20?",
        "Answer: 15.",
    ):
        assert expected in cleaned


def test_normalizes_whitespace_control_chars_and_safe_hyphen_wraps() -> None:
    raw = (
        "Addi-\ntion of   fractions\t\twith   unlike\x00\x07\ufffd\n"
        "denominators requires finding a common\n"
        "multiple.\n\n\n\n"
        "Subtraction: 12 -\n4 = 8 must not join numbers."
    )

    cleaned = clean_text(raw)

    assert "Addition of fractions with unlike denominators requires finding a common multiple." in cleaned
    assert "\x00" not in cleaned
    assert "\ufffd" not in cleaned
    assert "124" not in cleaned
    assert "12 -" in cleaned


def test_removes_repeated_headers_and_footers_across_pages() -> None:
    pages = [
        ExtractedPage(
            page_number=1,
            source_label="page 1",
            raw_text="Intellia Math Workbook\nLesson 1: Whole Numbers\nCount from 1 to 100.\nPage 1",
        ),
        ExtractedPage(
            page_number=2,
            source_label="page 2",
            raw_text="Intellia Math Workbook\nExample 1: 45 + 15 = 60.\nPage 2",
        ),
        ExtractedPage(
            page_number=3,
            source_label="page 3",
            raw_text="Intellia Math Workbook\nQuestion: What is 90 - 25?\nAnswer: 65.\nPage 3",
        ),
    ]

    cleaned = clean_pages(pages)

    assert all("Intellia Math Workbook" not in p.cleaned_text for p in cleaned)
    assert all("Page 1" not in p.cleaned_text and "Page 2" not in p.cleaned_text for p in cleaned)
    assert "Example 1: 45 + 15 = 60." in cleaned[1].cleaned_text
    assert "Answer: 65." in cleaned[2].cleaned_text
