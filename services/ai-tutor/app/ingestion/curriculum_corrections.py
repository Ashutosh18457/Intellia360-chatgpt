"""Reviewed curriculum correction manifest validation, safe application, and quarantine handling."""

import json
from pathlib import Path

from app.schemas.curriculum_prep import (
    CorrectionProposal,
    HeadingDetectionConfig,
    UnresolvedIssueRecord,
)
from app.schemas.knowledge import GradeId

_MANIFESTS_DIR = Path(__file__).resolve().parents[2] / "knowledge_base" / "manifests"


def load_reviewed_curriculum_manifest(grade: GradeId) -> tuple[dict, HeadingDetectionConfig, list[CorrectionProposal]]:
    """Load canonical reviewed manifest and correction proposals for a supported grade."""
    manifest_name = {
        "grade1": "grade1_math_plain_manifest.json",
        "grade2": "grade2_math_plain_manifest.json",
    }.get(grade)
    if not manifest_name:
        raise ValueError(f"No reviewed curriculum preparation manifest configured for {grade}.")

    path = _MANIFESTS_DIR / manifest_name
    payload = json.loads(path.read_text(encoding="utf-8"))
    heading_cfg = HeadingDetectionConfig.model_validate(payload["heading_config"])
    proposals = [CorrectionProposal.model_validate(item) for item in payload.get("corrections", [])]
    return payload, heading_cfg, proposals


def can_apply_correction(proposal: CorrectionProposal) -> bool:
    """Strictly allow application ONLY when explicitly approved and free of uncertainty."""
    return proposal.review_status == "approved" and not proposal.uncertain


def apply_reviewed_corrections_to_span(
    *,
    text: str,
    source_filename: str,
    grade: GradeId,
    lesson_number: int,
    lesson_title: str,
    page_number: int,
    proposals: list[CorrectionProposal],
) -> tuple[str, list[CorrectionProposal], list[CorrectionProposal], list[UnresolvedIssueRecord], list[str]]:
    """
    Apply ONLY explicitly approved, high-certainty corrections verified against lesson/page/context.

    Unapproved or uncertain entries are NEVER silently applied; if marked `quarantine_if_unapplied`
    and matched on the page, the corrupted fragment/line is quarantined cleanly and logged in
    `unresolved_issues`.
    """
    updated = text
    applied: list[CorrectionProposal] = []
    skipped_unapproved: list[CorrectionProposal] = []
    unresolved: list[UnresolvedIssueRecord] = []
    quarantined_fragments: list[str] = []

    matching = [
        p
        for p in proposals
        if p.source_filename == source_filename
        and p.grade == grade
        and p.page_number == page_number
        and (p.lesson_number is None or p.lesson_number == lesson_number)
        and p.lesson.lower() == lesson_title.lower()
    ]

    for prop in matching:
        if prop.original_text not in updated:
            continue

        if not can_apply_correction(prop):
            skipped_unapproved.append(prop)
            if prop.quarantine_if_unapplied:
                # Quarantine offending line or exact corrupted fragment cleanly without guessing repair
                new_lines: list[str] = []
                for ln in updated.splitlines():
                    if prop.original_text in ln:
                        cleaned_ln = ln.replace(prop.original_text, "").strip()
                        quarantined_fragments.append(ln.strip())
                        if cleaned_ln and len(cleaned_ln) >= 12 and not cleaned_ln.endswith("="):
                            new_lines.append(cleaned_ln)
                    else:
                        new_lines.append(ln)
                updated = "\n".join(new_lines).strip()
            unresolved.append(
                UnresolvedIssueRecord(
                    issue_id=prop.correction_id,
                    source_filename=source_filename,
                    grade=grade,
                    lesson_number=lesson_number,
                    lesson_title=lesson_title,
                    page_number=page_number,
                    issue_type=f"unapplied_correction:{prop.review_status}",
                    original_text=prop.original_text,
                    reason=prop.reason,
                    surrounding_context=prop.surrounding_context,
                    quarantined=prop.quarantine_if_unapplied,
                )
            )
            continue

        # Context verification check before applying approved repair
        context_probe = prop.surrounding_context[:24].strip()
        if context_probe and context_probe not in updated and prop.original_text not in updated:
            skipped_unapproved.append(prop)
            continue

        updated = updated.replace(prop.original_text, prop.proposed_text, 1)
        applied.append(prop)

    return updated, applied, skipped_unapproved, unresolved, quarantined_fragments
