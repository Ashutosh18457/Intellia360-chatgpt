"""Page-aware document extraction using pypdf (PDF) and UTF-8 stdlib (TXT/Markdown)."""

from io import BytesIO
from pathlib import Path
import re

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.ingestion.validator import DocumentValidationError, validate_document_file
from app.schemas.curriculum_prep import (
    ExtractedLessonSection,
    HeadingDetectionConfig,
    LessonPageSpan,
)
from app.schemas.knowledge import (
    DocumentMetadataInput,
    ExtractedDocument,
    ExtractedPage,
)

_MD_HEADING_SPLIT_RE = re.compile(r"(?m)(?=^#{1,2}\s+\S)")


def _split_text_sections(text: str, *, is_markdown: bool) -> list[tuple[int, str, str]]:
    """
    Divide TXT/Markdown into deterministic 1-based logical sections.

    - TXT files split on form-feed (\\f) boundaries when present; otherwise 1 logical document.
    - Markdown files split on level 1-2 headings (# / ##) when multiple headed sections exist,
      keeping headings inside each section; otherwise 1 logical document.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")

    if "\f" in normalized:
        raw_parts = [part for part in normalized.split("\f") if part.strip()]
        if raw_parts:
            return [
                (idx, part, f"logical section {idx}")
                for idx, part in enumerate(raw_parts, start=1)
            ]

    if is_markdown:
        parts = [part for part in _MD_HEADING_SPLIT_RE.split(normalized) if part.strip()]
        if len(parts) > 1:
            return [
                (idx, part, f"logical section {idx}")
                for idx, part in enumerate(parts, start=1)
            ]

    return [(1, normalized, "logical section 1")]


def extract_document(
    file_path: Path,
    metadata: DocumentMetadataInput,
    *,
    max_size_bytes: int,
) -> ExtractedDocument:
    """Validate and extract pages or logical sections from PDF, TXT, or Markdown."""
    doc_format, raw_bytes = validate_document_file(
        file_path,
        max_size_bytes=max_size_bytes,
    )

    warnings: list[str] = []

    if doc_format == "pdf":
        try:
            reader = PdfReader(BytesIO(raw_bytes))
        except PdfReadError as exc:
            raise DocumentValidationError(
                code="CORRUPTED_DOCUMENT",
                message=f"PDF file '{file_path.name}' is corrupted or unreadable.",
            ) from exc
        except Exception as exc:
            raise DocumentValidationError(
                code="CORRUPTED_DOCUMENT",
                message=f"Unable to parse PDF file '{file_path.name}'.",
            ) from exc

        if reader.is_encrypted:
            raise DocumentValidationError(
                code="ENCRYPTED_DOCUMENT",
                message=f"PDF file '{file_path.name}' is encrypted and cannot be extracted without decryption.",
            )

        try:
            raw_pages = list(reader.pages)
        except Exception as exc:
            raise DocumentValidationError(
                code="CORRUPTED_DOCUMENT",
                message=f"PDF page tree in '{file_path.name}' is corrupted.",
            ) from exc

        if len(raw_pages) == 0:
            raise DocumentValidationError(
                code="EMPTY_DOCUMENT",
                message=f"PDF file '{file_path.name}' contains 0 pages.",
            )

        extracted_pages: list[ExtractedPage] = []
        pages_with_text = 0

        for page_number, page in enumerate(raw_pages, start=1):
            try:
                page_text = page.extract_text() or ""
            except Exception as exc:
                raise DocumentValidationError(
                    code="CORRUPTED_DOCUMENT",
                    message=f"Failed extracting text from page {page_number} of '{file_path.name}'.",
                ) from exc

            if page_text.strip():
                pages_with_text += 1
            else:
                warnings.append(f"Page {page_number} contained no extractable text.")

            extracted_pages.append(
                ExtractedPage(
                    page_number=page_number,
                    raw_text=page_text,
                    source_label=f"page {page_number}",
                )
            )

        if pages_with_text == 0:
            raise DocumentValidationError(
                code="SCANNED_PDF_NO_TEXT",
                message=(
                    f"PDF '{file_path.name}' contains {len(raw_pages)} page(s) "
                    "but no extractable text (likely a scanned or image-only PDF)."
                ),
            )

        return ExtractedDocument(
            metadata=metadata,
            format="pdf",
            file_name=file_path.name,
            file_size_bytes=len(raw_bytes),
            total_pages=len(extracted_pages),
            pages_with_text=pages_with_text,
            pages=extracted_pages,
            warnings=warnings,
        )

    decoded_text = raw_bytes.decode("utf-8-sig", errors="strict")
    sections = _split_text_sections(decoded_text, is_markdown=(doc_format == "md"))
    extracted_pages = [
        ExtractedPage(
            page_number=sec_num,
            raw_text=sec_text,
            source_label=label,
        )
        for sec_num, sec_text, label in sections
    ]

    return ExtractedDocument(
        metadata=metadata,
        format=doc_format,
        file_name=file_path.name,
        file_size_bytes=len(raw_bytes),
        total_pages=len(extracted_pages),
        pages_with_text=len(extracted_pages),
        pages=extracted_pages,
        warnings=warnings,
    )


def _detect_page_headings(
    page: object,
    page_text: str,
    config: HeadingDetectionConfig,
) -> list[str]:
    """Identify ordered lesson headings on a single PDF page without modifying page text."""
    if config.mode == "regex":
        if not config.heading_regex:
            return []
        pattern = re.compile(config.heading_regex, re.MULTILINE)
        return [" ".join(m.group(0).split()) for m in pattern.finditer(page_text) if m.group(0).strip()]

    target = config.heading_font_size
    tol = config.font_size_tolerance
    title_min = config.title_font_size - tol
    req_font = (config.required_font_substring or "").lower()

    raw_spans: list[str] = []

    def _visitor(text: str, cm, tm, font_dict, font_size: float) -> None:
        if not text or not text.strip():
            return
        scale = abs(tm[0]) if tm and len(tm) >= 1 and tm[0] else 1.0
        eff_size = round(float(font_size) * scale, 2)
        if eff_size >= title_min:
            return
        if abs(eff_size - target) > tol:
            return
        if req_font:
            base_font = str((font_dict or {}).get("/BaseFont", "")).lower()
            if req_font not in base_font:
                return
        cleaned = " ".join(text.strip().split())
        if cleaned:
            raw_spans.append(cleaned)

    page.extract_text(visitor_text=_visitor)  # type: ignore[attr-defined]
    if not raw_spans:
        return []

    # Merge fragmented multi-span headings only when not already a complete line in page_text.
    line_set = {" ".join(ln.split()) for ln in page_text.splitlines() if ln.strip()}
    normalized_page = " ".join(page_text.split())
    merged: list[str] = []
    for span in raw_spans:
        if merged:
            candidate = f"{merged[-1]} {span}"
            if candidate in normalized_page and merged[-1] not in line_set:
                if config.expected_headings and span in config.expected_headings:
                    merged.append(span)
                elif len(candidate) <= 120 and (
                    not config.expected_headings or any(candidate in exp for exp in config.expected_headings)
                ):
                    merged[-1] = candidate
                    continue
        merged.append(span)
    return merged


def _split_page_text_at_headings(page_text: str, headings: list[str]) -> list[tuple[str | None, str]]:
    """
    Split a page's extracted text chronologically at each detected heading boundary.

    Returns a list of `(heading_or_None_for_leading_continuation, text_slice)` preserving
    exact original reading order.
    """
    if not headings:
        return [(None, page_text)]

    lines = page_text.splitlines()
    slices: list[tuple[str | None, str]] = []
    current_heading: str | None = None
    current_lines: list[str] = []
    pending = list(headings)

    for ln in lines:
        ln_norm = " ".join(ln.split())
        if pending and (ln_norm == pending[0] or ln_norm.startswith(pending[0] + " ")):
            matched = pending.pop(0)
            if current_lines or current_heading is not None:
                slices.append((current_heading, "\n".join(current_lines).strip()))
            current_heading = matched
            remainder = ln_norm[len(matched) :].strip()
            current_lines = [matched]
            if remainder:
                current_lines.append(remainder)
        else:
            current_lines.append(ln)

    if current_lines or current_heading is not None:
        slices.append((current_heading, "\n".join(current_lines).strip()))
    return slices


def extract_document_lesson_aware(
    file_path: Path,
    metadata: DocumentMetadataInput,
    *,
    max_size_bytes: int,
    heading_config: HeadingDetectionConfig,
) -> tuple[ExtractedDocument, list[ExtractedLessonSection]]:
    """
    Extract a curriculum PDF into ordered lesson sections preserving page numbers and reading order.

    Fails closed with `LESSON_BOUNDARIES_UNRELIABLE` if required headings cannot be reliably
    detected when `heading_config.fail_on_missing_headings=True`.
    """
    base_doc = extract_document(file_path, metadata, max_size_bytes=max_size_bytes)
    if base_doc.format != "pdf":
        raise DocumentValidationError(
            code="UNSUPPORTED_LESSON_AWARE_FORMAT",
            message="Lesson-aware heading extraction requires a PDF curriculum source.",
        )

    raw_bytes = file_path.read_bytes()
    reader = PdfReader(BytesIO(raw_bytes))

    sections: list[ExtractedLessonSection] = []
    active_title: str | None = None
    active_spans: list[LessonPageSpan] = []

    def _flush_active() -> None:
        nonlocal active_title, active_spans
        if active_title is None or not active_spans:
            return
        start_p = active_spans[0].page_number
        end_p = active_spans[-1].page_number
        p_range = str(start_p) if start_p == end_p else f"{start_p}-{end_p}"
        raw_joined = "\n\n".join(sp.text for sp in active_spans if sp.text.strip())
        sections.append(
            ExtractedLessonSection(
                lesson_number=len(sections) + 1,
                lesson_title=active_title,
                topic=active_title,
                start_page=start_p,
                end_page=end_p,
                page_range=p_range,
                page_spans=list(active_spans),
                raw_text=raw_joined,
            )
        )
        active_title = None
        active_spans = []

    for page_num, page in enumerate(reader.pages, start=1):
        page_text = base_doc.pages[page_num - 1].raw_text
        page_headings = _detect_page_headings(page, page_text, heading_config)
        slices = _split_page_text_at_headings(page_text, page_headings)

        for slice_heading, slice_text in slices:
            cleaned_slice = slice_text.strip()
            if not cleaned_slice:
                continue
            if slice_heading is not None:
                _flush_active()
                active_title = slice_heading
                active_spans = [LessonPageSpan(page_number=page_num, text=cleaned_slice)]
            else:
                if active_title is None:
                    # Document-level preamble before first lesson (e.g. "Grade 1 Mathematics")
                    continue
                if active_spans and active_spans[-1].page_number == page_num:
                    active_spans[-1] = LessonPageSpan(
                        page_number=page_num,
                        text=f"{active_spans[-1].text}\n{cleaned_slice}",
                    )
                else:
                    active_spans.append(LessonPageSpan(page_number=page_num, text=cleaned_slice))

    _flush_active()

    detected_titles = [sec.lesson_title for sec in sections]
    if heading_config.fail_on_missing_headings:
        if not sections:
            raise DocumentValidationError(
                code="LESSON_BOUNDARIES_UNRELIABLE",
                message=f"Could not detect any lesson headings in '{file_path.name}'.",
            )
        if heading_config.expected_headings is not None:
            expected_norm = [" ".join(h.split()) for h in heading_config.expected_headings]
            detected_norm = [" ".join(h.split()) for h in detected_titles]
            missing = [h for h in expected_norm if h not in detected_norm]
            unexpected = [h for h in detected_norm if h not in expected_norm]
            if missing or unexpected or len(detected_norm) != len(expected_norm):
                raise DocumentValidationError(
                    code="LESSON_BOUNDARIES_UNRELIABLE",
                    message=(
                        f"Detected lesson headings ({len(detected_norm)}) did not match reviewed lesson list "
                        f"({len(expected_norm)}). Missing={missing[:5]}, Unexpected={unexpected[:5]}."
                    ),
                    details=[{"missing": missing, "unexpected": unexpected}],
                )

    return base_doc, sections
