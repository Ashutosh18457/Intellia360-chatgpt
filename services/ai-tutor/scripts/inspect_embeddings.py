"""CLI tool to inspect Gemini Embedding API generation, normalization, and similarity."""

import argparse
from pathlib import Path
import sys
import time

import numpy as np

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.config import get_settings  # noqa: E402
from app.rag.embedder import (  # noqa: E402
    EmbeddingError,
    cosine_similarity,
    create_embedding_provider,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect Gemini Embedding API vectors, L2 norms, cosine similarity, and latency.",
    )
    parser.add_argument(
        "--query",
        default="How do I add two fractions with the same denominator?",
        help="Synthetic educational query sentence.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    provider = create_embedding_provider(settings)

    print("=== EMBEDDING PROVIDER CONFIGURATION ===")
    print(f"Provider   : {provider.provider_name}")
    print(f"Model      : {provider.model_name}")
    print(f"Dimension  : {provider.dimension}")

    docs = [
        "To add fractions with like denominators, add the numerators and keep the denominator.",
        "To compare 3/4 and 1/2, convert 1/2 to 2/4 first.",
        "Photosynthesis converts sunlight into chemical energy in plant leaves.",
    ]

    try:
        t0 = time.perf_counter()
        query_vec = provider.embed_query(args.query)
        query_ms = round((time.perf_counter() - t0) * 1000, 2)

        t1 = time.perf_counter()
        doc_vecs = provider.embed_documents(docs, title="Synthetic Math Notes")
        batch_ms = round((time.perf_counter() - t1) * 1000, 2)
    except EmbeddingError as exc:
        print(f"[EMBEDDING ERROR] {exc.code}: {exc.message}", file=sys.stderr)
        return 1

    norm = float(np.linalg.norm(np.asarray(query_vec, dtype=np.float64)))
    print(f"\nQuery vector dim  : {len(query_vec)}")
    print(f"Query vector norm : {norm:.6f}")
    print(f"Sample values     : {[round(x, 6) for x in query_vec[:8]]}")

    print("\n=== DOCUMENT VS QUERY COSINE SIMILARITY (SYNTHETIC) ===")
    print(f"Query vs. related fraction rule     : {cosine_similarity(query_vec, doc_vecs[0]):.4f}")
    print(f"Query vs. fraction comparison       : {cosine_similarity(query_vec, doc_vecs[1]):.4f}")
    print(f"Query vs. unrelated biology sentence: {cosine_similarity(query_vec, doc_vecs[2]):.4f}")

    print("\n=== MEASURED API LATENCY ===")
    print(f"Single query latency : {query_ms} ms")
    print(f"Batch (3 docs)       : {batch_ms} ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

