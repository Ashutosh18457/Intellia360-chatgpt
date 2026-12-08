"""Tests for strict curriculum metadata validation."""

import pytest

from app.ingestion.validator import DocumentValidationError, validate_metadata
from app.schemas.knowledge import VALID_GRADES


def _base_meta() -> dict[str, str]:
    return {
        "document_id": "math-g4-fractions-01",
        "document_title": "Fractions and Decimals",
        "grade": "grade4",
        "subject": "math",
        "chapter": "Chapter 2: Fractions",
        "lesson": "Lesson 1: Comparing Fractions",
        "topic": "Equivalent Fractions",
    }


def test_accepts_all_canonical_grades_grade1_to_grade12() -> None:
    assert len(VALID_GRADES) == 12
    for grade in VALID_GRADES:
        meta = validate_metadata({**_base_meta(), "grade": grade})
        assert meta.grade == grade
        assert meta.subject == "math"


@pytest.mark.parametrize("bad_grade", ["grade0", "grade13", "Grade 4", "4", "", "all", None])
def test_rejects_invalid_or_missing_grade(bad_grade) -> None:
    payload = _base_meta()
    if bad_grade is None:
        payload.pop("grade")
    else:
        payload["grade"] = bad_grade

    with pytest.raises(DocumentValidationError) as exc_info:
        validate_metadata(payload)
    assert exc_info.value.code == "INVALID_METADATA"


@pytest.mark.parametrize("missing_field", ["document_id", "document_title", "chapter", "lesson", "topic"])
def test_rejects_missing_required_curriculum_metadata(missing_field: str) -> None:
    payload = _base_meta()
    payload.pop(missing_field)

    with pytest.raises(DocumentValidationError) as exc_info:
        validate_metadata(payload)
    assert exc_info.value.code == "INVALID_METADATA"


def test_supports_future_subjects_via_normalized_metadata() -> None:
    meta = validate_metadata({**_base_meta(), "subject": "Science"})
    assert meta.subject == "science"


def test_never_guesses_grade_from_filename_when_metadata_grade_missing() -> None:
    # Even if a caller names a file 'sample_math_grade4.txt', omitting grade must fail.
    payload = _base_meta()
    payload.pop("grade")
    with pytest.raises(DocumentValidationError) as exc_info:
        validate_metadata(payload)
    assert exc_info.value.code == "INVALID_METADATA"
