"""End-to-end Phase 2 document-processing pipeline (independent of Qdrant and Groq)."""

from pathlib import Path
import time
from typing import Any

from tokenizers import Tokenizer

from app.config import Settings, get_settings
from app.ingestion.chunker import TokenizerChunker
from app.ingestion.cleaner import clean_pages
from app.ingestion.extractor import extract_document
from app.ingestion.validator import DocumentValidationError, validate_metadata
from app.schemas.knowledge import (
    DocumentMetadataInput,
    DocumentProcessingResult,
    ProcessingSummary,
)


def process_document(
    file_path: Path | str,
    metadata: DocumentMetadataInput | dict[str, Any],
    *,
    settings: Settings | None = None,
    tokenizer: Tokenizer | None = None,
) -> DocumentProcessingResult:
    """
    Execute the complete Phase 2 document-processing pipeline:
    file validation -> metadata validation -> extraction -> cleaning ->
    tokenizer-aware chunking -> metadata & hash assignment -> summary.
    """
    started = time.perf_counter()
    active_settings = settings or get_settings()
    path = Path(file_path)

    validated_metadata = validate_metadata(metadata)
    extracted = extract_document(
        path,
        validated_metadata,
        max_size_bytes=active_settings.MAX_DOCUMENT_SIZE_BYTES,
    )

    cleaned_pages = clean_pages(extracted.pages)
    extracted_char_count = sum(len(page.cleaned_text) for page in cleaned_pages)
    if extracted_char_count == 0:
        raise DocumentValidationError(
            code="EMPTY_DOCUMENT",
            message="No meaningful educational text remained after cleaning.",
        )

    chunker = TokenizerChunker(
        tokenizer=tokenizer,
        model_id=active_settings.TOKENIZER_MODEL,
        model_revision=active_settings.TOKENIZER_REVISION,
        target_chunk_size=active_settings.CHUNK_SIZE,
        chunk_overlap=active_settings.CHUNK_OVERLAP,
        max_sequence_length=active_settings.MODEL_MAX_SEQUENCE_LENGTH,
    )
    chunks = chunker.chunk_pages(cleaned_pages, metadata=validated_metadata)
    if not chunks:
        raise DocumentValidationError(
            code="EMPTY_DOCUMENT",
            message="Document produced zero valid knowledge chunks.",
        )

    token_counts = [chunk.token_count for chunk in chunks]
    duration_ms = round((time.perf_counter() - started) * 1000, 2)

    summary = ProcessingSummary(
        document_id=validated_metadata.document_id,
        document_title=validated_metadata.document_title,
        grade=validated_metadata.grade,
        subject=validated_metadata.subject,
        total_pages=extracted.total_pages,
        pages_containing_text=sum(1 for p in cleaned_pages if p.cleaned_text.strip()),
        extracted_character_count=extracted_char_count,
        total_chunks=len(chunks),
        min_chunk_token_count=min(token_counts),
        max_chunk_token_count=max(token_counts),
        average_chunk_token_count=round(sum(token_counts) / len(token_counts), 2),
        processing_duration_ms=duration_ms,
        warnings=extracted.warnings,
        errors=[],
    )

    return DocumentProcessingResult(
        success=True,
        metadata=validated_metadata,
        summary=summary,
        chunks=chunks,
    )


def process_document_safe(
    file_path: Path | str,
    metadata: DocumentMetadataInput | dict[str, Any],
    *,
    settings: Settings | None = None,
    tokenizer: Tokenizer | None = None,
) -> tuple[DocumentProcessingResult | None, DocumentValidationError | None]:
    """Run process_document and return structured validation errors without raising."""
    try:
        return (
            process_document(
                file_path,
                metadata,
                settings=settings,
                tokenizer=tokenizer,
            ),
            None,
        )
    except DocumentValidationError as exc:
        return None, exc
