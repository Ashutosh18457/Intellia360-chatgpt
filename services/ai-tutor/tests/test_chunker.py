"""Tests for tokenizer-aware chunking with the all-MiniLM-L6-v2 tokenizer."""

from app.ingestion.chunker import TokenizerChunker
from app.schemas.knowledge import DocumentMetadataInput, ExtractedPage


def _meta(grade: str = "grade4", doc_id: str = "doc-chunk-test") -> DocumentMetadataInput:
    return DocumentMetadataInput(
        document_id=doc_id,
        document_title="Chunking Test Lesson",
        grade=grade,
        subject="math",
        chapter="Chapter 1",
        lesson="Lesson 1",
        topic="Decimals and Fractions",
    )


def _long_math_text(paragraphs: int = 10) -> str:
    blocks = []
    for i in range(1, paragraphs + 1):
        blocks.append(
            f"Paragraph {i}: When adding decimal numbers such as {i}.25 and {i}.75, "
            f"align the decimal points carefully before adding tenths and hundredths. "
            f"For example, {i}.25 + 0.75 = {i + 1}.00 and (-{i}.5) + 2.5 = {2 - i}.5. "
            f"Remember that 1/2 = 0.5 and 3/4 = 0.75 for every grade-level practice problem."
        )
    return "\n\n".join(blocks)


def test_chunks_respect_target_and_model_max_sequence_length() -> None:
    chunker = TokenizerChunker(
        target_chunk_size=200,
        chunk_overlap=40,
        max_sequence_length=256,
    )
    pages = [
        ExtractedPage(
            page_number=1,
            source_label="page 1",
            cleaned_text=_long_math_text(12),
            raw_text="",
        ),
        ExtractedPage(
            page_number=2,
            source_label="page 2",
            cleaned_text="Page two short equation: 3/4 + 1/4 = 1.0.",
            raw_text="",
        ),
    ]

    chunks = chunker.chunk_pages(pages, metadata=_meta("grade4"))

    assert len(chunks) >= 3
    for chunk in chunks:
        # Must match real unpadded tokenizer length including [CLS] and [SEP].
        assert chunk.token_count == chunker.count_tokens(chunk.text)
        assert 1 <= chunk.token_count <= 200
        assert chunk.token_count <= 256
        assert chunk.grade == "grade4"
        assert chunk.document_id == "doc-chunk-test"

    # Page boundaries are strictly preserved.
    assert chunks[-1].page_number == 2
    assert all(c.page_number == 1 for c in chunks[:-1])


def test_chunk_overlap_carries_trailing_context_between_adjacent_chunks() -> None:
    chunker = TokenizerChunker(
        target_chunk_size=80,
        chunk_overlap=25,
        max_sequence_length=256,
    )
    text = " ".join(f"word{i}" for i in range(1, 140))
    pages = [
        ExtractedPage(page_number=1, source_label="page 1", raw_text=text, cleaned_text=text),
    ]

    chunks = chunker.chunk_pages(pages, metadata=_meta())
    assert len(chunks) >= 2

    first_words = set(chunks[0].text.split())
    second_words = set(chunks[1].text.split())
    shared = first_words & second_words
    assert len(shared) >= 5


def test_deterministic_chunk_ids_and_content_hashes() -> None:
    chunker = TokenizerChunker(target_chunk_size=200, chunk_overlap=40, max_sequence_length=256)
    pages = [
        ExtractedPage(
            page_number=1,
            source_label="page 1",
            raw_text="",
            cleaned_text=_long_math_text(6),
        )
    ]

    first_run = chunker.chunk_pages(pages, metadata=_meta(grade="grade5", doc_id="doc-repeat"))
    second_run = chunker.chunk_pages(pages, metadata=_meta(grade="grade5", doc_id="doc-repeat"))
    other_grade = chunker.chunk_pages(pages, metadata=_meta(grade="grade6", doc_id="doc-repeat"))

    assert [c.chunk_id for c in first_run] == [c.chunk_id for c in second_run]
    assert [c.content_hash for c in first_run] == [c.content_hash for c in second_run]
    # Same text under a different grade produces distinct grade-scoped chunk IDs.
    assert [c.chunk_id for c in first_run] != [c.chunk_id for c in other_grade]
    assert [c.content_hash for c in first_run] == [c.content_hash for c in other_grade]
