"""Developer CLI tool to test Phase 5 grade-isolated retrieval (read-only; no LLM generation)."""

import argparse
import json
from pathlib import Path
import sys

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from pydantic import ValidationError  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.ingestion.document_registry import SQLiteDocumentRegistry  # noqa: E402
from app.rag.retriever import GradeIsolatedRetriever, RetrievalValidationError  # noqa: E402
from app.rag.vector_store import QdrantVectorStore, VectorStoreError  # noqa: E402
from app.schemas.retrieval import RetrievalRequest, RetrievalResponse  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Developer retrieval inspection CLI (NOT an authenticated student endpoint). "
            "Validates inputs, queries strictly within the selected grade collection using the "
            "authoritative document registry, and returns structured context + citations without LLM calls."
        )
    )
    parser.add_argument("--question", required=True, help="Student question text.")
    parser.add_argument(
        "--grade",
        required=True,
        type=int,
        help="Authoritative selected grade integer (1 through 12).",
    )
    parser.add_argument("--subject", default=None, help="Optional subject filter (e.g., math).")
    parser.add_argument("--chapter", default=None, help="Optional chapter filter.")
    parser.add_argument("--lesson", default=None, help="Optional lesson filter.")
    parser.add_argument("--topic", default=None, help="Optional topic filter.")
    parser.add_argument("--top-k", type=int, default=None, help="Optional max accepted chunks (1..20).")
    parser.add_argument(
        "--min-score",
        type=float,
        default=None,
        help="Optional cosine similarity threshold override (0.0..1.0).",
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
        "--allow-policy-override",
        action="store_true",
        help="Developer calibration option allowing weaker min-score or larger top-k than server defaults.",
    )
    parser.add_argument("--json", action="store_true", help="Output structured JSON response.")
    return parser


def _print_response(resp: RetrievalResponse) -> None:
    print("=== INTELLIA AI TUTOR — GRADE-ISOLATED RETRIEVAL CLI (DEV TOOL ONLY) ===")
    print("Note: This developer CLI simulates server-verified grade context; no LLM answer is generated.")
    print(f"Request ID              : {resp.request_id}")
    print(f"Status                  : {resp.status}")
    print(f"Verified Grade          : Grade {resp.verified_grade}")
    if resp.error_code:
        print(f"Error Code              : {resp.error_code}")
    print(f"Normalized Question     : {resp.normalized_question}")
    print(f"Similarity Threshold    : {resp.similarity_threshold:.2f}")
    print(
        f"Chunks (cand/acc/rej)   : {resp.candidate_count} / "
        f"{resp.accepted_chunk_count} / {resp.rejected_chunk_count}"
    )
    print(f"Context Token Estimate  : {resp.context_token_estimate}")
    print(
        f"Latency (ms)            : embed={resp.embedding_latency_ms:.2f}, "
        f"search={resp.search_latency_ms:.2f}, total={resp.total_latency_ms:.2f}"
    )
    if resp.warnings:
        print(f"Warnings                : {'; '.join(resp.warnings)}")

    print("\n=== SOURCE CITATIONS ===")
    if not resp.citations:
        print("None")
    else:
        for cit in resp.citations:
            print(
                f"- [{cit.citation_id}] score={cit.similarity_score:.4f} | "
                f"doc={cit.document_id} (v{cit.document_version}) | "
                f"'{cit.document_title}' | {cit.lesson} | p.{cit.page_number} | chunk={cit.chunk_id}"
            )

    if resp.context:
        print("\n=== CONSTRUCTED CONTEXT ===")
        print(resp.context)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        req = RetrievalRequest(
            question=args.question,
            verified_selected_grade=args.grade,
            subject=args.subject,
            chapter=args.chapter,
            lesson=args.lesson,
            topic=args.topic,
            top_k=args.top_k,
            min_score=args.min_score,
        )
    except (ValidationError, ValueError) as exc:
        err_payload = {
            "status": "invalid_query",
            "error_code": "INVALID_RETRIEVAL_REQUEST",
            "message": str(exc),
        }
        if args.json:
            print(json.dumps(err_payload, indent=2), file=sys.stderr)
        else:
            print(f"ERROR [INVALID_RETRIEVAL_REQUEST]: {exc}", file=sys.stderr)
        return 1

    settings = get_settings()
    if args.registry_path is not None:
        settings = settings.model_copy(
            update={"DOCUMENT_REGISTRY_PATH": str(args.registry_path)}
        )

    registry = SQLiteDocumentRegistry(settings=settings, create_if_missing=False)
    vector_store: QdrantVectorStore | None = None
    try:
        vector_store = QdrantVectorStore(
            settings=settings,
            collection_prefix=args.collection_prefix,
        )
        retriever = GradeIsolatedRetriever(
            settings=settings,
            registry=registry,
            vector_store=vector_store,
            collection_prefix=args.collection_prefix,
            allow_policy_overrides=args.allow_policy_override,
        )
        response = retriever.retrieve(req)
        if args.json:
            print(response.model_dump_json(indent=2))
        else:
            _print_response(response)
        return 0 if response.status in ("success", "insufficient_context", "knowledge_base_empty") else 1
    except (RetrievalValidationError, VectorStoreError) as exc:
        err_payload = {
            "status": "retrieval_error",
            "error_code": exc.code,
            "message": exc.message,
        }
        if args.json:
            print(json.dumps(err_payload, indent=2), file=sys.stderr)
        else:
            print(f"ERROR [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    finally:
        if vector_store is not None:
            vector_store.close()


if __name__ == "__main__":
    raise SystemExit(main())
