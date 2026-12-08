"""Pydantic schemas for Phase 7.5.1 curriculum preparation, cleaning, math validation, and review manifests."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.knowledge import DatasetTier, GradeId, KnowledgeChunk

MathValidationStatus = Literal[
    "valid",
    "invalid",
    "unsupported",
    "ambiguous",
    "missing_operand",
]

MathIssueCategory = Literal[
    "arithmetic_equality",
    "comparison_expression",
    "missing_operand",
    "suspicious_operator",
    "malformed_equation",
    "corrupted_multiplication_table",
    "scrambled_vertical_arithmetic",
    "incomplete_measurement",
    "algebraic_or_unit",
]

CorrectionReviewStatus = Literal["approved", "pending_review", "rejected", "quarantined"]
CorrectionConfidence = Literal["high", "medium", "low"]


class HeadingDetectionConfig(BaseModel):
    """Configurable heading detection rules for lesson-aware PDF parsing."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    mode: Literal["font", "regex"] = "font"
    heading_font_size: float = Field(default=14.0, gt=0.0, le=72.0)
    font_size_tolerance: float = Field(default=0.6, ge=0.0, le=6.0)
    title_font_size: float = Field(default=18.0, gt=0.0, le=72.0)
    required_font_substring: str | None = "Bold"
    heading_regex: str | None = None
    expected_headings: list[str] | None = None
    fail_on_missing_headings: bool = True


class TeacherNoteRecord(BaseModel):
    """Teacher or facilitator pedagogical note classified separately from student-facing chunks."""

    note_id: str
    grade: GradeId
    lesson_number: int = Field(..., ge=1)
    lesson_title: str
    page_number: int = Field(..., ge=1)
    marker_type: Literal["Teacher Note", "Facilitator Note", "Adult Facilitator Note"]
    text: str = Field(..., min_length=1)
    handling: Literal["separated_teacher_note"] = "separated_teacher_note"


class MathValidationItem(BaseModel):
    """Single mathematical expression evaluated deterministically during curriculum validation."""

    item_id: str
    grade: GradeId
    lesson_number: int = Field(..., ge=1)
    lesson_title: str
    page_number: int = Field(..., ge=1)
    expression: str
    status: MathValidationStatus
    category: MathIssueCategory
    surrounding_context: str = ""
    details: str = ""


class MathValidationSummary(BaseModel):
    """Aggregate mathematical validation counts for one prepared document."""

    total_checked: int = Field(default=0, ge=0)
    valid_count: int = Field(default=0, ge=0)
    invalid_count: int = Field(default=0, ge=0)
    unsupported_count: int = Field(default=0, ge=0)
    ambiguous_count: int = Field(default=0, ge=0)
    missing_operand_count: int = Field(default=0, ge=0)


class CorrectionProposal(BaseModel):
    """Explicit reviewed correction entry never applied unless approved and certain."""

    model_config = ConfigDict(extra="forbid")

    correction_id: str
    source_filename: str
    grade: GradeId
    lesson: str
    lesson_number: int | None = Field(default=None, ge=1)
    page_number: int = Field(..., ge=1)
    original_text: str = Field(..., min_length=1)
    proposed_text: str = Field(..., min_length=1)
    reason: str = Field(..., min_length=1)
    surrounding_context: str = Field(..., min_length=1)
    review_status: CorrectionReviewStatus = "pending_review"
    confidence: CorrectionConfidence = "low"
    uncertain: bool = True
    quarantine_if_unapplied: bool = False


class UnresolvedIssueRecord(BaseModel):
    """Unresolved OCR, mathematical, or ambiguous fragment flagged or quarantined for review."""

    issue_id: str
    source_filename: str
    grade: GradeId
    lesson_number: int = Field(..., ge=1)
    lesson_title: str
    page_number: int = Field(..., ge=1)
    issue_type: str
    original_text: str
    reason: str
    surrounding_context: str
    quarantined: bool = True


class LessonPageSpan(BaseModel):
    """Original PDF page text slice belonging to a single lesson section."""

    page_number: int = Field(..., ge=1)
    text: str


class ExtractedLessonSection(BaseModel):
    """Lesson-aware PDF extraction unit spanning one or more PDF pages in original reading order."""

    lesson_number: int = Field(..., ge=1)
    lesson_title: str
    topic: str
    start_page: int = Field(..., ge=1)
    end_page: int = Field(..., ge=1)
    page_range: str
    page_spans: list[LessonPageSpan] = Field(default_factory=list)
    raw_text: str


class PreparedLessonSection(BaseModel):
    """Cleaned, validated, and chunk-counted curriculum lesson ready for derivative persistence."""

    lesson_number: int = Field(..., ge=1)
    lesson_title: str
    topic: str
    start_page: int = Field(..., ge=1)
    end_page: int = Field(..., ge=1)
    page_range: str
    raw_char_count: int = Field(..., ge=0)
    cleaned_char_count: int = Field(..., ge=0)
    cleaned_text: str
    page_spans: list[LessonPageSpan] = Field(default_factory=list)
    teacher_notes: list[TeacherNoteRecord] = Field(default_factory=list)
    cleaning_changes: list[str] = Field(default_factory=list)
    applied_correction_ids: list[str] = Field(default_factory=list)
    unresolved_issue_ids: list[str] = Field(default_factory=list)
    quarantined_fragments: list[str] = Field(default_factory=list)
    chunk_count: int = Field(default=0, ge=0)
    status: Literal["ready", "partial_quarantine", "quarantined"] = "ready"


class PreparedCurriculumDocument(BaseModel):
    """Complete deterministic local preparation derivative (zero API calls, zero vector writes)."""

    preparation_version: str = "1.0-phase751"
    document_id: str
    document_title: str
    document_version: int = Field(default=1, ge=1)
    grade: GradeId
    subject: str
    dataset_tier: DatasetTier = "production"
    source_filename: str
    source_file_hash: str
    total_pages: int = Field(..., ge=1)
    detected_lessons: int = Field(..., ge=0)
    expected_lessons: int | None = Field(default=None, ge=1)
    original_char_count: int = Field(..., ge=0)
    cleaned_char_count: int = Field(..., ge=0)
    removed_artifacts_count: int = Field(default=0, ge=0)
    cleaning_changes: list[str] = Field(default_factory=list)
    teacher_notes_count: int = Field(default=0, ge=0)
    teacher_notes: list[TeacherNoteRecord] = Field(default_factory=list)
    math_validation: MathValidationSummary = Field(default_factory=MathValidationSummary)
    math_items: list[MathValidationItem] = Field(default_factory=list)
    applied_corrections: list[CorrectionProposal] = Field(default_factory=list)
    pending_or_rejected_corrections: list[CorrectionProposal] = Field(default_factory=list)
    unresolved_issues: list[UnresolvedIssueRecord] = Field(default_factory=list)
    quarantined_count: int = Field(default=0, ge=0)
    lessons: list[PreparedLessonSection] = Field(default_factory=list)
    chunks: list[KnowledgeChunk] = Field(default_factory=list)
    total_chunks: int = Field(default=0, ge=0)
    min_chunk_tokens: int = Field(default=0, ge=0)
    max_chunk_tokens: int = Field(default=0, ge=0)
    avg_chunk_tokens: float = Field(default=0.0, ge=0.0)
    cross_lesson_chunks: int = Field(default=0, ge=0)
    lessons_covered: int = Field(default=0, ge=0)
    warnings: list[str] = Field(default_factory=list)


class PreparedIngestionFilterSummary(BaseModel):
    """Counts and audit details from filtering prepared curriculum chunks for student retrieval."""

    document_id: str
    grade: GradeId
    dataset_tier: DatasetTier
    total_prepared_chunks: int = Field(default=0, ge=0)
    eligible_chunks: int = Field(default=0, ge=0)
    excluded_teacher_note_chunks: int = Field(default=0, ge=0)
    excluded_quarantined_chunks: int = Field(default=0, ge=0)
    excluded_corrupted_math_chunks: int = Field(default=0, ge=0)
    preserved_exercise_chunks: int = Field(default=0, ge=0)
    separated_teacher_notes_count: int = Field(default=0, ge=0)
    excluded_chunk_details: list[dict[str, object]] = Field(default_factory=list)
