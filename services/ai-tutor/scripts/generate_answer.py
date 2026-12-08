"""Developer CLI tool to test Phase 6 retrieval + grounded answer generation (NOT a student endpoint)."""

import argparse
import json
from pathlib import Path
import sys

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from pydantic import ValidationError  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.generation.answer_generator import CurriculumAnswerGenerator  # noqa: E402
from app.ingestion.document_registry import SQLiteDocumentRegistry  # noqa: E402
from app.rag.retriever import GradeIsolatedRetriever, RetrievalValidationError  # noqa: E402
from app.rag.vector_store import QdrantVectorStore, VectorStoreError  # noqa: E402
from app.schemas.generation import GenerationRequest, GenerationResponse  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Developer testing CLI for grounded AI answer generation (NOT an authenticated student endpoint). "
            "Enforces server-controlled retrieval policy without insecure overrides."
        )
    )
    parser.add_argument("--question", required=True, help="Student question text.")
    parser.add_argument(
        "--grade",
        required=True,
        type=int,
        help="Verified selected grade integer (1 through 12).",
    )
    parser.add_argument("--subject", default=None, help="Optional subject filter.")
    parser.add_argument("--chapter", default=None, help="Optional chapter filter.")
    parser.add_argument("--lesson", default=None, help="Optional lesson filter.")
    parser.add_argument("--topic", default=None, help="Optional topic filter.")
    parser.add_argument("--registry-path", type=Path, default=None, help="Optional SQLite registry override.")
    parser.add_argument("--collection-prefix", default="intellia_kb_", help="Qdrant collection prefix.")
    parser.add_argument("--json", action="store_true", help="Output structured JSON response.")
    return parser


def _print_response(resp: GenerationResponse) -> None:
    print("=== INTELLIA AI TUTOR — GROUNDED GENERATION CLI (DEV TOOL ONLY) ===")
    print("Note: Developer testing CLI only; NOT an authenticated student endpoint.")
    print(f"Request ID          : {resp.request_id}")
    print(f"Generation Status   : {resp.status}")
    print(f"Retrieval Status    : {resp.retrieval_status}")
    print(f"Verified Grade      : Grade {resp.verified_grade}")
    print(f"Provider / Model    : {resp.provider} / {resp.model}")
    print(
        f"Tokens (in / out)   : {resp.input_tokens} / {resp.output_tokens} "
        f"({resp.token_count_source})"
    )
    print(
        f"Latency (ms)        : retrieval={resp.retrieval_latency_ms:.2f}, "
        f"generation={resp.generation_latency_ms:.2f}, validation={resp.validation_latency_ms:.2f}, "
        f"total={resp.total_latency_ms:.2f}"
    )
    print(f"Corrective Attempts : {resp.corrective_attempts}")
    if resp.error_code:
        print(f"Error Code          : {resp.error_code}")
    if resp.warnings:
        print(f"Warnings            : {'; '.join(resp.warnings)}")

    print("\n=== ANSWER ===")
    print(resp.answer)

    print("\n=== SOURCE CITATIONS ===")
    if not resp.citations:
        print("None")
    else:
        for cit in resp.citations:
            print(
                f"- [{cit.citation_id}] score={cit.similarity_score:.4f} | "
                f"doc={cit.document_id} (v{cit.document_version}) | '{cit.document_title}' | "
                f"{cit.lesson} | p.{cit.page_number}"
            )


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        req = GenerationRequest(
            question=args.question,
            verified_selected_grade=args.grade,
            subject=args.subject,
            chapter=args.chapter,
            lesson=args.lesson,
            topic=args.topic,
        )
    except (ValidationError, ValueError) as exc:
        err = {
            "status": "invalid_query",
            "error_code": "INVALID_GENERATION_REQUEST",
            "message": str(exc),
        }
        if args.json:
            print(json.dumps(err, indent=2), file=sys.stderr)
        else:
            print(f"ERROR [INVALID_GENERATION_REQUEST]: {exc}", file=sys.stderr)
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
            allow_policy_overrides=False,
        )
        generator = CurriculumAnswerGenerator(
            settings=settings,
            retriever=retriever,
        )
        resp = generator.generate(req)
        if args.json:
            print(resp.model_dump_json(indent=2))
        else:
            _print_response(resp)
        return 0 if resp.status in ("success", "insufficient_context", "knowledge_base_empty", "safety_refusal") else 1
    except (RetrievalValidationError, VectorStoreError) as exc:
        err = {"status": "retrieval_error", "error_code": exc.code, "message": exc.message}
        if args.json:
            print(json.dumps(err, indent=2), file=sys.stderr)
        else:
            print(f"ERROR [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    finally:
        if vector_store is not None:
            vector_store.close()


if __name__ == "__main__":
    raise SystemExit(main())
