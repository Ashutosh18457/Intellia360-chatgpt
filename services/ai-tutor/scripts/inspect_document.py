"""CLI tool to inspect Phase 2 document extraction, cleaning, and chunking."""

import argparse
import json
from pathlib import Path
import sys

# Ensure services/ai-tutor is importable when invoked directly as `python scripts/inspect_document.py`.
_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.ingestion.pipeline import process_document_safe  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect Intellia AI Tutor document processing (Phase 2, no vector DB).",
    )
    parser.add_argument("file_path", type=Path, help="Path to a .pdf, .txt, or .md file.")
    parser.add_argument("--document-id", required=True, help="Unique document identifier.")
    parser.add_argument("--title", required=True, help="Human-readable document title.")
    parser.add_argument("--grade", required=True, help="Authorized grade (grade1..grade12).")
    parser.add_argument("--subject", default="math", help="Curriculum subject (default: math).")
    parser.add_argument("--chapter", required=True, help="Chapter name.")
    parser.add_argument("--lesson", required=True, help="Lesson name or ID.")
    parser.add_argument("--topic", required=True, help="Topic name.")
    parser.add_argument(
        "--samples",
        type=int,
        default=3,
        help="Number of sample chunks to display (default: 3).",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to export full JSON inspection output (gitignored).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    raw_metadata = {
        "document_id": args.document_id,
        "document_title": args.title,
        "grade": args.grade,
        "subject": args.subject,
        "chapter": args.chapter,
        "lesson": args.lesson,
        "topic": args.topic,
    }

    result, error = process_document_safe(args.file_path, raw_metadata)

    if error is not None:
        print(f"[VALIDATION ERROR] {error.code}: {error.message}", file=sys.stderr)
        if error.details:
            print(json.dumps(error.details, indent=2), file=sys.stderr)
        if args.json_out is not None:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(
                json.dumps(
                    {
                        "success": False,
                        "error": {
                            "code": error.code,
                            "message": error.message,
                            "details": error.details,
                        },
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        return 1

    assert result is not None
    summary = result.summary

    print("=== DOCUMENT METADATA ===")
    print(f"Document ID   : {result.metadata.document_id}")
    print(f"Title         : {result.metadata.document_title}")
    print(f"Grade         : {result.metadata.grade}")
    print(f"Subject       : {result.metadata.subject}")
    print(f"Chapter       : {result.metadata.chapter}")
    print(f"Lesson        : {result.metadata.lesson}")
    print(f"Topic         : {result.metadata.topic}")

    print("\n=== EXTRACTION & TOKEN SUMMARY ===")
    print(f"Total pages           : {summary.total_pages}")
    print(f"Pages containing text : {summary.pages_containing_text}")
    print(f"Extracted characters  : {summary.extracted_character_count}")
    print(f"Total chunks          : {summary.total_chunks}")
    print(f"Min chunk tokens      : {summary.min_chunk_token_count}")
    print(f"Max chunk tokens      : {summary.max_chunk_token_count}")
    print(f"Avg chunk tokens      : {summary.average_chunk_token_count}")
    print(f"Processing duration   : {summary.processing_duration_ms} ms")

    if summary.warnings:
        print("\n=== WARNINGS ===")
        for warning in summary.warnings:
            print(f"- {warning}")

    sample_limit = max(0, args.samples)
    if sample_limit > 0:
        print(f"\n=== SAMPLE CHUNKS (first {min(sample_limit, len(result.chunks))}) ===")
        for chunk in result.chunks[:sample_limit]:
            print(
                f"\n[Chunk #{chunk.chunk_index}] id={chunk.chunk_id} "
                f"page={chunk.page_number} tokens={chunk.token_count} "
                f"hash={chunk.content_hash[:12]}..."
            )
            print(chunk.text)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        print(f"\nExported inspection JSON to: {args.json_out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
