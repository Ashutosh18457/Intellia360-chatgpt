"""CLI tool to validate, preview (dry-run by default), or execute curriculum document ingestion."""

import argparse
import json
from pathlib import Path
import sys

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.config import get_settings  # noqa: E402
from app.ingestion.document_registry import SQLiteDocumentRegistry  # noqa: E402
from app.ingestion.ingestion_result import IngestionError, IngestionReport  # noqa: E402
from app.ingestion.ingestion_service import KnowledgeIngestionService  # noqa: E402
from app.ingestion.validator import DocumentValidationError  # noqa: E402
from app.rag.vector_store import QdrantVectorStore, VectorStoreError  # noqa: E402
from app.schemas.ingestion import DryRunReport  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Ingest a curriculum document into its grade-specific Qdrant collection and SQLite registry. "
            "Defaults to --dry-run (no Gemini API calls, Qdrant writes, or registry changes) unless --execute is passed."
        )
    )
    parser.add_argument("--manifest", type=Path, help="Optional JSON manifest with metadata and page_overrides.")
    parser.add_argument(
        "--prepared-json",
        type=Path,
        help="Path to Phase 7.5.1 prepared curriculum JSON (<stem>_prepared.json).",
    )
    parser.add_argument("--file", type=Path, help="Path to PDF, TXT, or Markdown curriculum file.")
    parser.add_argument("--document-id", help="Explicit unique document identifier within the target grade.")
    parser.add_argument("--title", help="Human-readable curriculum document title.")
    parser.add_argument("--grade", help="Required authoritative target grade: grade1..grade12.")
    parser.add_argument("--subject", default="math", help="Curriculum subject identifier (default: math).")
    parser.add_argument("--chapter", help="Chapter label.")
    parser.add_argument("--lesson", help="Lesson label.")
    parser.add_argument("--topic", help="Topic label.")
    parser.add_argument(
        "--dataset-tier",
        choices=["development", "test", "production"],
        default=None,
        help="Dataset lifecycle tier ('development', 'test', or 'production').",
    )

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate, extract, clean, chunk, and check duplicates without Gemini API or DB writes (default).",
    )
    mode_group.add_argument(
        "--execute",
        action="store_true",
        help="Execute live Gemini embedding, Qdrant indexing, and SQLite registry updates.",
    )

    parser.add_argument(
        "--replace",
        action="store_true",
        help="Allow safe replacement of an existing registered document whose content or config changed.",
    )
    parser.add_argument(
        "--reconcile",
        action="store_true",
        help="Reconcile any previously interrupted processing/updating attempts before running.",
    )
    parser.add_argument(
        "--registry-path",
        type=Path,
        default=None,
        help="Optional override path for SQLite document registry.",
    )
    parser.add_argument(
        "--collection-prefix",
        default="intellia_kb_",
        help="Optional Qdrant collection prefix (default: intellia_kb_).",
    )
    parser.add_argument(
        "--init-collections",
        action="store_true",
        help="Idempotently initialize missing grade collections under the selected prefix before --execute.",
    )
    parser.add_argument("--json", action="store_true", help="Print structured JSON output.")
    return parser


def _print_dry_run(report: DryRunReport) -> None:
    print("=== DRY-RUN INGESTION PREVIEW (NO EXTERNAL API / DB WRITES) ===")
    print(f"Action                  : {report.action}")
    print(f"Duplicate status        : {report.duplicate_status}")
    print(f"Document ID             : {report.document_id}")
    print(f"Grade / Subject / Tier  : {report.grade} / {report.subject} / {report.dataset_tier}")
    print(f"Target collection       : {report.collection_name}")
    print(f"File SHA-256            : {report.file_hash}")
    print(f"Total pages / with text : {report.total_pages} / {report.pages_with_text}")
    print(f"Total chunks            : {report.total_chunks}")
    print(
        f"Local token estimates   : min={report.chunk_token_estimate_min}, "
        f"max={report.chunk_token_estimate_max}, avg={report.chunk_token_estimate_avg} "
        f"({report.token_count_source})"
    )
    print(f"Planned version         : v{report.planned_document_version}")
    print(
        f"Gemini API called       : embed={report.gemini_embedding_api_called}, "
        f"count_tokens={report.gemini_native_token_counts_called}"
    )
    print(
        f"State modified          : registry={report.registry_modified}, "
        f"vector_store={report.vector_store_modified}"
    )
    if report.prepared_filter_summary:
        pfs = report.prepared_filter_summary
        print(
            f"Prepared filter         : prepared={pfs.get('total_prepared_chunks')}, "
            f"eligible={pfs.get('eligible_chunks')}, "
            f"excluded_notes={pfs.get('excluded_teacher_note_chunks')}, "
            f"excluded_corrupted={pfs.get('excluded_corrupted_math_chunks')}, "
            f"preserved_exercises={pfs.get('preserved_exercise_chunks')}"
        )
    if report.warnings:
        print(f"Warnings                : {'; '.join(report.warnings)}")


def _print_report(report: IngestionReport) -> None:
    print("=== DOCUMENT INGESTION REPORT ===")
    print(f"Success                 : {report.success}")
    print(f"Action                  : {report.action}")
    print(f"Document ID             : {report.document_id}")
    print(f"Grade / Subject / Tier  : {report.grade} / {report.subject} / {report.dataset_tier}")
    print(f"Collection              : {report.collection_name}")
    print(f"Document version        : v{report.document_version}")
    print(f"File SHA-256            : {report.file_hash}")
    print(
        f"Embedding config        : {report.embedding_provider}:{report.embedding_model} "
        f"({report.embedding_dimension}d)"
    )
    print(
        f"Counts                  : pages={report.total_pages}, chunks={report.total_chunks}, "
        f"embedded={report.embedded_vectors}, indexed={report.indexed_vectors}, "
        f"skipped={report.skipped_duplicates}"
    )
    print(
        f"Token count check       : source={report.token_count_source}, "
        f"native_checked={report.gemini_native_token_counts_checked}"
    )
    print(f"Registry status         : {report.registry_status}")
    print(f"Duration (ms)           : {report.processing_duration_ms}")
    if report.prepared_filter_summary:
        pfs = report.prepared_filter_summary
        print(
            f"Prepared filter         : prepared={pfs.get('total_prepared_chunks')}, "
            f"eligible={pfs.get('eligible_chunks')}, "
            f"excluded_notes={pfs.get('excluded_teacher_note_chunks')}, "
            f"excluded_corrupted={pfs.get('excluded_corrupted_math_chunks')}, "
            f"preserved_exercises={pfs.get('preserved_exercise_chunks')}"
        )
    if report.warnings:
        print(f"Warnings                : {'; '.join(report.warnings)}")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    dry_run = not args.execute

    settings = get_settings()
    if args.registry_path is not None:
        settings = settings.model_copy(
            update={"DOCUMENT_REGISTRY_PATH": str(args.registry_path)}
        )

    registry = SQLiteDocumentRegistry(
        settings=settings,
        create_if_missing=not dry_run,
    )
    vector_store: QdrantVectorStore | None = None

    try:
        if not dry_run:
            vector_store = QdrantVectorStore(
                settings=settings,
                collection_prefix=args.collection_prefix,
            )
        service = KnowledgeIngestionService(
            settings=settings,
            registry=registry,
            vector_store=vector_store,
            collection_prefix=args.collection_prefix,
        )

        if args.reconcile and not dry_run:
            reconciled = service.reconcile_interrupted_ingestions()
            if reconciled and not args.json:
                print(f"Reconciled {len(reconciled)} interrupted attempt(s) prior to ingestion.")

        if args.init_collections and not dry_run:
            vector_store.initialize_collections()

        if args.prepared_json is not None:
            result = service.ingest_prepared_curriculum(
                args.prepared_json,
                dataset_tier=args.dataset_tier,
                dry_run=dry_run,
                replace=args.replace,
            )
        elif args.manifest is not None:
            result = service.ingest_manifest(
                args.manifest,
                file_path=args.file,
                dry_run=dry_run,
                replace=args.replace,
            )
        else:
            missing = [
                flag
                for flag, val in (
                    ("--file", args.file),
                    ("--document-id", args.document_id),
                    ("--title", args.title),
                    ("--grade", args.grade),
                    ("--chapter", args.chapter),
                    ("--lesson", args.lesson),
                    ("--topic", args.topic),
                )
                if not val
            ]
            if missing:
                parser.error(
                    f"Missing required arguments without --manifest or --prepared-json: {', '.join(missing)}"
                )
            metadata = {
                "document_id": args.document_id,
                "document_title": args.title,
                "grade": args.grade,
                "subject": args.subject,
                "chapter": args.chapter,
                "lesson": args.lesson,
                "topic": args.topic,
                "dataset_tier": args.dataset_tier or "production",
            }
            result = service.ingest_document(
                args.file,
                metadata,
                dry_run=dry_run,
                replace=args.replace,
            )

        if args.json:
            print(result.model_dump_json(indent=2))
        elif isinstance(result, DryRunReport):
            _print_dry_run(result)
        else:
            _print_report(result)
        return 0

    except (DocumentValidationError, IngestionError, VectorStoreError) as exc:
        payload = {
            "success": False,
            "code": exc.code,
            "message": exc.message,
            "rollback_performed": getattr(exc, "rollback_performed", False),
            "rollback_details": getattr(exc, "rollback_details", None),
        }
        if args.json:
            print(json.dumps(payload, indent=2), file=sys.stderr)
        else:
            print(f"ERROR [{exc.code}]: {exc.message}", file=sys.stderr)
            if payload["rollback_performed"]:
                print(f"Rollback: {payload['rollback_details']}", file=sys.stderr)
        return 1
    finally:
        if vector_store is not None:
            vector_store.close()


if __name__ == "__main__":
    raise SystemExit(main())
