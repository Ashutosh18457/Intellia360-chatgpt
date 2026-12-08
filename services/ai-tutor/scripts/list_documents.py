"""Read-only CLI tool to inspect registered curriculum documents and Qdrant vector counts."""

import argparse
import json
from pathlib import Path
import sys

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.config import get_settings  # noqa: E402
from app.ingestion.document_registry import SQLiteDocumentRegistry, resolve_registry_path  # noqa: E402
from app.rag.collections import VALID_GRADES, resolve_collection_name  # noqa: E402
from app.rag.vector_store import QdrantVectorStore, VectorStoreError  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="List registered curriculum documents from SQLite registry and inspect Qdrant counts (read-only)."
    )
    parser.add_argument("--grade", choices=list(VALID_GRADES), help="Filter by grade (grade1..grade12).")
    parser.add_argument("--subject", help="Filter by subject (e.g., math).")
    parser.add_argument(
        "--status",
        choices=["pending", "processing", "completed", "failed", "updating", "deleting"],
        help="Filter by ingestion status.",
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
    parser.add_argument("--json", action="store_true", help="Output structured JSON.")
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.registry_path is not None:
        settings = settings.model_copy(
            update={"DOCUMENT_REGISTRY_PATH": str(args.registry_path)}
        )

    db_path = resolve_registry_path(settings.DOCUMENT_REGISTRY_PATH)
    records = []
    interrupted = []
    if db_path.exists():
        registry = SQLiteDocumentRegistry(db_path=db_path)
        records = registry.list_documents(
            grade=args.grade,
            subject=args.subject,
            status=args.status,
        )
        interrupted = registry.list_interrupted_attempts()

    collection_counts: dict[str, int] = {}
    qdrant_connected = False
    qdrant_error: str | None = None
    try:
        with QdrantVectorStore(settings=settings, collection_prefix=args.collection_prefix) as store:
            qdrant_connected, qdrant_error = store.check_connectivity()
            if qdrant_connected:
                for item in store.list_collections_status():
                    if args.grade and item.grade != args.grade:
                        continue
                    collection_counts[item.collection_name] = item.points_count if item.exists else 0
    except VectorStoreError as exc:
        qdrant_connected = False
        qdrant_error = exc.message

    if args.json:
        print(
            json.dumps(
                {
                    "registry_exists": db_path.exists(),
                    "registry_path": str(db_path),
                    "total_documents": len(records),
                    "interrupted_attempts": [item.model_dump() for item in interrupted],
                    "documents": [rec.model_dump() for rec in records],
                    "qdrant_connected": qdrant_connected,
                    "qdrant_error": qdrant_error,
                    "collection_point_counts": collection_counts,
                },
                indent=2,
            )
        )
        return 0

    print("=== INTELLIA AI TUTOR — REGISTERED CURRICULUM DOCUMENTS ===")
    print(f"Registry DB      : {db_path} (exists={db_path.exists()})")
    print(f"Documents found  : {len(records)}")
    print(f"Interrupted runs : {len(interrupted)}")
    if not records:
        print("No registered curriculum documents match the filter.")
    else:
        for rec in records:
            coll = resolve_collection_name(rec.grade, prefix=args.collection_prefix)
            print(
                f"- [{rec.grade}] {rec.document_id} (v{rec.document_version}) | "
                f"tier={rec.dataset_tier} | status={rec.ingestion_status} | subject={rec.subject} | "
                f"pages={rec.total_pages} | chunks={rec.total_chunks} | "
                f"vectors={rec.indexed_vectors} | model={rec.embedding_model} | "
                f"collection={coll}"
            )
            if rec.error_summary:
                print(f"    note: {rec.error_summary}")

    if interrupted:
        print("\nInterrupted ingestion attempts detected (run reconcile or --reconcile --execute):")
        for att in interrupted:
            print(
                f"  * attempt={att.attempt_id} | grade={att.grade} | doc={att.document_id} "
                f"v{att.document_version} | status={att.status} | staged_points={len(att.point_ids)}"
            )

    print("\n=== QDRANT GRADE COLLECTION POINT COUNTS ===")
    if not qdrant_connected:
        print(f"Qdrant unavailable: {qdrant_error}")
    else:
        for coll_name, cnt in collection_counts.items():
            print(f"- {coll_name:<22} : {cnt} points")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
