"""Minimal adapter and deterministic safety filter for ingesting Phase 7.5.1 prepared curriculum chunks."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from pydantic import ValidationError

from app.config import Settings
from app.ingestion.validator import DocumentValidationError, validate_metadata
from app.schemas.curriculum_prep import (
    PreparedCurriculumDocument,
    PreparedIngestionFilterSummary,
    UnresolvedIssueRecord,
)
from app.schemas.knowledge import DatasetTier, DocumentMetadataInput, KnowledgeChunk

_TEACHER_NOTE_MARKER_RE = re.compile(
    r"(?:Adult\s+Facilitator\s+Note|Facilitator\s+Note|Teacher\s+Note)\s*:",
    re.IGNORECASE,
)
_CORRUPT_FRAGMENT_RE = re.compile(
    r"(?:^\s*=|=\s*[>+×÷*/]|[+\-×÷*/]{2}|\+\s*\d+\s*\+\s*\d+\s*=|\bsia\b|\bfe\b|\(Yj)",
    re.IGNORECASE,
)
_CLEAN_OPEN_EXERCISE_RE = re.compile(
    r"(?:^|\s|\?)\$?\d+(?:\.\d+)?¢?\s*[+\-×÷*/]\s*\$?\d+(?:\.\d+)?¢?\s*=\s*\??$"
)
_CLEAN_FILL_BLANK_RE = re.compile(
    r"(?:^|\s)\$?\d+(?:\.\d+)?\s*[+\-×÷*/]\s*=\s*\$?\d+(?:\.\d+)?(?:\s|$)"
)


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _parse_page_bounds(chunk: KnowledgeChunk) -> tuple[int, int]:
    if chunk.page_range:
        parts = chunk.page_range.split("-", 1)
        try:
            start = int(parts[0])
            end = int(parts[1]) if len(parts) > 1 else start
            return start, end
        except ValueError:
            pass
    return chunk.page_number, chunk.page_number


def _contains_issue_text(chunk_text: str, original_text: str) -> bool:
    """Match unresolved issue text against a chunk conservatively across whitespace/line breaks."""
    norm_orig = _norm_ws(original_text)
    if not norm_orig:
        return False
    norm_chunk = _norm_ws(chunk_text)
    if norm_orig in norm_chunk:
        return True

    compact_orig = re.sub(r"\s+", "", original_text)
    if len(compact_orig) < 3:
        return False
    compact_chunk = re.sub(r"\s+", "", chunk_text)
    if compact_orig[0] in ("-", "+"):
        # Avoid matching e.g. '-8=4' inside a complete expression like '12-8=4'.
        pattern = r"(?<!\d)" + re.escape(compact_orig)
        return re.search(pattern, compact_chunk) is not None
    return compact_orig in compact_chunk


def is_legitimate_student_exercise(issue: UnresolvedIssueRecord) -> bool:
    """Return True only when an unresolved missing-operand item is a clean student exercise prompt."""
    if issue.quarantined:
        return False
    if not issue.issue_type.startswith("math_missing_operand:"):
        return False

    text = _norm_ws(issue.original_text)
    if not text or text.count("=") != 1:
        return False
    if _CORRUPT_FRAGMENT_RE.search(text):
        return False

    return bool(
        _CLEAN_OPEN_EXERCISE_RE.search(text) or _CLEAN_FILL_BLANK_RE.search(text)
    )


def _issue_matches_chunk(issue: UnresolvedIssueRecord, chunk: KnowledgeChunk) -> bool:
    if chunk.lesson_number is not None and chunk.lesson_number != issue.lesson_number:
        return False
    p_start, p_end = _parse_page_bounds(chunk)
    if not (p_start <= issue.page_number <= p_end):
        return False
    return _contains_issue_text(chunk.text, issue.original_text)


@dataclass(frozen=True)
class PreparedIngestionBundle:
    """Validated prepared curriculum payload ready for standard duplicate check, embedding, and indexing."""

    metadata: DocumentMetadataInput
    chunks: list[KnowledgeChunk]
    total_pages: int
    pages_with_text: int
    source_filename: str
    file_hash: str
    source_path_label: str
    processing_configuration: dict[str, Any]
    filter_summary: PreparedIngestionFilterSummary
    warnings: list[str]


def load_prepared_curriculum_document(
    source: PreparedCurriculumDocument | Path | str | dict[str, Any],
) -> tuple[PreparedCurriculumDocument, str]:
    """Load and validate a Phase 7.5.1 `PreparedCurriculumDocument` from disk, dict, or model."""
    if isinstance(source, PreparedCurriculumDocument):
        return source, source.source_filename

    if isinstance(source, (Path, str)):
        path = Path(source)
        if not path.is_file():
            raise DocumentValidationError(
                code="PREPARED_FILE_NOT_FOUND",
                message=f"Prepared curriculum file was not found: {path.name}",
            )
        try:
            raw_data = json.loads(path.read_text(encoding="utf-8"))
            parsed = PreparedCurriculumDocument.model_validate(raw_data)
        except (json.JSONDecodeError, ValidationError) as exc:
            raise DocumentValidationError(
                code="INVALID_PREPARED_DOCUMENT",
                message=f"Prepared curriculum JSON failed validation ({path.name}): {exc}",
            ) from exc
        return parsed, str(path)

    if isinstance(source, dict):
        try:
            parsed = PreparedCurriculumDocument.model_validate(source)
        except ValidationError as exc:
            raise DocumentValidationError(
                code="INVALID_PREPARED_DOCUMENT",
                message=f"Prepared curriculum payload failed validation: {exc}",
            ) from exc
        return parsed, parsed.source_filename

    raise DocumentValidationError(
        code="INVALID_PREPARED_DOCUMENT",
        message="Unsupported prepared curriculum input type.",
    )


def adapt_prepared_curriculum_for_ingestion(
    source: PreparedCurriculumDocument | Path | str | dict[str, Any],
    *,
    settings: Settings,
    dataset_tier: DatasetTier | None = None,
) -> PreparedIngestionBundle:
    """
    Adapt a prepared curriculum document into student-eligible chunks for `KnowledgeIngestionService`.

    - Excludes non-student / teacher-note chunks (`content_audience != 'student'` or note markers).
    - Excludes quarantined and unresolved corrupted/invalid math chunks.
    - Preserves clean student exercises (e.g., `10 + = 14`, `56 - 4 =`, `$100 - $29 =`).
    - Propagates `dataset_tier` (`development`, `test`, or `production`) onto metadata & chunks.
    """
    prepared, source_label = load_prepared_curriculum_document(source)
    effective_tier: DatasetTier = dataset_tier or prepared.dataset_tier

    first_chapter = prepared.chunks[0].chapter if prepared.chunks else "Curriculum Overview"
    metadata = validate_metadata(
        DocumentMetadataInput(
            document_id=prepared.document_id,
            document_title=prepared.document_title,
            grade=prepared.grade,
            subject=prepared.subject,
            chapter=first_chapter,
            lesson="Prepared Curriculum Lessons",
            topic=prepared.document_title,
            dataset_tier=effective_tier,
        )
    )

    quarantined_issues = [u for u in prepared.unresolved_issues if u.quarantined]
    corrupted_math_issues: list[UnresolvedIssueRecord] = []
    exercise_issues: list[UnresolvedIssueRecord] = []
    for issue in prepared.unresolved_issues:
        if issue.quarantined:
            continue
        if is_legitimate_student_exercise(issue):
            exercise_issues.append(issue)
        else:
            corrupted_math_issues.append(issue)

    eligible_chunks: list[KnowledgeChunk] = []
    excluded_teacher = 0
    excluded_quarantined = 0
    excluded_corrupted = 0
    preserved_exercises = 0
    excluded_details: list[dict[str, object]] = []

    for chunk in prepared.chunks:
        reason: str | None = None
        if chunk.content_audience != "student" or _TEACHER_NOTE_MARKER_RE.search(chunk.text):
            reason = "teacher_note_content"
            excluded_teacher += 1
        elif any(_issue_matches_chunk(issue, chunk) for issue in quarantined_issues):
            reason = "quarantined_content"
            excluded_quarantined += 1
        else:
            matched_corrupted = [
                issue for issue in corrupted_math_issues if _issue_matches_chunk(issue, chunk)
            ]
            if matched_corrupted:
                reason = "unresolved_corrupted_math"
                excluded_corrupted += 1

        if reason is not None:
            excluded_details.append(
                {
                    "chunk_index": chunk.chunk_index,
                    "chunk_id": chunk.chunk_id,
                    "lesson_number": chunk.lesson_number,
                    "page_number": chunk.page_number,
                    "reason": reason,
                }
            )
            continue

        if any(_issue_matches_chunk(issue, chunk) for issue in exercise_issues):
            preserved_exercises += 1

        eligible_chunks.append(
            chunk.model_copy(
                update={
                    "dataset_tier": effective_tier,
                    "content_audience": "student",
                }
            )
        )

    if not eligible_chunks:
        raise DocumentValidationError(
            code="EMPTY_DOCUMENT",
            message="Prepared curriculum produced zero eligible student chunks after safety filtering.",
        )

    chunks_digest = hashlib.sha256(
        json.dumps(
            [(c.chunk_id, c.content_hash) for c in eligible_chunks],
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()

    processing_configuration: dict[str, Any] = {
        "chunk_size": settings.CHUNK_SIZE,
        "chunk_overlap": settings.CHUNK_OVERLAP,
        "model_max_sequence_length": settings.MODEL_MAX_SEQUENCE_LENGTH,
        "tokenizer_model": settings.TOKENIZER_MODEL,
        "tokenizer_revision": settings.TOKENIZER_REVISION,
        "ingestion_source": "prepared_curriculum",
        "preparation_version": prepared.preparation_version,
        "prepared_chunks_digest": chunks_digest,
    }

    filter_summary = PreparedIngestionFilterSummary(
        document_id=prepared.document_id,
        grade=prepared.grade,
        dataset_tier=effective_tier,
        total_prepared_chunks=len(prepared.chunks),
        eligible_chunks=len(eligible_chunks),
        excluded_teacher_note_chunks=excluded_teacher,
        excluded_quarantined_chunks=excluded_quarantined,
        excluded_corrupted_math_chunks=excluded_corrupted,
        preserved_exercise_chunks=preserved_exercises,
        separated_teacher_notes_count=prepared.teacher_notes_count,
        excluded_chunk_details=excluded_details,
    )

    covered_pages = {c.page_number for c in eligible_chunks}
    return PreparedIngestionBundle(
        metadata=metadata,
        chunks=eligible_chunks,
        total_pages=prepared.total_pages,
        pages_with_text=max(1, len(covered_pages)),
        source_filename=prepared.source_filename,
        file_hash=prepared.source_file_hash,
        source_path_label=source_label,
        processing_configuration=processing_configuration,
        filter_summary=filter_summary,
        warnings=list(prepared.warnings),
    )
