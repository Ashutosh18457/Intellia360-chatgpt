"""CLI tool to inspect Qdrant connectivity and all 12 grade collections (read-only by default)."""

import argparse
from pathlib import Path
import sys

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.config import get_settings  # noqa: E402
from app.rag.vector_store import QdrantVectorStore, resolve_qdrant_local_path  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect Qdrant connectivity and all 12 grade collections (read-only unless --init is supplied).",
    )
    parser.add_argument(
        "--init",
        action="store_true",
        help="Idempotently create any missing grade collections (off by default).",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    location = (
        str(resolve_qdrant_local_path(settings.QDRANT_LOCAL_PATH))
        if settings.QDRANT_MODE == "local"
        else settings.QDRANT_URL
    )

    with QdrantVectorStore(settings=settings) as store:
        connected, error = store.check_connectivity()

        print("=== QDRANT VECTOR STORE INSPECTION ===")
        print(f"Qdrant mode      : {settings.QDRANT_MODE}")
        print(f"Target           : {location}")
        print(f"Expected embed   : {settings.EMBEDDING_PROVIDER}:{settings.GEMINI_EMBEDDING_MODEL} ({settings.EMBEDDING_DIMENSION}d)")
        print(f"Connected        : {connected}")

        if not connected:
            print(f"Error            : {error}", file=sys.stderr)
            return 1

        if args.init:
            init_report = store.initialize_collections()
            print(
                f"Initialized      : created={len(init_report.created)}, "
                f"existing_valid={len(init_report.existing_valid)}, "
                f"incompatible={len(init_report.incompatible)}"
            )

        statuses = store.list_collections_status()
        print("\n=== GRADE COLLECTIONS (grade1..grade12) ===")
        for item in statuses:
            state = "OK" if item.exists and item.compatible else ("MISSING" if not item.exists else "INCOMPATIBLE")
            print(
                f"- {item.collection_name:<20} | status={state:<12} | "
                f"dim={str(item.vector_dimension):<4} | distance={str(item.distance):<8} | "
                f"points={item.points_count}"
            )
            for issue in item.issues:
                if item.exists:
                    print(f"    issue: {issue}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

