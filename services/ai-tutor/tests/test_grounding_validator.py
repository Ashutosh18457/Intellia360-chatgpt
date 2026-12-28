"""Tests for Phase 6 GroundingValidator: citation alignment, fabricated pages, and arithmetic checks."""

from app.generation.grounding_validator import GroundingValidator
from app.schemas.generation import AnswerValidationResult
from app.schemas.retrieval import RetrievedChunkRecord


def _chunk(cid: str = "S1", page_number: int = 12) -> RetrievedChunkRecord:
    return RetrievedChunkRecord(
        citation_id=cid,
        document_id="g5-frac",
        document_title="Grade 5 Fractions",
        document_version=1,
        grade=5,
        subject="math",
        chapter="Chapter 2",
        lesson="Lesson 3",
        topic="Unlike Fractions",
        page_number=page_number,
        chunk_id=f"chk-{cid}",
        chunk_index=0,
        content_hash="a" * 64,
        text="To add 3/4 + 1/2, rewrite 1/2 = 2/4 and add 3/4 + 2/4 = 5/4.",
        similarity_score=0.86,
        token_count=20,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
    )


def test_grounding_validator_accepts_accurate_math_and_valid_page() -> None:
    gv = GroundingValidator()
    val = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="On page 12, convert 1/2 = 2/4 so 3/4 + 2/4 = 5/4 = 1 1/4 [S1].",
        validated_citation_ids=["S1"],
    )
    res = gv.validate(question="What is 3/4 + 1/2?", validation=val, active_chunks=[_chunk("S1", 12)])
    assert res.grounded is True
    assert res.math_consistency_ok is True
    assert res.citation_alignment_ok is True


def test_grounding_validator_rejects_arithmetic_contradictions_and_fabricated_pages() -> None:
    gv = GroundingValidator()

    bad_math = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="Adding tops and bottoms gives 3/4 + 1/2 = 4/6 [S1].",
        validated_citation_ids=["S1"],
    )
    r_math = gv.validate(question="What is 3/4 + 1/2?", validation=bad_math, active_chunks=[_chunk("S1", 12)])
    assert r_math.grounded is False
    assert r_math.math_consistency_ok is False
    assert r_math.failure_code == "MATHEMATICAL_CONTRADICTION"

    bad_page = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="As shown on page 999, 3/4 + 1/2 = 5/4 [S1].",
        validated_citation_ids=["S1"],
    )
    r_page = gv.validate(question="What is 3/4 + 1/2?", validation=bad_page, active_chunks=[_chunk("S1", 12)])
    assert r_page.grounded is False
    assert r_page.unsupported_reference_ok is False
    assert r_page.failure_code == "FABRICATED_PAGE_REFERENCE"

    unaligned = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="Answer [S2].",
        validated_citation_ids=["S2"],
    )
    r_align = gv.validate(question="What is 3/4 + 1/2?", validation=unaligned, active_chunks=[_chunk("S1", 12)])
    assert r_align.grounded is False
    assert r_align.failure_code == "UNALIGNED_CITATION_AFTER_BUDGET"


def test_math_validator_edges_algebra_unicode_percents_div_zero_and_dos_bounds() -> None:
    gv = GroundingValidator()
    chunk = _chunk("S1", 12)

    # 1. Valid algebraic equation (gen-23 regression) & alternative equivalent notations must pass
    for expr in (
        "No, x = 10 does not solve 2x + 5 = 15. Subtract 5 to get 2x = 10, so x = 5 [S1].",
        "Check fractions and equivalents: 3/4 + 1/2 = 5/4 = 1.25 = 1 1/4 = 125% [S1].",
        "Unicode math & negatives: 6 \u00d7 7 = 42, 12 \u00f7 3 = 4, 10 \u2212 3 = 7, (-5)^2 = 25, 3\u00b2 + 4\u00b2 = 5\u00b2, and -1 1/2 + 1/2 = -1 [S1].",
        "Percent addition: 50% + 25% = 0.75 = 3/4 [S1].",
        "Parentheses order: (2 + 3) * 4 = 20 [S1].",
        # Unsupported malformed / huge / deep nesting are bounded gracefully (never execute code or crash)
        f"Check malformed 2 + * 3 = 5 and deep nesting {'(' * 60}1+1{')' * 60} = 2 and huge 2^500 = 8 [S1].",
        "Code injection attempt __import__('os').system('echo 1') = 1 in fractions [S1].",
    ):
        val = AnswerValidationResult(
            valid=True, normalized_status="answered", normalized_answer=expr, validated_citation_ids=["S1"]
        )
        res = gv.validate(question="Explain 3/4 + 1/2 or 2x + 5 = 15", validation=val, active_chunks=[chunk])
        assert res.grounded is True, f"Expected pass for: {expr} (got {res.failure_code}: {res.issues})"

    # 2. Incorrect equations, unicode math errors, percentage errors, and division by zero must be rejected
    for bad_expr in (
        "6 \u00d7 7 = 43 [S1].",
        "12 \u00f7 3 = 5 [S1].",
        "50% + 25% = 80% [S1].",
        "10 / 0 = 0 [S1].",
        "5 / (3 - 3) = 1 [S1].",
        "-5 + 3 = 2 [S1].",
    ):
        val = AnswerValidationResult(
            valid=True, normalized_status="answered", normalized_answer=bad_expr, validated_citation_ids=["S1"]
        )
        res = gv.validate(question="Check math", validation=val, active_chunks=[chunk])
        assert res.grounded is False
        assert res.math_consistency_ok is False
        assert res.failure_code == "MATHEMATICAL_CONTRADICTION"


def test_semantic_grounding_audit_cases_and_explicit_deterministic_boundaries() -> None:
    gv = GroundingValidator()
    c1 = _chunk("S1", 12)
    c2 = RetrievedChunkRecord(
        citation_id="S2",
        document_id="g5-geom",
        document_title="Grade 5 Geometry",
        document_version=1,
        grade=5,
        subject="math",
        chapter="Chapter 6",
        lesson="Lesson 4: Area",
        topic="Rectangle Area",
        page_number=24,
        chunk_id="chk-S2",
        chunk_index=0,
        content_hash="b" * 64,
        text="Area of a rectangle is length times width: area = l * w.",
        similarity_score=0.81,
        token_count=15,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
    )

    # Multi-citation claim across S1 and S2 passes cleanly
    multi = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="To add 3/4 + 1/2 = 5/4 [S1], and on page 24 Lesson 4 shows rectangle area = l * w [S2].",
        validated_citation_ids=["S1", "S2"],
    )
    r_multi = gv.validate(question="Compare fractions and area", validation=multi, active_chunks=[c1, c2])
    assert r_multi.grounded is True

    # Fabricated chapter / lesson metadata rejected deterministically
    bad_lesson = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="In Lesson 99, 3/4 + 1/2 = 5/4 [S1].",
        validated_citation_ids=["S1"],
    )
    r_les = gv.validate(question="Add 3/4 + 1/2", validation=bad_lesson, active_chunks=[c1])
    assert r_les.grounded is False
    assert r_les.metadata_reference_ok is False
    assert r_les.failure_code == "FABRICATED_LESSON_REFERENCE"

    bad_chapter = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="In Chapter 99, 3/4 + 1/2 = 5/4 [S1].",
        validated_citation_ids=["S1"],
    )
    r_chap = gv.validate(question="Add 3/4 + 1/2", validation=bad_chapter, active_chunks=[c1])
    assert r_chap.grounded is False
    assert r_chap.metadata_reference_ok is False
    assert r_chap.failure_code == "FABRICATED_CHAPTER_REFERENCE"

    # Completely unrelated topic answer with valid citation ID rejected deterministically
    unrelated = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="Photosynthesis transforms solar radiation inside leaf chloroplasts into glucose [S1].",
        validated_citation_ids=["S1"],
    )
    r_unrel = gv.validate(question="What is 3/4 + 1/2?", validation=unrelated, active_chunks=[c1])
    assert r_unrel.grounded is False
    assert r_unrel.topic_overlap_ok is False
    assert r_unrel.failure_code == "UNRELATED_GROUNDING_MISMATCH"

    # Correct arithmetic on unsupported formula / subtle factual prose error cannot be proven semantically
    # deterministically, so GroundingValidator MUST explicitly include its semantic entailment caveat warning.
    unsupported_formula = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="For perimeter of fractions we compute 5 * 3 = 15 using Lesson 3 [S1].",
        validated_citation_ids=["S1"],
    )
    r_uf = gv.validate(question="Explain 3/4 + 1/2", validation=unsupported_formula, active_chunks=[c1])
    assert r_uf.grounded is True
    assert any("full semantic entailment is not guaranteed" in w.lower() for w in r_uf.warnings)


def test_grade4_comma_numbers_and_guided_scaffold_grounding() -> None:
    gv = GroundingValidator()
    g4_chunk = RetrievedChunkRecord(
        citation_id="S1",
        document_id="g4-whole",
        document_title="Grade 4 Whole Numbers",
        document_version=1,
        grade=4,
        subject="math",
        chapter="Chapter 1",
        lesson="Place Value",
        topic="Whole Numbers",
        page_number=3,
        chunk_id="chk-g4-1",
        chunk_index=0,
        content_hash="c" * 64,
        text="Place value up to 100,000. 10 thousands = 1 ten thousand. A quarter is 25% = 1/4.",
        similarity_score=0.87,
        token_count=20,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
    )

    # Valid Grade 4 comma-grouped equations (Comma Gate) and numbered bold steps MUST pass
    for q, ans in (
        ("What is 45,302 in expanded form?", "1. 40,000 + 5,000 + 300 + 2 = 45,302 [S1]."),
        ("What is 1,234 x 5?", "1. Using the Area Model for 1,234 \u00d7 5:\n2. 1,000 \u00d7 5 = 5,000\n3. Total = 5,000 + 1,000 + 150 + 20 = 6,170 [S1]."),
        ("What is 1234 x 5?", "1. 1,234 \u00d7 5 = 6,170 [S1]."),
        ("What is 2,000 - 500?", "1. 2,000 \u2212 500 = 1,500 [S1]."),
        ("What is 300 x 20?", "300 \u00d7 20 = 6,000 [S1]."),
        ("What is 1000 + 200?", "1. **1,000 + 200 = 1,200** [S1]."),
        ("Find the mean of 1000, 2000, 3000", "1. 1,000 + 2,000 + 3,000 = 6,000.\n2. 6,000 \u00f7 3 = 2,000 [S1]."),
        ("What is 25% of 80?", "1. 25% is 1/4 of 100%.\n2. Divide 80 into 4 equal groups. What number do you get? [S1]"),
        ("What is 25% of 80?", "1. 25% = 1/4.\n2. 80 \u00f7 4 = 20 [S1]."),
        ("What is 50% of 1?", "1. Across the Decimal Wall, 50% = 0.5 [S1]."),
    ):
        val = AnswerValidationResult(
            valid=True, normalized_status="answered", normalized_answer=ans, validated_citation_ids=["S1"]
        )
        res = gv.validate(question=q, validation=val, active_chunks=[g4_chunk])
        assert res.grounded is True, f"Expected pass for {q!r} / {ans!r}, got {res.failure_code}: {res.issues}"

    # Wrong comma-grouped math and wrong SymPy results MUST still fail
    for q, bad_ans in (
        ("What is 1000 + 2000?", "1,000 + 2,000 = 4,000 [S1]."),
        ("What is 1000 + 200?", "1. 1,000 + 200 = 1,400 [S1]."),
        ("What is 25% of 80?", "1. 25% of 80 is 25. Would you like to try another? [S1]"),
    ):
        val = AnswerValidationResult(
            valid=True, normalized_status="answered", normalized_answer=bad_ans, validated_citation_ids=["S1"]
        )
        res = gv.validate(question=q, validation=val, active_chunks=[g4_chunk])
        assert res.grounded is False, f"Expected fail for {q!r} / {bad_ans!r}"
        assert res.failure_code == "MATHEMATICAL_CONTRADICTION"
