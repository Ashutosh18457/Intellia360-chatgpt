"""Tests for Phase 5 RetrievalRequest validation and conservative QueryProcessor normalization."""

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.rag.query_processor import QueryProcessor, QueryValidationError
from app.schemas.retrieval import RetrievalRequest, grade_int_to_grade_id


def _settings(**overrides) -> Settings:
    params = {
        "_env_file": None,
        "APP_ENV": "test",
        "LOG_LEVEL": "WARNING",
    }
    params.update(overrides)
    return Settings(**params)


@pytest.mark.parametrize("bad_grade", [0, 13, -1, "grade5", "5", None, True, False, 5.5])
def test_retrieval_request_rejects_invalid_grades(bad_grade) -> None:
    with pytest.raises(ValidationError):
        RetrievalRequest(
            question="How do I add fractions?",
            verified_selected_grade=bad_grade,  # type: ignore[arg-type]
        )


def test_retrieval_request_accepts_all_canonical_grades_1_to_12() -> None:
    for grade in range(1, 13):
        req = RetrievalRequest(
            question="What is 1/2 + 1/2?",
            verified_selected_grade=grade,
            subject="math",
            chapter="Chapter 1",
            lesson="Lesson 1",
            topic="Fractions",
            request_id="req-123",
        )
        assert req.verified_selected_grade == grade
        assert grade_int_to_grade_id(grade) == f"grade{grade}"


@pytest.mark.parametrize("bad_question", ["", "   \t\n  ", "hello\x00world"])
def test_retrieval_request_rejects_empty_or_null_questions(bad_question: str) -> None:
    with pytest.raises(ValidationError):
        RetrievalRequest(
            question=bad_question,
            verified_selected_grade=5,
        )


def test_retrieval_request_rejects_malformed_metadata_filters() -> None:
    with pytest.raises(ValidationError):
        RetrievalRequest(
            question="What is a prime number?",
            verified_selected_grade=5,
            subject="BAD SUBJECT!",
        )
    with pytest.raises(ValidationError):
        RetrievalRequest(
            question="What is a prime number?",
            verified_selected_grade=5,
            lesson="   ",
        )
    with pytest.raises(ValidationError):
        RetrievalRequest(
            question="What is a prime number?",
            verified_selected_grade=5,
            request_id="bad id with spaces",
        )


def test_query_processor_preserves_math_unicode_and_multilingual_text() -> None:
    processor = QueryProcessor(settings=_settings())

    math_q = "   Solve:  3/4 + 1/2 = 5/4,  (-5)² = 25,  √9 = 3,  x ≥ -3.14  "
    processed = processor.process(math_q)
    assert processed.normalized_question == "Solve: 3/4 + 1/2 = 5/4, (-5)² = 25, √9 = 3, x ≥ -3.14"
    assert processed.estimated_token_count >= 5

    # Vulgar fractions and multilingual educational question remain intact without NFKC mangling
    multilingual = processor.process("  ¿Cuánto es ½ + ¼?  गणित 3.5 × 2 = 7  ")
    assert "½ + ¼" in multilingual.normalized_question
    assert "¿Cuánto es" in multilingual.normalized_question
    assert "गणित" in multilingual.normalized_question


def test_query_processor_enforces_char_and_token_limits() -> None:
    processor = QueryProcessor(
        settings=_settings(RETRIEVAL_MAX_QUERY_CHARS=50, RETRIEVAL_MAX_QUERY_TOKENS=20)
    )
    with pytest.raises(QueryValidationError) as exc_chars:
        processor.process("a" * 51)
    assert exc_chars.value.code == "QUERY_TOO_LONG"

    token_bounded = QueryProcessor(
        settings=_settings(RETRIEVAL_MAX_QUERY_CHARS=2000, RETRIEVAL_MAX_QUERY_TOKENS=16)
    )
    with pytest.raises(QueryValidationError) as exc_tokens:
        token_bounded.process(" ".join(["fractions"] * 25))
    assert exc_tokens.value.code == "QUERY_TOKEN_LIMIT_EXCEEDED"
