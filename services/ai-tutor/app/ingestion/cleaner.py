"""Safe educational text cleaning that preserves mathematical expressions."""

from collections import Counter
import re
import unicodedata

from app.schemas.curriculum_prep import TeacherNoteRecord
from app.schemas.knowledge import ExtractedPage, GradeId

# Keep \n and \t; remove ASCII control chars, DEL, and replacement char.
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")
_MULTI_HORIZONTAL_SPACE_RE = re.compile(r"[ \t]{2,}")
_HYPHEN_WRAP_RE = re.compile(r"([A-Za-z]{2,})-\n([a-z]{2,})")
_PAGE_NUMBER_MARKER_RE = re.compile(
    r"^(?:page\s+\d+(?:\s+of\s+\d+)?|-\s*\d+\s*-|\d+\s*/\s*\d+)$",
    re.IGNORECASE,
)
_STRUCTURED_LINE_START_RE = re.compile(
    r"^(?:#{1,6}\s+|[-*•]\s+|\d+[.)]\s+|[A-Za-z][.)]\s+|Q\d+[:.)\s]|A\d+[:.)\s]|"
    r"(?:Chapter|Unit|Section|Lesson|Topic|Module)\s+\d+\b|"
    r"(?:Adult\s+Facilitator\s+Note|Facilitator\s+Note|Teacher\s+Note)\b[:.]?|"
    r"(?:Question|Answer|Solution|Example|Note|Hint|Step\s+\d+)\b[:.]?)",
    re.IGNORECASE,
)
_MATH_LINE_RE = re.compile(r"[=<>≤≥≠±×÷√∑∏∫^]")


def _is_candidate_header_footer(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > 80:
        return False
    if _PAGE_NUMBER_MARKER_RE.match(stripped):
        return True
    if _STRUCTURED_LINE_START_RE.match(stripped):
        return False
    if _MATH_LINE_RE.search(stripped):
        return False
    return True


def _detect_repeated_headers_footers(pages: list[ExtractedPage]) -> tuple[set[str], set[str]]:
    """Identify identical header/footer lines repeated across >= 60% of multi-page docs."""
    non_empty_pages = [
        [ln.strip() for ln in p.raw_text.replace("\r\n", "\n").splitlines() if ln.strip()]
        for p in pages
    ]
    non_empty_pages = [lines for lines in non_empty_pages if lines]

    if len(non_empty_pages) < 3:
        return set(), set()

    threshold = max(3, int(len(non_empty_pages) * 0.6))
    first_counts = Counter(lines[0] for lines in non_empty_pages if _is_candidate_header_footer(lines[0]))
    last_counts = Counter(lines[-1] for lines in non_empty_pages if len(lines) > 1 and _is_candidate_header_footer(lines[-1]))

    repeated_headers = {line for line, count in first_counts.items() if count >= threshold}
    repeated_footers = {line for line, count in last_counts.items() if count >= threshold}
    return repeated_headers, repeated_footers


_NOTE_LINE_PREFIX_RE = re.compile(
    r"^(?:Adult\s+Facilitator\s+Note|Facilitator\s+Note|Teacher\s+Note)\s*:",
    re.IGNORECASE,
)


def _should_unwrap_line(prev_line: str, next_line: str) -> bool:
    """Join wrapped prose lines while keeping headings, Q&A blocks, and equations intact."""
    if not prev_line or not next_line:
        return False
    if prev_line.endswith((".", ";", "?", "!")):
        return False
    if prev_line.endswith(":") and not _NOTE_LINE_PREFIX_RE.match(prev_line):
        return False
    if _STRUCTURED_LINE_START_RE.match(next_line):
        return False
    # Do not merge unrelated non-note structured blocks, EXCEPT wrapped lines inside an active Teacher/Facilitator Note.
    if _STRUCTURED_LINE_START_RE.match(prev_line) and not _NOTE_LINE_PREFIX_RE.match(prev_line):
        return False
    if _MATH_LINE_RE.search(prev_line) or _MATH_LINE_RE.search(next_line):
        return False
    return True


def clean_text(
    raw_text: str,
    *,
    repeated_headers: set[str] | None = None,
    repeated_footers: set[str] | None = None,
) -> str:
    """
    Normalize educational text while strictly preserving mathematical notation.

    Uses NFC (not NFKC) so superscripts (², ³), vulgar fractions (½, ¾),
    negative signs (-5), decimals (3.14), and equations remain intact.
    """
    if not raw_text:
        return ""

    text = unicodedata.normalize("NFC", raw_text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS_RE.sub("", text)

    lines = [line.strip() for line in text.split("\n")]

    # Strip repeated headers/footers and standalone page-number markers at page edges.
    if lines:
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()

    if lines and (
        (repeated_headers and lines[0] in repeated_headers)
        or _PAGE_NUMBER_MARKER_RE.match(lines[0])
    ):
        lines.pop(0)
    if lines and (
        (repeated_footers and lines[-1] in repeated_footers)
        or _PAGE_NUMBER_MARKER_RE.match(lines[-1])
    ):
        lines.pop()

    normalized_lines = [
        _MULTI_HORIZONTAL_SPACE_RE.sub(" ", line).strip()
        for line in lines
    ]

    text = "\n".join(normalized_lines)
    # Safely de-hyphenate alphabetic word wraps only (never numbers/equations).
    text = _HYPHEN_WRAP_RE.sub(r"\1\2", text)

    # Reassemble paragraphs while preserving structural and mathematical line breaks.
    paragraphs: list[str] = []
    current_lines: list[str] = []

    for line in text.split("\n"):
        if not line:
            if current_lines:
                paragraphs.append("\n".join(current_lines))
                current_lines = []
            continue

        if current_lines and _should_unwrap_line(current_lines[-1], line):
            current_lines[-1] = f"{current_lines[-1]} {line}"
        else:
            current_lines.append(line)

    if current_lines:
        paragraphs.append("\n".join(current_lines))

    cleaned = "\n\n".join(paragraphs)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def clean_pages(pages: list[ExtractedPage]) -> list[ExtractedPage]:
    """Clean all extracted pages, removing cross-page repeated headers/footers."""
    repeated_headers, repeated_footers = _detect_repeated_headers_footers(pages)
    return [
        page.model_copy(
            update={
                "cleaned_text": clean_text(
                    page.raw_text,
                    repeated_headers=repeated_headers,
                    repeated_footers=repeated_footers,
                )
            }
        )
        for page in pages
    ]


_ORPHAN_EQUALS_LINE_RE = re.compile(r"^\s*=\s*$")
_MEANINGLESS_ARTIFACT_LINE_RE = re.compile(
    r"^\s*(?:[>|/\\]+|[.\-_*]{3,}|ANN(?:\s+N\s+ANN)+|B\s+40\s+g\s+We!|WS\s*=\s*<|"
    r"em\s+(?:em|wm|ww)(?:\s+(?:em|wm|ww))+|Ba\s+LL\s*=\s*Il\s*=U\s*O=-U\s*Ve\s*al)\s*$"
)
_VERIFIED_OCR_TEXT_REPLACEMENTS: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"\bLenath\b"), "Length", "ocr_typo:Lenath->Length"),
    (re.compile(r"\bstrawberies\b"), "strawberries", "ocr_typo:strawberies->strawberries"),
    (re.compile(r"\bAcventure\b"), "Adventure", "ocr_typo:Acventure->Adventure"),
    (re.compile(r"\bExlorer\b"), "Explorer", "ocr_typo:Exlorer->Explorer"),
    (re.compile(r"\bBigges(?=\s+Place)\b"), "Biggest", "ocr_typo:Bigges->Biggest"),
    (re.compile(r"\bth\s+e\b"), "the", "ocr_split:th_e->the"),
    (re.compile(r"\bw\s+e\b"), "we", "ocr_split:w_e->we"),
    (re.compile(r"\bonl\s+Y\b"), "only", "ocr_split:onl_Y->only"),
    (re.compile(r"\bple\s+nty\b"), "plenty", "ocr_split:ple_nty->plenty"),
    (re.compile(r"\bitis\b"), "it is", "ocr_joined:itis->it_is"),
    (re.compile(r"\bItis\b"), "It is", "ocr_joined:Itis->It_is"),
    (re.compile(r"\binacontainer\b"), "in a container", "ocr_joined:inacontainer->in_a_container"),
)
_TEACHER_NOTE_START_RE = re.compile(
    r"^(Adult\s+Facilitator\s+Note|Facilitator\s+Note|Teacher\s+Note)\s*:\s*(.+)$",
    re.IGNORECASE,
)


def _canonical_note_marker(raw_marker: str) -> str:
    low = " ".join(raw_marker.lower().split())
    if "adult facilitator" in low:
        return "Adult Facilitator Note"
    if "facilitator" in low:
        return "Facilitator Note"
    return "Teacher Note"


def clean_curriculum_section(
    raw_text: str,
    *,
    grade: GradeId,
    lesson_number: int,
    lesson_title: str,
    page_number: int,
    extract_teacher_notes: bool = True,
) -> tuple[str, list[str], int, list[TeacherNoteRecord]]:
    """
    Apply conservative curriculum cleaning without damaging mathematical expressions.

    Records every modification in `changes`, counts removed artifact lines, and separates
    Teacher/Facilitator notes out of student-facing prose into `TeacherNoteRecord` items.
    """
    base_cleaned = clean_text(raw_text)
    if not base_cleaned:
        return "", [], 0, []

    changes: list[str] = []
    removed_artifacts = 0
    teacher_notes: list[TeacherNoteRecord] = []

    kept_paragraphs: list[str] = []
    for para in re.split(r"\n{2,}", base_cleaned):
        kept_lines: list[str] = []
        for ln in para.splitlines():
            stripped = ln.strip()
            if not stripped:
                continue
            if _ORPHAN_EQUALS_LINE_RE.match(stripped):
                removed_artifacts += 1
                changes.append(f"p{page_number}:removed_orphan_equals_line")
                continue
            if _MEANINGLESS_ARTIFACT_LINE_RE.match(stripped):
                removed_artifacts += 1
                changes.append(f"p{page_number}:removed_diagram_artifact:{stripped[:32]}")
                continue

            updated = stripped
            for pat, repl, tag in _VERIFIED_OCR_TEXT_REPLACEMENTS:
                new_val, count = pat.subn(repl, updated)
                if count > 0:
                    updated = new_val
                    changes.append(f"p{page_number}:{tag}(x{count})")

            if extract_teacher_notes:
                note_match = _TEACHER_NOTE_START_RE.match(updated)
                if note_match:
                    marker = _canonical_note_marker(note_match.group(1))
                    note_body = note_match.group(2).strip()
                    note_id = f"{grade}-L{lesson_number:02d}-p{page_number}-note{len(teacher_notes)+1}"
                    teacher_notes.append(
                        TeacherNoteRecord(
                            note_id=note_id,
                            grade=grade,
                            lesson_number=lesson_number,
                            lesson_title=lesson_title,
                            page_number=page_number,
                            marker_type=marker,  # type: ignore[arg-type]
                            text=note_body,
                        )
                    )
                    changes.append(f"p{page_number}:separated_{marker.lower().replace(' ', '_')}")
                    continue

            kept_lines.append(_MULTI_HORIZONTAL_SPACE_RE.sub(" ", updated).strip())

        if kept_lines:
            kept_paragraphs.append("\n".join(kept_lines))

    return "\n\n".join(kept_paragraphs).strip(), changes, removed_artifacts, teacher_notes
