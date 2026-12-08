"""Phase 7.5.1 curriculum preparation orchestrator (100% local, zero APIs, zero vector writes)."""

import hashlib
import json
from pathlib import Path
import uuid

from tokenizers import Tokenizer

from app.config import Settings, get_settings
from app.ingestion.chunker import TokenizerChunker
from app.ingestion.cleaner import clean_curriculum_section
from app.ingestion.curriculum_corrections import (
    apply_reviewed_corrections_to_span,
    load_reviewed_curriculum_manifest,
)
from app.ingestion.extractor import extract_document_lesson_aware
from app.ingestion.ingestion_service import compute_file_sha256
from app.ingestion.math_validator import summarize_math_items, validate_mathematical_content
from app.schemas.curriculum_prep import (
    CorrectionProposal,
    HeadingDetectionConfig,
    LessonPageSpan,
    MathValidationItem,
    PreparedCurriculumDocument,
    PreparedLessonSection,
    TeacherNoteRecord,
    UnresolvedIssueRecord,
)
from app.schemas.knowledge import (
    DatasetTier,
    DocumentMetadataInput,
    GradeId,
    KnowledgeChunk,
)

_SERVICE_ROOT = Path(__file__).resolve().parents[2]
_AUTO_QUARANTINE_CATEGORIES = frozenset(
    {
        "scrambled_vertical_arithmetic",
        "corrupted_multiplication_table",
        "incomplete_measurement",
        "suspicious_operator",
    }
)


def default_prepared_dir() -> Path:
    return (_SERVICE_ROOT / "data" / "prepared_curriculum").resolve()


def _resolve_chunk_pages(
    chunk_text: str,
    full_lesson_text: str,
    span_ranges: list[tuple[int, int, int]],
    min_pos: int,
) -> tuple[int, str, int]:
    """Map a chunk back to original PDF page number and page range monotonically."""
    if not span_ranges:
        return 1, "1", 0

    lines = [ln.strip() for ln in chunk_text.splitlines() if ln.strip()]
    tail_probe = lines[-1][:64] if lines else chunk_text[-64:]
    head_probe = lines[1][:64] if len(lines) > 1 else (lines[0][:64] if lines else chunk_text[:64])

    start_idx = full_lesson_text.find(head_probe, max(0, min_pos - 120))
    if start_idx == -1:
        start_idx = min_pos
    end_idx = full_lesson_text.find(tail_probe, start_idx)
    if end_idx == -1:
        end_idx = min(len(full_lesson_text), start_idx + len(chunk_text))
    else:
        end_idx = end_idx + len(tail_probe)

    covered_pages = [
        pno
        for pno, s_off, e_off in span_ranges
        if not (end_idx <= s_off or start_idx >= e_off)
    ]
    if not covered_pages:
        covered_pages = [span_ranges[0][0]]

    first_p = min(covered_pages)
    last_p = max(covered_pages)
    p_range = str(first_p) if first_p == last_p else f"{first_p}-{last_p}"
    next_cursor = max(min_pos, start_idx)
    return first_p, p_range, next_cursor


class CurriculumPreparer:
    """
    Prepare reviewed, lesson-isolated curriculum derivatives from plain PDFs.

    Never invokes Gemini/Groq APIs, never generates embeddings, and never touches Qdrant
    or the production SQLite registry.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        tokenizer: Tokenizer | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._tokenizer = tokenizer

    def prepare(
        self,
        *,
        file_path: Path | str,
        grade: GradeId,
        subject: str = "math",
        document_id: str | None = None,
        document_title: str | None = None,
        chapter: str = "Curriculum Overview",
        heading_config: HeadingDetectionConfig | None = None,
        corrections: list[CorrectionProposal] | None = None,
        expected_lessons: int | None = None,
        dataset_tier: DatasetTier | None = None,
    ) -> PreparedCurriculumDocument:
        path = Path(file_path).resolve()
        source_filename = path.name
        source_hash = compute_file_sha256(path)

        # Load defaults from reviewed manifest when preparing Grade 1 / Grade 2 plain PDFs unless overridden
        manifest_payload: dict | None = None
        if heading_config is None or corrections is None:
            try:
                manifest_payload, m_heading_cfg, m_corrections = load_reviewed_curriculum_manifest(grade)
            except ValueError:
                manifest_payload, m_heading_cfg, m_corrections = None, None, []
        else:
            m_heading_cfg, m_corrections = None, []

        active_heading_cfg = heading_config or m_heading_cfg or HeadingDetectionConfig(enabled=True)
        active_corrections = corrections if corrections is not None else m_corrections
        resolved_doc_id = document_id or (
            str(manifest_payload["document_id"]) if manifest_payload else f"{grade}-{subject}-plain"
        )
        resolved_title = document_title or (
            str(manifest_payload["document_title"])
            if manifest_payload
            else f"Grade {grade.removeprefix('grade')} {subject.title()} Curriculum"
        )
        resolved_expected = expected_lessons or (
            len(active_heading_cfg.expected_headings)
            if active_heading_cfg.expected_headings is not None
            else None
        )
        resolved_dataset_tier: DatasetTier = dataset_tier or (
            manifest_payload.get("dataset_tier", "production")
            if manifest_payload
            else "production"
        )

        doc_meta = DocumentMetadataInput(
            document_id=resolved_doc_id,
            document_title=resolved_title,
            grade=grade,
            subject=subject,
            chapter=chapter,
            lesson="Curriculum Lessons",
            topic=resolved_title,
            dataset_tier=resolved_dataset_tier,
        )

        extracted_doc, raw_sections = extract_document_lesson_aware(
            path,
            doc_meta,
            max_size_bytes=self.settings.MAX_DOCUMENT_SIZE_BYTES,
            heading_config=active_heading_cfg,
        )

        chunker = TokenizerChunker(
            tokenizer=self._tokenizer,
            model_id=self.settings.TOKENIZER_MODEL,
            model_revision=self.settings.TOKENIZER_REVISION,
            target_chunk_size=self.settings.CHUNK_SIZE,
            chunk_overlap=self.settings.CHUNK_OVERLAP,
            max_sequence_length=self.settings.MODEL_MAX_SEQUENCE_LENGTH,
        )

        prepared_lessons: list[PreparedLessonSection] = []
        all_teacher_notes: list[TeacherNoteRecord] = []
        all_cleaning_changes: list[str] = []
        all_math_items: list[MathValidationItem] = []
        all_applied_corrs: list[CorrectionProposal] = []
        all_pending_corrs: list[CorrectionProposal] = []
        all_unresolved: list[UnresolvedIssueRecord] = []
        all_chunks: list[KnowledgeChunk] = []

        orig_char_total = 0
        clean_char_total = 0
        removed_artifacts_total = 0
        quarantined_total = 0
        chunk_index = 0
        warnings = list(extracted_doc.warnings)

        for sec in raw_sections:
            sec_teacher_notes: list[TeacherNoteRecord] = []
            sec_cleaning_changes: list[str] = []
            sec_applied_ids: list[str] = []
            sec_unresolved_ids: list[str] = []
            sec_quarantined: list[str] = []
            processed_spans: list[LessonPageSpan] = []

            for sp in sec.page_spans:
                orig_char_total += len(sp.text)
                cleaned_txt, c_changes, removed_cnt, span_notes = clean_curriculum_section(
                    sp.text,
                    grade=grade,
                    lesson_number=sec.lesson_number,
                    lesson_title=sec.lesson_title,
                    page_number=sp.page_number,
                    extract_teacher_notes=True,
                )
                removed_artifacts_total += removed_cnt
                sec_cleaning_changes.extend(c_changes)
                all_cleaning_changes.extend(c_changes)
                sec_teacher_notes.extend(span_notes)
                all_teacher_notes.extend(span_notes)

                (
                    repaired_txt,
                    span_applied,
                    span_skipped,
                    span_unresolved,
                    span_quarantined,
                ) = apply_reviewed_corrections_to_span(
                    text=cleaned_txt,
                    source_filename=source_filename,
                    grade=grade,
                    lesson_number=sec.lesson_number,
                    lesson_title=sec.lesson_title,
                    page_number=sp.page_number,
                    proposals=active_corrections,
                )
                all_applied_corrs.extend(span_applied)
                sec_applied_ids.extend(c.correction_id for c in span_applied)
                all_pending_corrs.extend(span_skipped)
                all_unresolved.extend(span_unresolved)
                sec_unresolved_ids.extend(u.issue_id for u in span_unresolved)
                sec_quarantined.extend(span_quarantined)
                quarantined_total += len(span_quarantined)

                # Local mathematical validation after approved corrections
                math_items = validate_mathematical_content(
                    text=repaired_txt,
                    grade=grade,
                    lesson_number=sec.lesson_number,
                    lesson_title=sec.lesson_title,
                    page_number=sp.page_number,
                    start_index=len(all_math_items) + 1,
                )
                all_math_items.extend(math_items)

                # Auto-quarantine remaining unreviewed corrupted lines safely without silent arithmetic guessing
                lines_to_quarantine: set[str] = set()
                for m_item in math_items:
                    if m_item.status in ("invalid", "missing_operand", "ambiguous"):
                        should_q = m_item.category in _AUTO_QUARANTINE_CATEGORIES
                        unres = UnresolvedIssueRecord(
                            issue_id=f"auto-{m_item.item_id}",
                            source_filename=source_filename,
                            grade=grade,
                            lesson_number=sec.lesson_number,
                            lesson_title=sec.lesson_title,
                            page_number=sp.page_number,
                            issue_type=f"math_{m_item.status}:{m_item.category}",
                            original_text=m_item.expression,
                            reason=m_item.details,
                            surrounding_context=m_item.surrounding_context,
                            quarantined=should_q,
                        )
                        all_unresolved.append(unres)
                        sec_unresolved_ids.append(unres.issue_id)
                        if should_q:
                            for ln in repaired_txt.splitlines():
                                if m_item.expression in ln or (
                                    m_item.surrounding_context and m_item.surrounding_context[:40] in ln
                                ):
                                    lines_to_quarantine.add(ln.strip())

                if lines_to_quarantine:
                    kept_lns: list[str] = []
                    for ln in repaired_txt.splitlines():
                        st = ln.strip()
                        if st in lines_to_quarantine:
                            sec_quarantined.append(st)
                            quarantined_total += 1
                        else:
                            kept_lns.append(ln)
                    repaired_txt = "\n".join(kept_lns).strip()

                if repaired_txt:
                    clean_char_total += len(repaired_txt)
                    processed_spans.append(LessonPageSpan(page_number=sp.page_number, text=repaired_txt))

            # Build single-lesson text with character ranges for exact page provenance & ZERO cross-lesson chunking
            lesson_parts: list[str] = []
            span_ranges: list[tuple[int, int, int]] = []
            offset = 0
            for idx_sp, sp in enumerate(processed_spans):
                if idx_sp > 0:
                    lesson_parts.append("\n\n")
                    offset += 2
                s_off = offset
                lesson_parts.append(sp.text)
                offset += len(sp.text)
                span_ranges.append((sp.page_number, s_off, offset))

            lesson_full_text = "".join(lesson_parts).strip()
            sec_chunk_texts = chunker._chunk_single_page(lesson_full_text) if lesson_full_text else []

            search_cursor = 0
            for c_text in sec_chunk_texts:
                p_num, p_range, search_cursor = _resolve_chunk_pages(
                    c_text, lesson_full_text, span_ranges, search_cursor
                )
                tok_count = chunker.count_tokens(c_text)
                c_hash = hashlib.sha256(c_text.encode("utf-8")).hexdigest()
                seed = f"{grade}:{resolved_doc_id}:L{sec.lesson_number}:{p_num}:{chunk_index}:{c_hash}"
                chunk_id = str(uuid.uuid5(uuid.NAMESPACE_URL, seed))
                all_chunks.append(
                    KnowledgeChunk(
                        document_id=resolved_doc_id,
                        document_title=resolved_title,
                        grade=grade,
                        subject=subject,
                        chapter=chapter,
                        lesson=sec.lesson_title,
                        topic=sec.topic,
                        page_number=p_num,
                        chunk_id=chunk_id,
                        chunk_index=chunk_index,
                        content_hash=c_hash,
                        token_count=tok_count,
                        text=c_text,
                        lesson_number=sec.lesson_number,
                        page_range=p_range,
                        source_filename=source_filename,
                        source_file_hash=source_hash,
                        content_audience="student",
                        dataset_tier=resolved_dataset_tier,
                    )
                )
                chunk_index += 1

            sec_status = "ready"
            if not sec_chunk_texts:
                sec_status = "quarantined"
            elif sec_quarantined:
                sec_status = "partial_quarantine"

            prepared_lessons.append(
                PreparedLessonSection(
                    lesson_number=sec.lesson_number,
                    lesson_title=sec.lesson_title,
                    topic=sec.topic,
                    start_page=sec.start_page,
                    end_page=sec.end_page,
                    page_range=sec.page_range,
                    raw_char_count=len(sec.raw_text),
                    cleaned_char_count=len(lesson_full_text),
                    cleaned_text=lesson_full_text,
                    page_spans=processed_spans,
                    teacher_notes=sec_teacher_notes,
                    cleaning_changes=sec_cleaning_changes,
                    applied_correction_ids=sec_applied_ids,
                    unresolved_issue_ids=sec_unresolved_ids,
                    quarantined_fragments=sec_quarantined,
                    chunk_count=len(sec_chunk_texts),
                    status=sec_status,
                )
            )

        # Verify zero cross-lesson chunks: each chunk's lesson matches its single assigned lesson_number
        cross_lesson_count = 0
        all_titles = {sec.lesson_title for sec in prepared_lessons if len(sec.lesson_title) >= 8}
        for ch in all_chunks:
            other_titles = [t for t in all_titles if t != ch.lesson and f"\n{t}\n" in f"\n{ch.text}\n"]
            if other_titles:
                cross_lesson_count += 1

        token_counts = [c.token_count for c in all_chunks]
        math_summary = summarize_math_items(all_math_items)

        return PreparedCurriculumDocument(
            document_id=resolved_doc_id,
            document_title=resolved_title,
            grade=grade,
            subject=subject,
            dataset_tier=resolved_dataset_tier,
            source_filename=source_filename,
            source_file_hash=source_hash,
            total_pages=extracted_doc.total_pages,
            detected_lessons=len(prepared_lessons),
            expected_lessons=resolved_expected,
            original_char_count=orig_char_total,
            cleaned_char_count=clean_char_total,
            removed_artifacts_count=removed_artifacts_total,
            cleaning_changes=all_cleaning_changes,
            teacher_notes_count=len(all_teacher_notes),
            teacher_notes=all_teacher_notes,
            math_validation=math_summary,
            math_items=all_math_items,
            applied_corrections=all_applied_corrs,
            pending_or_rejected_corrections=all_pending_corrs,
            unresolved_issues=all_unresolved,
            quarantined_count=quarantined_total,
            lessons=prepared_lessons,
            chunks=all_chunks,
            total_chunks=len(all_chunks),
            min_chunk_tokens=min(token_counts) if token_counts else 0,
            max_chunk_tokens=max(token_counts) if token_counts else 0,
            avg_chunk_tokens=round(sum(token_counts) / len(token_counts), 2) if token_counts else 0.0,
            cross_lesson_chunks=cross_lesson_count,
            lessons_covered=sum(1 for l in prepared_lessons if l.chunk_count > 0),
            warnings=warnings,
        )

    @staticmethod
    def write_local_artifacts(
        prepared: PreparedCurriculumDocument,
        *,
        output_dir: Path | None = None,
    ) -> dict[str, str]:
        """
        Write deterministic local prepared curriculum artifacts inside gitignored data/prepared_curriculum/.

        Never writes to Qdrant or the production document registry.
        """
        target_dir = (output_dir or default_prepared_dir()).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        stem = prepared.document_id.replace("-", "_")

        prep_path = target_dir / f"{stem}_prepared.json"
        chunks_path = target_dir / f"{stem}_chunks.jsonl"
        notes_path = target_dir / f"{stem}_teacher_notes.jsonl"
        corr_path = target_dir / f"{stem}_corrections_review.json"

        prep_path.write_text(
            json.dumps(prepared.model_dump(mode="json"), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        chunks_path.write_text(
            "\n".join(json.dumps(c.model_dump(mode="json"), ensure_ascii=False) for c in prepared.chunks) + "\n",
            encoding="utf-8",
        )
        notes_path.write_text(
            "\n".join(json.dumps(n.model_dump(mode="json"), ensure_ascii=False) for n in prepared.teacher_notes)
            + ("\n" if prepared.teacher_notes else ""),
            encoding="utf-8",
        )
        corr_path.write_text(
            json.dumps(
                {
                    "document_id": prepared.document_id,
                    "grade": prepared.grade,
                    "source_filename": prepared.source_filename,
                    "source_file_hash": prepared.source_file_hash,
                    "applied_corrections": [c.model_dump(mode="json") for c in prepared.applied_corrections],
                    "pending_or_rejected_corrections": [
                        c.model_dump(mode="json") for c in prepared.pending_or_rejected_corrections
                    ],
                    "unresolved_issues": [u.model_dump(mode="json") for u in prepared.unresolved_issues],
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        return {
            "prepared_json": str(prep_path),
            "chunks_jsonl": str(chunks_path),
            "teacher_notes_jsonl": str(notes_path),
            "corrections_review_json": str(corr_path),
        }
