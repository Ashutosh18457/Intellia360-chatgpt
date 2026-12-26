"""Grade-isolated curriculum retrieval orchestrator enforcing the Phase 4 trust contract."""

import inspect
import math
import time
from typing import Any
import uuid

import numpy as np
from pydantic import ValidationError

from app.config import Settings, get_settings
from app.ingestion.document_registry import (
    DocumentRegistry,
    DocumentRegistryError,
    SQLiteDocumentRegistry,
)
from app.rag.citation_builder import build_citations, verify_citations_match_context
from app.rag.collections import CollectionValidationError, resolve_collection_name
from app.rag.context_builder import ContextBuilder
from app.rag.embedder import (
    EmbeddingError,
    EmbeddingProvider,
    create_embedding_provider,
)
from app.rag.math_query_expansion import chunks_support_arithmetic_operations
from app.rag.query_processor import QueryProcessor, QueryValidationError
from app.rag.relevance_filter import RelevanceFilter
from app.rag.vector_store import (
    GradeIsolationError,
    QdrantVectorStore,
    VectorStoreError,
)
from app.schemas.retrieval import (
    RetrievalRequest,
    RetrievalResponse,
    grade_int_to_grade_id,
)


def _sanitize_error_message(exc: Exception) -> str:
    raw = str(exc).strip() or exc.__class__.__name__
    if "AIza" in raw:
        raw = raw.replace("AIza", "[REDACTED]")
    return raw[:400]


class RetrievalValidationError(Exception):
    """Raised when top-level retrieval parameters (such as grade) cannot be validated."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class GradeIsolatedRetriever:
    """
    Phase 5 retrieval pipeline:
    request validation -> conservative query normalization -> authoritative registry check ->
    Qdrant collection check -> Gemini RETRIEVAL_QUERY embedding -> grade-isolated &
    authoritative-version search -> relevance filtering -> context & citation assembly.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        registry: DocumentRegistry | None = None,
        vector_store: QdrantVectorStore | None = None,
        embedder: EmbeddingProvider | None = None,
        query_processor: QueryProcessor | None = None,
        relevance_filter: RelevanceFilter | None = None,
        context_builder: ContextBuilder | None = None,
        collection_prefix: str = "intellia_kb_",
        allow_policy_overrides: bool = False,
    ) -> None:
        self.settings = settings or get_settings()
        self.registry = registry or SQLiteDocumentRegistry(
            settings=self.settings,
            create_if_missing=False,
        )
        self._external_vector_store = vector_store
        self._collection_prefix = (
            vector_store.collection_prefix
            if vector_store is not None
            else collection_prefix
        )
        self._embedder = embedder
        self._allow_policy_overrides = allow_policy_overrides
        self.query_processor = query_processor or QueryProcessor(settings=self.settings)
        self.relevance_filter = relevance_filter or RelevanceFilter()
        self.context_builder = context_builder or ContextBuilder(settings=self.settings)

    def _get_vector_store(self) -> tuple[QdrantVectorStore, bool]:
        if self._external_vector_store is not None:
            return self._external_vector_store, False
        return (
            QdrantVectorStore(
                settings=self.settings,
                collection_prefix=self._collection_prefix,
            ),
            True,
        )

    def _get_embedder(self) -> EmbeddingProvider:
        if self._embedder is not None:
            return self._embedder
        self._embedder = create_embedding_provider(self.settings)
        return self._embedder

    def _validate_query_vector(self, vector: list[float]) -> list[float]:
        expected_dim = self.settings.EMBEDDING_DIMENSION
        if len(vector) != expected_dim:
            raise EmbeddingError(
                code="INVALID_QUERY_VECTOR_DIMENSION",
                message=f"Expected {expected_dim}-dimensional query vector, received {len(vector)}.",
            )
        arr = np.asarray(vector, dtype=np.float64)
        if not np.isfinite(arr).all():
            raise EmbeddingError(
                code="NON_FINITE_QUERY_VECTOR",
                message="Query embedding contained non-finite values.",
            )
        norm = float(np.linalg.norm(arr))
        if not math.isfinite(norm) or norm == 0.0:
            raise EmbeddingError(
                code="ZERO_NORM_QUERY_VECTOR",
                message="Query embedding produced a zero-norm vector.",
            )
        return [float(x) for x in arr.tolist()]

    def _check_registry_versions(self, grade_id: str) -> dict[str, int]:
        """Fail closed whenever authoritative registry verification cannot be completed."""
        if hasattr(self.registry, "inspect_readiness"):
            readiness = self.registry.inspect_readiness()  # type: ignore[attr-defined]
            if not readiness.get("accessible", False):
                raise DocumentRegistryError(
                    code="REGISTRY_UNAVAILABLE",
                    message=str(readiness.get("error") or "Document registry is not accessible."),
                )
            if not readiness.get("initialized", False):
                raise DocumentRegistryError(
                    code="REGISTRY_NOT_INITIALIZED",
                    message="Document registry storage or schema is not initialized.",
                )
        return self.registry.get_authoritative_active_versions(grade_id)  # type: ignore[arg-type]

    def _check_registry_versions_and_tiers(
        self, grade_id: str
    ) -> tuple[dict[str, int], dict[str, str] | None]:
        """Return authoritative active versions and optional dataset tier map (fail-closed)."""
        versions = self._check_registry_versions(grade_id)
        if hasattr(self.registry, "get_authoritative_active_tiers"):
            tiers = self.registry.get_authoritative_active_tiers(  # type: ignore[attr-defined]
                grade_id,
                allowed_dataset_tiers=self.settings.allowed_dataset_tiers(),
            )
            return versions, tiers
        return versions, None

    def retrieve(
        self,
        raw_request: RetrievalRequest | dict[str, Any],
        *,
        deadline_monotonic: float | None = None,
    ) -> RetrievalResponse:
        """Execute grade-isolated retrieval without generating any LLM answer."""
        started = time.perf_counter()

        if isinstance(raw_request, RetrievalRequest):
            req = raw_request
        else:
            try:
                req = RetrievalRequest.model_validate(raw_request)
            except ValidationError as exc:
                # Extract verified_selected_grade only if valid integer 1..12; never guess or coerce invalid grade.
                raw_grade = raw_request.get("verified_selected_grade") if isinstance(raw_request, dict) else None
                if isinstance(raw_grade, bool) or not isinstance(raw_grade, int) or not (1 <= raw_grade <= 12):
                    raise RetrievalValidationError(
                        code="INVALID_VERIFIED_GRADE",
                        message="verified_selected_grade must be a server-verified integer from 1 through 12.",
                    ) from exc

                req_id = (
                    raw_request.get("request_id")
                    if isinstance(raw_request, dict) and isinstance(raw_request.get("request_id"), str)
                    else str(uuid.uuid4())
                )
                return RetrievalResponse(
                    request_id=req_id,
                    status="invalid_query",
                    verified_grade=raw_grade,
                    similarity_threshold=self.settings.RETRIEVAL_MIN_SCORE,
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=[_sanitize_error_message(exc)],
                    error_code="INVALID_RETRIEVAL_REQUEST",
                )

        request_id = req.request_id or str(uuid.uuid4())
        grade_id = grade_int_to_grade_id(req.verified_selected_grade)
        # Resolve target grade collection internally; caller input can never pick a collection.
        resolve_collection_name(grade_id, prefix=self._collection_prefix)

        # Enforce server-controlled retrieval policy bounds unless explicit calibration mode is enabled.
        if not self._allow_policy_overrides:
            if req.min_score is not None and req.min_score < self.settings.RETRIEVAL_MIN_SCORE:
                return RetrievalResponse(
                    request_id=request_id,
                    status="invalid_query",
                    verified_grade=req.verified_selected_grade,
                    similarity_threshold=self.settings.RETRIEVAL_MIN_SCORE,
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=[
                        f"Caller min_score ({req.min_score}) cannot weaken server policy "
                        f"({self.settings.RETRIEVAL_MIN_SCORE})."
                    ],
                    error_code="POLICY_OVERRIDE_FORBIDDEN",
                )
            if req.top_k is not None and req.top_k > self.settings.RETRIEVAL_TOP_K:
                return RetrievalResponse(
                    request_id=request_id,
                    status="invalid_query",
                    verified_grade=req.verified_selected_grade,
                    similarity_threshold=self.settings.RETRIEVAL_MIN_SCORE,
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=[
                        f"Caller top_k ({req.top_k}) cannot exceed server policy "
                        f"({self.settings.RETRIEVAL_TOP_K})."
                    ],
                    error_code="POLICY_OVERRIDE_FORBIDDEN",
                )

        effective_top_k = req.top_k if req.top_k is not None else self.settings.RETRIEVAL_TOP_K
        effective_min_score = (
            req.min_score if req.min_score is not None else self.settings.RETRIEVAL_MIN_SCORE
        )
        candidate_k = max(self.settings.RETRIEVAL_CANDIDATE_K, effective_top_k)

        # 1. Conservative query normalization, context resolution & length validation
        try:
            proc_sig = inspect.signature(self.query_processor.process)
            if "conversation_history" in proc_sig.parameters:
                processed_query = self.query_processor.process(
                    req.question,
                    conversation_history=req.conversation_history,
                )
            else:
                processed_query = self.query_processor.process(req.question)
        except QueryValidationError as exc:
            return RetrievalResponse(
                request_id=request_id,
                status="invalid_query",
                verified_grade=req.verified_selected_grade,
                similarity_threshold=effective_min_score,
                total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                warnings=[exc.message],
                error_code=exc.code,
            )

        # 2. Authoritative registry verification (fail closed if registry unavailable)
        try:
            authoritative_versions, authoritative_tiers = self._check_registry_versions_and_tiers(
                grade_id
            )
        except (DocumentRegistryError, Exception) as exc:
            return RetrievalResponse(
                request_id=request_id,
                status="registry_unavailable",
                verified_grade=req.verified_selected_grade,
                normalized_question=processed_query.normalized_question,
                similarity_threshold=effective_min_score,
                total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                warnings=[_sanitize_error_message(exc)],
                error_code=getattr(exc, "code", "REGISTRY_UNAVAILABLE"),
            )

        # 3. Verify target Qdrant grade collection health before checking empty-KB / calling Gemini
        try:
            vector_store, owns_store = self._get_vector_store()
        except VectorStoreError as exc:
            return RetrievalResponse(
                request_id=request_id,
                status="retrieval_error",
                verified_grade=req.verified_selected_grade,
                normalized_question=processed_query.normalized_question,
                similarity_threshold=effective_min_score,
                total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                warnings=[exc.message],
                error_code=exc.code,
            )

        try:
            try:
                vector_store._require_compatible_collection(grade_id)
            except (VectorStoreError, CollectionValidationError, Exception) as exc:
                return RetrievalResponse(
                    request_id=request_id,
                    status="retrieval_error",
                    verified_grade=req.verified_selected_grade,
                    normalized_question=processed_query.normalized_question,
                    similarity_threshold=effective_min_score,
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=[_sanitize_error_message(exc)],
                    error_code=getattr(exc, "code", "VECTOR_STORE_UNAVAILABLE"),
                )

            # 4. Empty selected-grade knowledge base -> abstain without calling Gemini API
            if not authoritative_versions:
                empty_msg = (
                    f"No trusted active production curriculum documents exist for Grade {req.verified_selected_grade}."
                    if not self.settings.allow_non_production_datasets_effective
                    else f"No trusted active curriculum documents exist for Grade {req.verified_selected_grade}."
                )
                return RetrievalResponse(
                    request_id=request_id,
                    status="knowledge_base_empty",
                    verified_grade=req.verified_selected_grade,
                    normalized_question=processed_query.normalized_question,
                    similarity_threshold=effective_min_score,
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=[empty_msg],
                )

            # 4b. Topicless follow-up without any reliable topic in memory -> request clarification (zero embedding/LLM calls)
            if processed_query.clarification_required:
                return RetrievalResponse(
                    request_id=request_id,
                    status="insufficient_context",
                    verified_grade=req.verified_selected_grade,
                    normalized_question=processed_query.normalized_question,
                    context="",
                    citations=[],
                    retrieved_chunks=[],
                    candidate_count=0,
                    accepted_chunk_count=0,
                    rejected_chunk_count=0,
                    similarity_threshold=effective_min_score,
                    context_token_estimate=0,
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=[
                        "Follow-up request had no reliable educational topic in prior conversation history."
                    ],
                    error_code="FOLLOW_UP_NEEDS_TOPIC",
                    clarification_message=processed_query.clarification_message,
                )

            # 5. Query embedding (RETRIEVAL_QUERY via GeminiEmbeddingProvider)
            embed_started = time.perf_counter()
            try:
                embed_timeout: float | None = None
                if deadline_monotonic is not None:
                    remaining_budget = deadline_monotonic - time.monotonic()
                    if remaining_budget <= 0:
                        return RetrievalResponse(
                            request_id=request_id,
                            status="embedding_error",
                            verified_grade=req.verified_selected_grade,
                            normalized_question=processed_query.normalized_question,
                            similarity_threshold=effective_min_score,
                            total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                            warnings=["Request deadline expired before query embedding."],
                            error_code="REQUEST_TIMEOUT",
                        )
                    embed_timeout = min(
                        self.settings.AI_TUTOR_EMBEDDING_TIMEOUT_SECONDS,
                        max(0.05, remaining_budget),
                    )
                embedder = self._get_embedder()
                if (
                    embedder.provider_name != self.settings.EMBEDDING_PROVIDER
                    or embedder.model_name != self.settings.GEMINI_EMBEDDING_MODEL
                    or embedder.dimension != self.settings.EMBEDDING_DIMENSION
                ):
                    raise EmbeddingError(
                        code="INCOMPATIBLE_EMBEDDING_PROVIDER",
                        message="Configured embedding provider/model/dimension mismatch.",
                    )
                embed_query_text = (
                    processed_query.retrieval_query
                    or processed_query.normalized_question
                )
                embed_sig = inspect.signature(embedder.embed_query)
                if embed_timeout is not None and "timeout_seconds" in embed_sig.parameters:
                    raw_query_vec = embedder.embed_query(
                        embed_query_text,
                        timeout_seconds=embed_timeout,
                    )
                else:
                    raw_query_vec = embedder.embed_query(embed_query_text)
                query_vector = self._validate_query_vector(raw_query_vec)
            except EmbeddingError as exc:
                embed_ms = round((time.perf_counter() - embed_started) * 1000, 2)
                return RetrievalResponse(
                    request_id=request_id,
                    status="embedding_error",
                    verified_grade=req.verified_selected_grade,
                    normalized_question=processed_query.normalized_question,
                    similarity_threshold=effective_min_score,
                    embedding_latency_ms=embed_ms,
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=[_sanitize_error_message(exc)],
                    error_code=exc.code,
                )
            except Exception as exc:
                embed_ms = round((time.perf_counter() - embed_started) * 1000, 2)
                return RetrievalResponse(
                    request_id=request_id,
                    status="embedding_error",
                    verified_grade=req.verified_selected_grade,
                    normalized_question=processed_query.normalized_question,
                    similarity_threshold=effective_min_score,
                    embedding_latency_ms=embed_ms,
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=[f"Query embedding failed: {type(exc).__name__}"],
                    error_code="EMBEDDING_UNEXPECTED_ERROR",
                )
            embed_latency_ms = round((time.perf_counter() - embed_started) * 1000, 2)

            # 6. Grade-isolated vector search with authoritative active-version filtering
            search_started = time.perf_counter()
            try:
                search_kwargs: dict[str, Any] = {
                    "grade": grade_id,
                    "query_vector": query_vector,
                    "limit": candidate_k,
                    "subject": req.subject,
                    "chapter": req.chapter,
                    "lesson": req.lesson,
                    "topic": req.topic,
                    "score_threshold": None,
                    "active_only": True,
                    "authoritative_versions": authoritative_versions,
                }
                search_sig = inspect.signature(vector_store.search)
                if "allowed_dataset_tiers" in search_sig.parameters:
                    search_kwargs["allowed_dataset_tiers"] = self.settings.allowed_dataset_tiers()
                if "authoritative_dataset_tiers" in search_sig.parameters and authoritative_tiers is not None:
                    search_kwargs["authoritative_dataset_tiers"] = authoritative_tiers
                search_result = vector_store.search(**search_kwargs)
            except (VectorStoreError, GradeIsolationError, CollectionValidationError, Exception) as exc:
                search_ms = round((time.perf_counter() - search_started) * 1000, 2)
                return RetrievalResponse(
                    request_id=request_id,
                    status="retrieval_error",
                    verified_grade=req.verified_selected_grade,
                    normalized_question=processed_query.normalized_question,
                    similarity_threshold=effective_min_score,
                    embedding_latency_ms=embed_latency_ms,
                    search_latency_ms=search_ms,
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=[_sanitize_error_message(exc)],
                    error_code=getattr(exc, "code", "QDRANT_SEARCH_FAILED"),
                )
            search_latency_ms = round((time.perf_counter() - search_started) * 1000, 2)

            # 7. Relevance filtering, hybrid semantic+keyword reranking & deduplication
            filter_result = self.relevance_filter.filter_and_rank(
                search_result.hits,
                min_score=effective_min_score,
                top_k=effective_top_k,
                query_text=processed_query.normalized_question,
            )

            # 8. Budgeted context construction & 1-to-1 citation building
            context_result = self.context_builder.build(
                filter_result.accepted_hits,
                max_context_tokens=self.settings.RETRIEVAL_MAX_CONTEXT_TOKENS,
            )
            citations = build_citations(context_result.accepted_chunks)
            verify_citations_match_context(context_result, citations)

            accepted_count = len(context_result.accepted_chunks)
            candidate_count = filter_result.total_candidates
            rejected_count = candidate_count - accepted_count
            total_latency_ms = round((time.perf_counter() - started) * 1000, 2)

            warnings = [*processed_query.warnings, *context_result.warnings]
            if accepted_count > 0 and processed_query.arithmetic_operations:
                ops_supported, missing_ops = chunks_support_arithmetic_operations(
                    context_result.accepted_chunks,
                    processed_query.arithmetic_operations,
                )
                if not ops_supported:
                    warnings.append(
                        "Retrieved curriculum excerpts do not support the requested arithmetic "
                        f"operation(s): {', '.join(missing_ops)}."
                    )
                    return RetrievalResponse(
                        request_id=request_id,
                        status="insufficient_context",
                        verified_grade=req.verified_selected_grade,
                        normalized_question=processed_query.normalized_question,
                        context="",
                        citations=[],
                        retrieved_chunks=[],
                        candidate_count=candidate_count,
                        accepted_chunk_count=0,
                        rejected_chunk_count=candidate_count,
                        similarity_threshold=effective_min_score,
                        context_token_estimate=0,
                        embedding_latency_ms=embed_latency_ms,
                        search_latency_ms=search_latency_ms,
                        total_latency_ms=total_latency_ms,
                        warnings=warnings,
                    )
            if accepted_count == 0:
                return RetrievalResponse(
                    request_id=request_id,
                    status="insufficient_context",
                    verified_grade=req.verified_selected_grade,
                    normalized_question=processed_query.normalized_question,
                    context="",
                    citations=[],
                    retrieved_chunks=[],
                    candidate_count=candidate_count,
                    accepted_chunk_count=0,
                    rejected_chunk_count=rejected_count,
                    similarity_threshold=effective_min_score,
                    context_token_estimate=0,
                    embedding_latency_ms=embed_latency_ms,
                    search_latency_ms=search_latency_ms,
                    total_latency_ms=total_latency_ms,
                    warnings=warnings,
                )

            return RetrievalResponse(
                request_id=request_id,
                status="success",
                verified_grade=req.verified_selected_grade,
                normalized_question=processed_query.normalized_question,
                context=context_result.context_text,
                citations=citations,
                retrieved_chunks=context_result.accepted_chunks,
                candidate_count=candidate_count,
                accepted_chunk_count=accepted_count,
                rejected_chunk_count=rejected_count,
                similarity_threshold=effective_min_score,
                context_token_estimate=context_result.context_token_estimate,
                embedding_latency_ms=embed_latency_ms,
                search_latency_ms=search_latency_ms,
                total_latency_ms=total_latency_ms,
                warnings=warnings,
            )
        finally:
            if owns_store:
                vector_store.close()
