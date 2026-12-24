"""CLI tool to safely delete a single document from one grade collection and the SQLite registry."""

import argparse
import json
from pathlib import Path
import sys

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.config import get_settings  # noqa: E402
from app.ingestion.document_registry import SQLiteDocumentRegistry  # noqa: E402
from app.ingestion.ingestion_result import IngestionError  # noqa: E402
from app.ingestion.ingestion_service import KnowledgeIngestionService  # noqa: E402
from app.rag.collections import VALID_GRADES  # noqa: E402
from app.rag.vector_store import QdrantVectorStore, VectorStoreError  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Delete one registered document strictly from its grade collection and registry (requires --confirm)."
    )
    parser.add_argument("--grade", required=True, choices=list(VALID_GRADES), help="Target grade (grade1..grade12).")
    parser.add_argument("--document-id", required=True, help="Registered document_id to delete.")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Explicitly confirm deletion of vectors and registry entry.",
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

    registry = SQLiteDocumentRegistry(settings=settings)
    vector_store: QdrantVectorStore | None = None
    try:
        vector_store = QdrantVectorStore(
            settings=settings,
            collection_prefix=args.collection_prefix,
        )
        service = KnowledgeIngestionService(
            settings=settings,
            registry=registry,
            vector_store=vector_store,
        )
        result = service.delete_document(
            grade=args.grade,
            document_id=args.document_id,
            confirm=args.confirm,
        )
        if args.json:
            print(result.model_dump_json(indent=2))
        else:
            print("=== DOCUMENT DELETION REPORT ===")
            print(f"Success        : {result.success}")
            print(f"Document ID    : {result.document_id}")
            print(f"Grade          : {result.grade}")
            print(f"Collection     : {result.collection_name}")
            print(
                f"Points         : {result.collection_points_before} -> {result.collection_points_after} "
                f"(removed {result.deleted_vectors_expected})"
            )
            print(f"Registry removed: {result.registry_record_removed}")
        return 0
    except (IngestionError, VectorStoreError) as exc:
        if args.json:
            print(
                json.dumps(
                    {"success": False, "code": exc.code, "message": exc.message},
                    indent=2,
                ),
                file=sys.stderr,
            )
        else:
            print(f"ERROR [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    finally:
        if vector_store is not None:
            vector_store.close()


if __name__ == "__main__":
    raise SystemExit(main())
