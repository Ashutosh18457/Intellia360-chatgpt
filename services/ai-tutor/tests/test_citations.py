"""Tests for Phase 5 structured SourceCitation generation and context alignment."""

import pytest

from app.config import Settings
from app.rag.citation_builder import build_citations, verify_citations_match_context
from app.rag.context_builder import ContextBuilder
from app.schemas.vectors import VectorRecordMetadata, VectorSearchHit


def test_citations_use_exact_stored_metadata_and_match_context_one_to_one() -> None:
    builder = ContextBuilder(settings=Settings(_env_file=None, RETRIEVAL_MAX_CONTEXT_TOKENS=2000))
    hits = [
        VectorSearchHit(
            point_id="chunk-p12",
            score=0.8421,
            metadata=VectorRecordMetadata(
                document_id="g5-math-wb",
                document_title="Grade 5 Mathematics",
                grade="grade5",
                subject="math",
                chapter="Chapter 4: Fractions",
                lesson="Lesson 2: Fractions",
                topic="Equivalent Fractions",
                page_number=12,
                chunk_id="chunk-p12",
                chunk_index=3,
                content_hash="a" * 64,
                token_count=20,
                text="Multiply numerator and denominator by the same nonzero integer.",
                embedding_provider="gemini",
                embedding_model="gemini-embedding-001",
                embedding_dimension=768,
                indexed_at="2026-12-05T00:00:00+00:00",
                document_version=3,
                is_active=True,
            ),
        )
    ]

    ctx = builder.build(hits)
    citations = build_citations(ctx.accepted_chunks)
    verify_citations_match_context(ctx, citations)

    assert len(citations) == 1
    cit = citations[0]
    assert cit.citation_id == "S1"
    assert cit.document_id == "g5-math-wb"
    assert cit.document_title == "Grade 5 Mathematics"
    assert cit.document_version == 3
    assert cit.grade == 5
    assert cit.subject == "math"
    assert cit.lesson == "Lesson 2: Fractions"
    assert cit.page_number == 12
    assert cit.chunk_id == "chunk-p12"

    # Tampering citation mismatch must raise ValueError
    citations[0] = cit.model_copy(update={"chunk_id": "tampered-id"})
    with pytest.raises(ValueError):
        verify_citations_match_context(ctx, citations)
