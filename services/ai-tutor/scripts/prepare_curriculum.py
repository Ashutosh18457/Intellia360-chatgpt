"""Phase 7.5.1 developer CLI for local curriculum preparation, math validation, and dry-run chunking."""

import argparse
import json
from pathlib import Path
import sys

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.ingestion.curriculum_preparer import CurriculumPreparer, default_prepared_dir  # noqa: E402
from app.ingestion.validator import DocumentValidationError  # noqa: E402
from app.schemas.curriculum_prep import PreparedCurriculumDocument  # noqa: E402
from app.schemas.knowledge import GradeId  # noqa: E402

_DEFAULT_PDFS: dict[GradeId, Path] = {
    "grade1": _SERVICE_ROOT / "knowledge_base" / "documents" / "grade1" / "mathematics" / "Grade1_Math_Plain.pdf",
    "grade2": _SERVICE_ROOT / "knowledge_base" / "documents" / "grade2" / "mathematics" / "Grade2_Math_Plain.pdf",
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Locally prepare & validate plain curriculum PDFs (dry-run default, zero API/Qdrant calls)."
    )
    parser.add_argument("--file", type=Path, default=None, help="Path to single PDF file (requires --grade).")
    parser.add_argument(
        "--grade",
        choices=["grade1", "grade2", "all"],
        default="all",
        help="Target grade ('grade1', 'grade2', or 'all' when --file is omitted).",
    )
    parser.add_argument("--subject", default="math", help="Curriculum subject (default: math).")
    parser.add_argument("--dry-run", action="store_true", default=True, help="Validate without writing files (default).")
    parser.add_argument("--execute", action="store_true", help="Write local derivatives under data/prepared_curriculum/.")
    parser.add_argument("--list-lessons", action="store_true", help="Print detected lessons and page spans.")
    parser.add_argument("--math-issues", action="store_true", help="Print detected invalid/missing/ambiguous math items.")
    parser.add_argument("--review-corrections", action="store_true", help="Print applied and pending corrections.")
    parser.add_argument("--preview-chunks", type=int, default=0, help="Preview first N generated chunks per grade.")
    parser.add_argument("--output-dir", type=Path, default=None, help="Custom directory for --execute artifacts.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON summary to stdout.")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON report path.")
    return parser


def _summarize(prepared: PreparedCurriculumDocument, artifacts: dict[str, str] | None = None) -> dict[str, object]:
    return {
        "document_id": prepared.document_id,
        "grade": prepared.grade,
        "subject": prepared.subject,
        "dataset_tier": prepared.dataset_tier,
        "source_filename": prepared.source_filename,
        "source_file_hash": prepared.source_file_hash,
        "total_pages": prepared.total_pages,
        "detected_lessons": prepared.detected_lessons,
        "expected_lessons": prepared.expected_lessons,
        "lessons_covered": prepared.lessons_covered,
        "original_char_count": prepared.original_char_count,
        "cleaned_char_count": prepared.cleaned_char_count,
        "removed_artifacts_count": prepared.removed_artifacts_count,
        "teacher_notes_count": prepared.teacher_notes_count,
        "math_validation": prepared.math_validation.model_dump(mode="json"),
        "applied_corrections_count": len(prepared.applied_corrections),
        "pending_or_rejected_corrections_count": len(prepared.pending_or_rejected_corrections),
        "unresolved_issues_count": len(prepared.unresolved_issues),
        "quarantined_count": prepared.quarantined_count,
        "total_chunks": prepared.total_chunks,
        "min_chunk_tokens": prepared.min_chunk_tokens,
        "max_chunk_tokens": prepared.max_chunk_tokens,
        "avg_chunk_tokens": prepared.avg_chunk_tokens,
        "cross_lesson_chunks": prepared.cross_lesson_chunks,
        "external_api_calls": 0,
        "qdrant_writes": 0,
        "artifacts": artifacts or {},
    }


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    execute_mode = bool(args.execute)

    targets: list[tuple[GradeId, Path]] = []
    if args.file is not None:
        if args.grade == "all":
            print(
                json.dumps({"success": False, "error": "--grade must be specified explicitly when using --file."}),
                file=sys.stderr,
            )
            return 1
        targets.append((args.grade, args.file))  # type: ignore[arg-type]
    else:
        if args.grade in ("grade1", "all"):
            targets.append(("grade1", _DEFAULT_PDFS["grade1"]))
        if args.grade in ("grade2", "all"):
            targets.append(("grade2", _DEFAULT_PDFS["grade2"]))

    preparer = CurriculumPreparer()
    results: list[dict[str, object]] = []
    prepared_docs: list[PreparedCurriculumDocument] = []

    try:
        for g_id, pdf_path in targets:
            prep = preparer.prepare(file_path=pdf_path, grade=g_id, subject=args.subject)
            prepared_docs.append(prep)
            written = (
                preparer.write_local_artifacts(prep, output_dir=args.output_dir)
                if execute_mode
                else None
            )
            results.append(_summarize(prep, written))
    except DocumentValidationError as exc:
        print(
            json.dumps({"success": False, "code": exc.code, "message": exc.message, "details": exc.details}, indent=2),
            file=sys.stderr,
        )
        return 1

    payload = {
        "mode": "execute" if execute_mode else "dry_run",
        "output_dir": str((args.output_dir or default_prepared_dir()).resolve()) if execute_mode else None,
        "external_api_calls": 0,
        "qdrant_writes": 0,
        "documents": results,
    }

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    print(f"=== CURRICULUM PREPARATION ({'EXECUTE' if execute_mode else 'DRY-RUN'}) ===")
    print("External API Calls: 0 | Qdrant Vector Writes: 0")
    for doc, summ in zip(prepared_docs, results):
        print(
            f"\n[{doc.grade}] {doc.source_filename} (sha256={doc.source_file_hash[:12]}...)"
            f"\n  Pages: {doc.total_pages} | Lessons: {doc.detected_lessons}/{doc.expected_lessons or doc.detected_lessons} (covered={doc.lessons_covered})"
            f"\n  Chars: {doc.original_char_count} -> {doc.cleaned_char_count} | Removed artifacts: {doc.removed_artifacts_count} | Teacher notes: {doc.teacher_notes_count}"
            f"\n  Math: checked={doc.math_validation.total_checked}, valid={doc.math_validation.valid_count}, invalid={doc.math_validation.invalid_count}, missing={doc.math_validation.missing_operand_count}, ambiguous={doc.math_validation.ambiguous_count}, unsupported={doc.math_validation.unsupported_count}"
            f"\n  Corrections applied={len(doc.applied_corrections)} | Unresolved={len(doc.unresolved_issues)} | Quarantined={doc.quarantined_count}"
            f"\n  Chunks: total={doc.total_chunks} (min={doc.min_chunk_tokens}, max={doc.max_chunk_tokens}, avg={doc.avg_chunk_tokens}) | cross_lesson_chunks={doc.cross_lesson_chunks}"
        )
        if args.list_lessons:
            print("  -- Lessons --")
            for ls in doc.lessons:
                print(f"    {ls.lesson_number:02d}. [p.{ls.page_range}] {ls.lesson_title} (chunks={ls.chunk_count}, notes={len(ls.teacher_notes)}, status={ls.status})")
        if args.math_issues:
            print("  -- Flagged Math Items --")
            for mi in doc.math_items:
                if mi.status in ("invalid", "missing_operand", "ambiguous"):
                    print(f"    [{mi.item_id}] L{mi.lesson_number:02d} p.{mi.page_number} ({mi.status}/{mi.category}): {mi.expression}")
        if args.review_corrections:
            print("  -- Applied Corrections --")
            for c in doc.applied_corrections:
                print(f"    [{c.correction_id}] p.{c.page_number}: '{c.original_text}' -> '{c.proposed_text}'")
            print("  -- Pending / Quarantined Issues --")
            for u in doc.unresolved_issues:
                print(f"    [{u.issue_id}] L{u.lesson_number:02d} p.{u.page_number} quarantined={u.quarantined}: {u.original_text}")
        if args.preview_chunks > 0:
            print(f"  -- Sample Chunks (first {args.preview_chunks}) --")
            for ch in doc.chunks[: args.preview_chunks]:
                print(f"    Chunk #{ch.chunk_index} [L{ch.lesson_number}: {ch.lesson} | p.{ch.page_range} | {ch.token_count} tok]: {ch.text[:180]}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
