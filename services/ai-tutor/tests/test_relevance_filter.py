"""Tests for Phase 5 RelevanceFilter thresholding, deterministic ranking, and deduplication."""

from app.rag.relevance_filter import RelevanceFilter
from app.schemas.vectors import VectorRecordMetadata, VectorSearchHit


def _hit(
    chunk_id: str,
    score: float,
    text: str,
    *,
    doc_id: str = "doc-1",
    page_number: int = 1,
    chunk_index: int = 0,
    content_hash: str | None = None,
) -> VectorSearchHit:
    return VectorSearchHit(
        point_id=chunk_id,
        score=score,
        metadata=VectorRecordMetadata(
            document_id=doc_id,
            document_title="Synthetic Fractions",
            grade="grade5",
            subject="math",
            chapter="Chapter 1",
            lesson="Lesson 1",
            topic="Fractions",
            page_number=page_number,
            chunk_id=chunk_id,
            chunk_index=chunk_index,
            content_hash=(content_hash if content_hash and len(content_hash) == 64 else (f"{content_hash or chunk_id}-" + "0" * 64)[:64]),
            token_count=max(1, len(text.split())),
            text=text,
            embedding_provider="gemini",
            embedding_model="gemini-embedding-001",
            embedding_dimension=768,
            indexed_at="2026-12-05T00:00:00+00:00",
            document_version=1,
            is_active=True,
        ),
    )


def test_threshold_filtering_and_deterministic_tie_breaking() -> None:
    rf = RelevanceFilter()
    hits = [
        _hit("c-low", 0.54, "Low score content below threshold.", doc_id="doc-a", chunk_index=0),
        _hit("c-b2", 0.80, "Second doc concept on decimals.", doc_id="doc-b", chunk_index=0),
        _hit("c-a2", 0.80, "Tied score chunk two.", doc_id="doc-a", page_number=2, chunk_index=1),
        _hit("c-a1", 0.80, "Tied score chunk one.", doc_id="doc-a", page_number=1, chunk_index=0),
        _hit("c-top", 0.91, "Highest score concept on unlike fractions.", doc_id="doc-a", chunk_index=2),
    ]

    result = rf.filter_and_rank(hits, min_score=0.60, top_k=5)
    assert result.rejected_below_threshold == 1
    assert [h.metadata.chunk_id for h in result.accepted_hits] == [
        "c-top",
        "c-a1",
        "c-a2",
        "c-b2",
    ]


def test_duplicate_removal_preserves_distinct_math_equations() -> None:
    rf = RelevanceFilter()
    hits = [
        _hit("c1", 0.92, "To solve 2x + 3 = 7, subtract 3 then divide by 2.", content_hash="same-h"),
        _hit("c1-dup", 0.90, "To solve 2x + 3 = 7, subtract 3 then divide by 2.", content_hash="same-h"),
        _hit(
            "c2-diff-eq",
            0.88,
            "To solve 5x - 4 = 11, add 4 then divide by 5 to obtain x = 3.",
            chunk_index=1,
            content_hash="diff-h",
        ),
    ]
    result = rf.filter_and_rank(hits, min_score=0.60, top_k=5)
    assert result.rejected_duplicates == 1
    assert [h.metadata.chunk_id for h in result.accepted_hits] == ["c1", "c2-diff-eq"]


def test_overlap_trimming_removes_repeated_adjacent_prefix_safely() -> None:
    rf = RelevanceFilter()
    shared_tail = "find the least common denominator before adding two unlike fractions"
    hits = [
        _hit("c0", 0.91, f"Start with step one and {shared_tail}", doc_id="doc-1", page_number=1, chunk_index=0),
        _hit(
            "c1",
            0.89,
            f"{shared_tail} then keep the denominator unchanged for the sum 3/4 + 2/4 = 5/4.",
            doc_id="doc-1",
            page_number=1,
            chunk_index=1,
        ),
    ]
    result = rf.filter_and_rank(hits, min_score=0.60, top_k=5)
    assert result.overlaps_trimmed == 1
    assert result.accepted_hits[1].metadata.text.startswith("then keep the denominator")
    assert "3/4 + 2/4 = 5/4" in result.accepted_hits[1].metadata.text
