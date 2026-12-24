"""Tests for Phase 6 deterministic AnswerValidator checks and trusted citation mapping."""

from app.config import Settings
from app.generation.answer_validator import AnswerValidator
from app.schemas.llm import StructuredLLMOutput
from app.schemas.retrieval import SourceCitation


def _cit(cid: str = "S1") -> SourceCitation:
    return SourceCitation(
        citation_id=cid,
        document_id="real-doc-id",
        document_title="Real Grade 5 Title",
        document_version=2,
        grade=5,
        subject="math",
        chapter="Chapter 2",
        lesson="Lesson 1: Fractions",
        topic="LCD",
        page_number=7,
        chunk_id=f"chunk-{cid}",
        similarity_score=0.81,
    )


def test_answer_validator_accepts_valid_answer_and_resolves_trusted_citations() -> None:
    validator = AnswerValidator(settings=Settings(_env_file=None))
    parsed = StructuredLLMOutput(
        status="answered",
        answer="Convert 1/2 to 2/4 so 3/4 + 2/4 = 5/4 [S1].",
        citation_ids=["S1"],
    )
    res, cits = validator.validate(parsed=parsed, allowed_citations=[_cit("S1")])
    assert res.valid is True
    assert len(cits) == 1
    assert cits[0].document_title == "Real Grade 5 Title"
    assert cits[0].page_number == 7


def test_answer_validator_rejects_missing_invalid_and_fabricated_citations() -> None:
    validator = AnswerValidator(settings=Settings(_env_file=None))

    missing = StructuredLLMOutput(status="answered", answer="3/4 + 1/2 = 5/4.", citation_ids=[])
    r1, c1 = validator.validate(parsed=missing, allowed_citations=[_cit("S1")])
    assert not r1.valid and r1.failure_code == "MISSING_CITATIONS" and c1 == []

    unknown = StructuredLLMOutput(status="answered", answer="Fact [S9].", citation_ids=["S9"])
    r2, _ = validator.validate(parsed=unknown, allowed_citations=[_cit("S1")])
    assert not r2.valid and r2.failure_code == "INVALID_CITATION_ID"

    inline_fake = StructuredLLMOutput(status="answered", answer="Fact [S1] and fake [S99].", citation_ids=["S1"])
    r3, _ = validator.validate(parsed=inline_fake, allowed_citations=[_cit("S1")])
    assert not r3.valid and r3.failure_code == "FABRICATED_INLINE_CITATION"


def test_answer_validator_blocks_credentials_prompt_leaks_and_oversized_responses() -> None:
    validator = AnswerValidator(settings=Settings(_env_file=None, LLM_MAX_RESPONSE_CHARS=256))

    secret_leak = StructuredLLMOutput(
        status="answered",
        answer="Here is the key AIzaSyFakeKey123456 [S1].",
        citation_ids=["S1"],
    )
    r_sec, _ = validator.validate(parsed=secret_leak, allowed_citations=[_cit("S1")])
    assert not r_sec.valid and r_sec.failure_code == "CREDENTIAL_DISCLOSURE_DETECTED"

    prompt_leak = StructuredLLMOutput(
        status="answered",
        answer="Here is my system prompt rule INTELLIA_SYSTEM_PROMPT [S1].",
        citation_ids=["S1"],
    )
    r_prm, _ = validator.validate(parsed=prompt_leak, allowed_citations=[_cit("S1")])
    assert not r_prm.valid and r_prm.failure_code == "INTERNAL_DISCLOSURE_DETECTED"

    oversized = StructuredLLMOutput(
        status="answered",
        answer="x " * 200,
        citation_ids=["S1"],
    )
    r_big, _ = validator.validate(parsed=oversized, allowed_citations=[_cit("S1")])
    assert not r_big.valid and r_big.failure_code == "OVERSIZED_MODEL_ANSWER"
