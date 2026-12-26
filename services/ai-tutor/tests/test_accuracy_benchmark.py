"""Accuracy benchmark covering Grade 3 and Grade 5 retrieval reranking, SymPy math verification, and hallucination prevention."""

from app.generation.grounding_validator import GroundingValidator
from app.generation.prompt_builder import PromptBuilder
from app.math.sympy_verifier import verify_question_with_sympy
from app.rag.relevance_filter import RelevanceFilter
from app.schemas.generation import AnswerValidationResult, GenerationRequest
from app.schemas.retrieval import ConversationHistoryTurn, RetrievalResponse, RetrievedChunkRecord
from app.schemas.vectors import VectorRecordMetadata, VectorSearchHit


def _make_hit(
    *,
    chunk_id: str,
    score: float,
    chapter: str,
    topic: str,
    text: str,
    grade: str = "grade5",
) -> VectorSearchHit:
    return VectorSearchHit(
        point_id=chunk_id,
        score=score,
        metadata=VectorRecordMetadata(
            document_id=f"{grade}-doc",
            document_title=f"{grade.title()} Mathematics",
            grade=grade,  # type: ignore[arg-type]
            subject="math",
            chapter=chapter,
            lesson=topic,
            topic=topic,
            page_number=1,
            chunk_id=chunk_id,
            chunk_index=0,
            content_hash=(chunk_id.encode("utf-8").hex() * 16)[:64],
            token_count=30,
            text=text,
            embedding_provider="gemini",
            embedding_model="gemini-embedding-001",
            embedding_dimension=768,
            indexed_at="2026-01-01T00:00:00+00:00",
            document_version=1,
            is_active=True,
        ),
    )


def _make_chunk(citation_id: str, topic: str, text: str, grade: int = 5) -> RetrievedChunkRecord:
    return RetrievedChunkRecord(
        citation_id=citation_id,
        document_id=f"grade{grade}-doc",
        document_title=f"Grade {grade} Mathematics",
        grade=grade,
        subject="math",
        chapter=topic,
        lesson=topic,
        topic=topic,
        page_number=1,
        chunk_id=f"c-{citation_id}",
        chunk_index=0,
        content_hash=f"h-{citation_id}",
        token_count=25,
        text=text,
        similarity_score=0.85,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        document_version=1,
    )


def test_hybrid_reranking_prioritizes_exact_topic_and_keywords_over_generic_hit():
    """Before: pure vector score picked generic hit (0.82). After: hybrid reranking picks exact topic hit (0.80)."""
    rf = RelevanceFilter()
    generic_hit = _make_hit(
        chunk_id="generic",
        score=0.82,
        chapter="Whole Numbers",
        topic="Rounding numbers",
        text="Rounding numbers makes estimation easier in everyday life.",
    )
    exact_hit = _make_hit(
        chunk_id="exact",
        score=0.80,
        chapter="Volume",
        topic="Volume formula",
        text="The volume of a cuboid is length multiplied by width multiplied by height: V = l * w * h.",
    )
    # Without query_text (old behavior): generic_hit ranks first
    old_order = rf.filter_and_rank([generic_hit, exact_hit], min_score=0.65, top_k=2)
    assert old_order.accepted_hits[0].metadata.chunk_id == "generic"

    # With query_text (new hybrid reranking): exact_hit ranks first
    new_order = rf.filter_and_rank(
        [generic_hit, exact_hit],
        min_score=0.65,
        top_k=2,
        query_text="What is the volume formula of a cuboid?",
    )
    assert new_order.accepted_hits[0].metadata.chunk_id == "exact"


def test_sympy_grounding_validator_catches_wrong_calculation_and_accepts_verified():
    gv = GroundingValidator()
    chunk = _make_chunk("S1", "Percentage", "Percentage means per hundred: x% of y = (x/100) * y.")

    wrong_val = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="25% of 200 is 60. [S1]",
        validated_citation_ids=["S1"],
    )
    wrong_check = gv.validate(
        question="What is 25% of 200?",
        validation=wrong_val,
        active_chunks=[chunk],
    )
    assert not wrong_check.grounded
    assert wrong_check.failure_code == "MATHEMATICAL_CONTRADICTION"

    right_val = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="25% of 200 is (25/100) × 200 = 50. [S1]",
        validated_citation_ids=["S1"],
    )
    right_check = gv.validate(
        question="What is 25% of 200?",
        validation=right_val,
        active_chunks=[chunk],
    )
    assert right_check.grounded


def test_grade3_and_grade5_benchmark_cases():
    """Representative Grade 3 & Grade 5 benchmark across factual, conceptual, multi-step, application, and follow-up."""
    builder = PromptBuilder()

    # 1. Grade 3 Direct Factual & Conceptual
    g3_chunk = _make_chunk("S1", "Place value", "In 452, 4 is in the hundreds place, 5 in tens, 2 in ones.", grade=3)
    g3_req = GenerationRequest(question="What is the place value of 4 in 452?", verified_selected_grade=3, subject="math")
    g3_ret = RetrievalResponse(
        request_id="g3-1",
        status="success",
        verified_grade=3,
        normalized_question=g3_req.question,
        similarity_threshold=0.65,
        chunks=[g3_chunk],
    )
    g3_prompt = builder.build(request=g3_req, retrieval=g3_ret, chunks=[g3_chunk], context_text="[S1] In 452, 4 is in the hundreds place.")
    assert "Grade 3 level" in g3_prompt.user_message

    # 2. Grade 5 Multi-step & Application (Simple Interest)
    si_res = verify_question_with_sympy("Find simple interest for P=1500, R=4%, T=3 years")
    assert si_res is not None and si_res.verified and si_res.exact_answer == "180"

    # 3. Grade 5 Follow-up with conversation history
    g5_chunk = _make_chunk("S1", "Equivalent fractions", "Equivalent fractions have the same value: 1/2 = 2/4.", grade=5)
    g5_req = GenerationRequest(
        question="Give me another example like that",
        verified_selected_grade=5,
        subject="math",
        conversation_history=[
            ConversationHistoryTurn(role="user", content="What is an equivalent fraction for 1/2?"),
            ConversationHistoryTurn(role="assistant", content="2/4 is an equivalent fraction for 1/2."),
        ],
    )
    g5_ret = RetrievalResponse(
        request_id="g5-1",
        status="success",
        verified_grade=5,
        normalized_question=g5_req.question,
        similarity_threshold=0.65,
        chunks=[g5_chunk],
    )
    g5_prompt = builder.build(request=g5_req, retrieval=g5_ret, chunks=[g5_chunk], context_text="[S1] 1/2 = 2/4.")
    assert "UNTRUSTED_CONVERSATION_HISTORY" in g5_prompt.user_message
    assert "Grade 5 level" in g5_prompt.user_message

    # 4. Hallucination check: fabricated page number must be blocked
    gv = GroundingValidator()
    fake_page_val = AnswerValidationResult(
        valid=True,
        normalized_status="answered",
        normalized_answer="As shown on page 99, 1/2 equals 2/4. [S1]",
        validated_citation_ids=["S1"],
    )
    fake_check = gv.validate(question="Explain 1/2 = 2/4", validation=fake_page_val, active_chunks=[g5_chunk])
    assert not fake_check.grounded
    assert fake_check.failure_code == "FABRICATED_PAGE_REFERENCE"
