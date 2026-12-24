"""Source citation builder strictly bound to accepted context chunks."""

from app.schemas.retrieval import (
    ContextBuildResult,
    RetrievedChunkRecord,
    SourceCitation,
)


def build_citations(accepted_chunks: list[RetrievedChunkRecord]) -> list[SourceCitation]:
    """Construct verified citations directly from stored metadata of included context chunks."""
    citations: list[SourceCitation] = []
    for chunk in accepted_chunks:
        citations.append(
            SourceCitation(
                citation_id=chunk.citation_id,
                document_id=chunk.document_id,
                document_title=chunk.document_title,
                document_version=chunk.document_version,
                grade=chunk.grade,
                subject=chunk.subject,
                chapter=chunk.chapter,
                lesson=chunk.lesson,
                topic=chunk.topic,
                page_number=chunk.page_number,
                page_range=chunk.page_range,
                lesson_number=chunk.lesson_number,
                chunk_id=chunk.chunk_id,
                similarity_score=chunk.similarity_score,
            )
        )
    return citations


def verify_citations_match_context(
    context_result: ContextBuildResult,
    citations: list[SourceCitation],
) -> None:
    """Assert 1-to-1 correspondence between included context chunks and structured citations."""
    expected_pairs = [
        (chunk.citation_id, chunk.chunk_id, chunk.document_id, chunk.document_version)
        for chunk in context_result.accepted_chunks
    ]
    actual_pairs = [
        (cit.citation_id, cit.chunk_id, cit.document_id, cit.document_version)
        for cit in citations
    ]
    if expected_pairs != actual_pairs:
        raise ValueError("Citations do not match the chunks included in the constructed context.")
