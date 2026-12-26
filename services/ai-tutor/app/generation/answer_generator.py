
"""Curriculum-grounded single-turn answer generation pipeline orchestrating retrieval and LLM validation."""

import inspect
import re
import threading
import time
from typing import Any
import uuid

from pydantic import ValidationError

from app.config import Settings, get_settings
from app.diagrams.svg_engine import render_diagram_for_question
from app.generation.answer_validator import AnswerValidator
from app.generation.grounding_validator import (
    GroundingValidator,
    _safe_eval_arith_with_status,
)
from app.generation.prompt_builder import PromptBuilder
from app.llm.base import (
    LLMAuthenticationError,
    LLMBlockedError,
    LLMConfigurationError,
    LLMError,
    LLMInvalidOutputError,
    LLMProvider,
    LLMTimeoutError,
    sanitize_upstream_error,
)
from app.llm.provider_factory import create_llm_provider
from app.llm.token_budget import fit_prompt_within_budget
from app.rag.citation_builder import build_citations
from app.rag.context_builder import ContextBuilder
from app.rag.math_query_expansion import expand_arithmetic_retrieval_query
from app.rag.retriever import GradeIsolatedRetriever, RetrievalValidationError
from app.schemas.generation import BuiltPrompt, GenerationRequest, GenerationResponse, TutorDiagram
from app.schemas.retrieval import RetrievalRequest, RetrievalResponse, RetrievedChunkRecord, SourceCitation
from app.schemas.vectors import VectorRecordMetadata, VectorSearchHit


def _chunks_to_hits(chunks: list[RetrievedChunkRecord]) -> list[VectorSearchHit]:
    """Re-wrap accepted chunk records as VectorSearchHit objects for deterministic context trimming."""
    return [
        VectorSearchHit(
            point_id=c.chunk_id,
            score=c.similarity_score,
            metadata=VectorRecordMetadata(
                document_id=c.document_id,
                document_title=c.document_title,
                grade=f"grade{c.grade}",  # type: ignore[arg-type]
                subject=c.subject,
                chapter=c.chapter,
                lesson=c.lesson,
                topic=c.topic,
                page_number=c.page_number,
                page_range=c.page_range,
                lesson_number=c.lesson_number,
                chunk_id=c.chunk_id,
                chunk_index=c.chunk_index,
                content_hash=c.content_hash,
                token_count=c.token_count,
                text=c.text,
                embedding_provider=c.embedding_provider,
                embedding_model=c.embedding_model,
                embedding_dimension=c.embedding_dimension,
                indexed_at="1970-01-01T00:00:00+00:00",
                document_version=c.document_version,
                is_active=True,
            ),
        )
        for c in chunks
    ]


def _deterministic_supported_arithmetic_answer(question: str) -> str | None:
    """Solve a simple numeric expression only after arithmetic intent is recognized.

    Callers must additionally require successful, grade-isolated retrieval. The
    retrieved operation evidence is what authorizes this calculation path.
    """
    expanded=expand_arithmetic_retrieval_query(question)
    expression=expanded.extracted_expression
    if not expanded.expanded or not expression or len(expanded.operations)!=1:
        return None
    safe_expression=expression
    for pattern,replacement in (
        (r"\bmultiplied\s+by\b|\btimes\b","*"),
        (r"\bdivided\s+by\b","/"),
        (r"\bplus\b","+"),
        (r"\bminus\b","-"),
    ):
        safe_expression=re.sub(pattern,replacement,safe_expression,flags=re.IGNORECASE)
    if re.search(r"[A-Za-z]",safe_expression):
        return None
    value,status=_safe_eval_arith_with_status(safe_expression)
    if status!="ok" or value is None:
        return None
    display = safe_expression.replace("*", "\u00d7").replace("/", "\u00f7")
    result=str(value.numerator) if value.denominator==1 else f"{value.numerator}/{value.denominator}"
    operation=expanded.operations[0]
    method={
        "addition":"Addition uses place value and regrouping when needed.",
        "subtraction":"Subtraction uses place value and regrouping when needed.",
        "multiplication":"Multiplication can be understood as equal groups and repeated addition.",
        "division":"Division can be understood as sharing equally or making equal groups.",
    }[operation]
    return f"{display} = {result}. {method}"


class CurriculumAnswerGenerator:
    """
    Phase 6 single-turn grounded generation orchestrator:
    GenerationRequest -> GradeIsolatedRetriever -> Retrieval status gating ->
    PromptBuilder + TokenBudget -> LLMProvider -> AnswerValidator + GroundingValidator
    -> bounded corrective retry (max 1) -> GenerationResponse.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        retriever: GradeIsolatedRetriever | None = None,
        llm_provider: LLMProvider | None = None,
        prompt_builder: PromptBuilder | None = None,
        context_builder: ContextBuilder | None = None,
        answer_validator: AnswerValidator | None = None,
        grounding_validator: GroundingValidator | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.retriever = retriever or GradeIsolatedRetriever(settings=self.settings)
        self._llm_provider = llm_provider
        self.prompt_builder = prompt_builder or PromptBuilder()
        self.context_builder = context_builder or ContextBuilder(settings=self.settings)
        self.answer_validator = answer_validator or AnswerValidator(settings=self.settings)
        self.grounding_validator = grounding_validator or GroundingValidator()
        self._use_response_cache = retriever is None and llm_provider is None
        self._response_cache: dict[tuple[int, str, str, str, str], tuple[float, GenerationResponse]] = {}
        self._response_cache_lock = threading.Lock()

    def _get_llm_provider(self) -> LLMProvider:
        if self._llm_provider is not None:
            return self._llm_provider
        self._llm_provider = create_llm_provider(self.settings)
        return self._llm_provider

    def _deterministic_retrieval_fallback(
        self,
        *,
        retrieval: RetrievalResponse,
        started: float,
    ) -> GenerationResponse:
        """
        Map all non-success retrieval outcomes to safe application-controlled messages (zero LLM calls).

        Reconciles Phase 5 retrieval statuses into GenerationResponse:
        - invalid_query -> status="invalid_query"
        - knowledge_base_empty -> status="knowledge_base_empty"
        - insufficient_context -> status="insufficient_context"
        - registry_unavailable -> status="retrieval_error" (error_code="REGISTRY_UNAVAILABLE")
        - embedding_error -> status="retrieval_error" (error_code="EMBEDDING_UNAVAILABLE" / retrieval.error_code)
        - retrieval_error -> status="retrieval_error" (error_code="VECTOR_STORE_UNAVAILABLE" / retrieval.error_code)
        Student-facing answers never expose internal exception messages.
        """
        total_ms = round((time.perf_counter() - started) * 1000, 2)
        if retrieval.status == "knowledge_base_empty":
            return GenerationResponse(
                request_id=retrieval.request_id,
                status="knowledge_base_empty",
                verified_grade=retrieval.verified_grade,
                answer=(
                    f"No curriculum documents have been added yet for Grade {retrieval.verified_grade}. "
                    "Please check back once your grade curriculum materials are loaded."
                ),
                citations=[],
                retrieval_status=retrieval.status,
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=total_ms,
                warnings=list(retrieval.warnings),
            )
        if retrieval.status == "insufficient_context":
            clarification = getattr(retrieval, "clarification_message", None)
            default_insufficient = (
                f"I could not find enough relevant information in the Grade {retrieval.verified_grade} "
                "curriculum materials to answer this question accurately."
            )
            return GenerationResponse(
                request_id=retrieval.request_id,
                status="insufficient_context",
                verified_grade=retrieval.verified_grade,
                answer=clarification or default_insufficient,
                citations=[],
                retrieval_status=retrieval.status,
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=total_ms,
                warnings=list(retrieval.warnings),
                error_code=retrieval.error_code,
            )
        if retrieval.status == "invalid_query":
            return GenerationResponse(
                request_id=retrieval.request_id,
                status="invalid_query",
                verified_grade=retrieval.verified_grade,
                answer="Your question could not be processed. Please rephrase with a clear question.",
                citations=[],
                retrieval_status=retrieval.status,
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=total_ms,
                warnings=[
                    "Query rejected prior to retrieval due to invalid or policy-restricted input."
                ],
                error_code=retrieval.error_code or "INVALID_QUERY",
            )
        if retrieval.status == "registry_unavailable":
            return GenerationResponse(
                request_id=retrieval.request_id,
                status="retrieval_error",
                verified_grade=retrieval.verified_grade,
                answer="The curriculum registry is temporarily unavailable. Please try again later.",
                citations=[],
                retrieval_status=retrieval.status,
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=total_ms,
                warnings=["Document registry is temporarily unavailable."],
                error_code=retrieval.error_code or "REGISTRY_UNAVAILABLE",
            )
        if retrieval.status == "embedding_error":
            if retrieval.error_code in ("REQUEST_TIMEOUT", "EMBEDDING_TIMEOUT"):
                return GenerationResponse(
                    request_id=retrieval.request_id,
                    status="request_timeout",
                    verified_grade=retrieval.verified_grade,
                    answer="The curriculum tutor request timed out. Please try again shortly.",
                    citations=[],
                    retrieval_status=retrieval.status,
                    retrieval_latency_ms=retrieval.total_latency_ms,
                    total_latency_ms=total_ms,
                    warnings=["Request deadline expired during curriculum query embedding."],
                    error_code=retrieval.error_code or "REQUEST_TIMEOUT",
                )
            return GenerationResponse(
                request_id=retrieval.request_id,
                status="retrieval_error",
                verified_grade=retrieval.verified_grade,
                answer="The curriculum search embedding service is temporarily unavailable. Please try again later.",
                citations=[],
                retrieval_status=retrieval.status,
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=total_ms,
                warnings=["Embedding service encountered an error during query encoding."],
                error_code=retrieval.error_code or "EMBEDDING_UNAVAILABLE",
            )
        # retrieval_error (Qdrant vector store unavailable / incompatible)
        return GenerationResponse(
            request_id=retrieval.request_id,
            status="retrieval_error",
            verified_grade=retrieval.verified_grade,
            answer="The curriculum vector search store is temporarily unavailable. Please try again later.",
            citations=[],
            retrieval_status=retrieval.status,
            retrieval_latency_ms=retrieval.total_latency_ms,
            total_latency_ms=total_ms,
            warnings=["Vector store search encountered a temporary error."],
            error_code=retrieval.error_code or "VECTOR_STORE_UNAVAILABLE",
        )

    def generate(
        self,
        raw_request: GenerationRequest | dict[str, Any],
        *,
        deadline_monotonic: float | None = None,
    ) -> GenerationResponse:
        """Execute end-to-end grounded generation without bypassing retrieval."""
        started = time.perf_counter()

        def _remaining_seconds() -> float | None:
            if deadline_monotonic is None:
                return None
            return deadline_monotonic - time.monotonic()

        if isinstance(raw_request, GenerationRequest):
            req = raw_request
        else:
            try:
                req = GenerationRequest.model_validate(raw_request)
            except ValidationError as exc:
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
                return GenerationResponse(
                    request_id=req_id,
                    status="invalid_query",
                    verified_grade=raw_grade,
                    answer="Invalid request parameters.",
                    citations=[],
                    retrieval_status="invalid_query",
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    warnings=["Generation request validation failed."],
                    error_code="INVALID_GENERATION_REQUEST",
                )

        request_id = req.request_id or str(uuid.uuid4())
        cache_key = (
            req.verified_selected_grade,
            (req.subject or "").lower(),
            (req.lesson or "").lower(),
            (req.topic or "").lower(),
            " ".join(req.question.strip().lower().split()),
        )
        if self._use_response_cache and not req.conversation_history:
            now = time.monotonic()
            with self._response_cache_lock:
                cached = self._response_cache.get(cache_key)
                if cached is not None and (now - cached[0]) < 300.0:
                    return cached[1].model_copy(
                        update={
                            "request_id": request_id,
                            "total_latency_ms": round((time.perf_counter() - started) * 1000, 2),
                        }
                    )

        retrieval_req = RetrievalRequest(
            request_id=request_id,
            question=req.question,
            verified_selected_grade=req.verified_selected_grade,
            subject=req.subject,
            chapter=req.chapter,
            lesson=req.lesson,
            topic=req.topic,
            conversation_history=req.conversation_history,
        )

        # 1. Always execute authoritative GradeIsolatedRetriever first
        retrieve_sig = inspect.signature(self.retriever.retrieve)
        if deadline_monotonic is not None and "deadline_monotonic" in retrieve_sig.parameters:
            retrieval = self.retriever.retrieve(
                retrieval_req,
                deadline_monotonic=deadline_monotonic,
            )
        else:
            retrieval = self.retriever.retrieve(retrieval_req)
        if retrieval.status != "success" or not retrieval.retrieved_chunks or not retrieval.citations:
            return self._deterministic_retrieval_fallback(retrieval=retrieval, started=started)

        # 2. Obtain strictly configured LLM provider (never auto-switches between Gemini and Groq)
        try:
            provider = self._get_llm_provider()
        except LLMConfigurationError as exc:
            return GenerationResponse(
                request_id=request_id,
                status="provider_not_configured",
                verified_grade=req.verified_selected_grade,
                answer="AI answer generation is currently unavailable due to provider configuration.",
                citations=[],
                retrieval_status=retrieval.status,
                provider=self.settings.LLM_PROVIDER,
                model=(
                    self.settings.GEMINI_LLM_MODEL
                    if self.settings.LLM_PROVIDER == "gemini"
                    else self.settings.GROQ_LLM_MODEL
                ),
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                warnings=[exc.message],
                error_code=exc.code,
            )

        # 3. Provider-specific token budget fit (drops lower-priority complete chunks; aligns citations)
        def _make_subset_builder(feedback: str | None = None):
            def _build_for_subset(subset: list[RetrievedChunkRecord]):
                ctx_res = self.context_builder.build(
                    _chunks_to_hits(subset),
                    max_context_tokens=self.settings.RETRIEVAL_MAX_CONTEXT_TOKENS,
                )
                aligned_cits = build_citations(ctx_res.accepted_chunks)
                built = self.prompt_builder.build(
                    request=req,
                    retrieval=retrieval,
                    chunks=ctx_res.accepted_chunks,
                    context_text=ctx_res.context_text,
                    corrective_feedback=feedback,
                )
                return built, aligned_cits

            return _build_for_subset

        rem_budget = _remaining_seconds()
        if rem_budget is not None and rem_budget <= 0.2:
            return GenerationResponse(
                request_id=request_id,
                status="request_timeout",
                verified_grade=req.verified_selected_grade,
                answer="The tutor request timed out before answer generation started. Please try again.",
                citations=[],
                retrieval_status=retrieval.status,
                provider=provider.provider_name,
                model=provider.model_name,
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                warnings=["Request deadline expired before token budgeting."],
                error_code="REQUEST_TIMEOUT",
            )

        try:
            budget_timeout = (
                min(self.settings.AI_TUTOR_GENERATION_TIMEOUT_SECONDS, max(0.05, rem_budget))
                if rem_budget is not None
                else None
            )
            built_prompt, kept_chunks, kept_citations, budget_res = fit_prompt_within_budget(
                provider=provider,
                settings=self.settings,
                chunks=retrieval.retrieved_chunks,
                build_for_chunks=_make_subset_builder(),
                timeout_seconds=budget_timeout,
            )
        except LLMTimeoutError as exc:
            return GenerationResponse(
                request_id=request_id,
                status="request_timeout",
                verified_grade=req.verified_selected_grade,
                answer="The tutor request timed out while preparing curriculum context. Please try again.",
                citations=[],
                retrieval_status=retrieval.status,
                provider=provider.provider_name,
                model=provider.model_name,
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                warnings=[exc.message],
                error_code=exc.code or "LLM_TIMEOUT",
            )
        except LLMError as exc:
            return GenerationResponse(
                request_id=request_id,
                status="generation_error",
                verified_grade=req.verified_selected_grade,
                answer="Unable to calculate generation token budget safely. Please try again.",
                citations=[],
                retrieval_status=retrieval.status,
                provider=provider.provider_name,
                model=provider.model_name,
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                warnings=[exc.message],
                error_code=exc.code,
            )

        if built_prompt is None or not kept_chunks:
            return GenerationResponse(
                request_id=request_id,
                status="insufficient_context",
                verified_grade=req.verified_selected_grade,
                answer=(
                    "Retrieved curriculum excerpts could not fit cleanly within the model input budget "
                    "without truncating content safely."
                ),
                citations=[],
                retrieval_status=retrieval.status,
                provider=provider.provider_name,
                model=provider.model_name,
                token_count_source=budget_res.token_count_source,
                retrieval_latency_ms=retrieval.total_latency_ms,
                total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                warnings=budget_res.warnings,
                error_code="INPUT_BUDGET_EXCEEDED",
            )

        warnings: list[str] = [*retrieval.warnings, *budget_res.warnings]
        max_corrective = self.settings.LLM_MAX_CORRECTIVE_ATTEMPTS
        corrective_attempts = 0
        network_retries = 0
        api_attempts = 0
        total_gen_ms = 0.0
        total_val_ms = 0.0
        total_in_tokens = budget_res.estimated_input_tokens
        total_out_tokens = 0
        token_source = budget_res.token_count_source
        active_prompt = built_prompt
        last_failure_status: str = "invalid_model_output"
        last_failure_code: str = "INVALID_MODEL_OUTPUT"

        def _prepare_corrective_prompt(feedback_text: str) -> BuiltPrompt | None:
            nonlocal kept_chunks, kept_citations
            rem_corr = _remaining_seconds()
            corr_timeout = (
                min(self.settings.AI_TUTOR_GENERATION_TIMEOUT_SECONDS, max(0.05, rem_corr))
                if rem_corr is not None
                else None
            )
            c_prompt, c_chunks, c_cits, c_budget = fit_prompt_within_budget(
                provider=provider,
                settings=self.settings,
                chunks=kept_chunks,
                build_for_chunks=_make_subset_builder(feedback_text[:600]),
                timeout_seconds=corr_timeout,
            )
            if c_prompt is None or not c_chunks:
                warnings.extend(c_budget.warnings)
                return None
            kept_chunks = c_chunks
            kept_citations = c_cits
            return c_prompt

        for attempt_idx in range(max_corrective + 1):
            rem_for_call = _remaining_seconds()
            if rem_for_call is not None and rem_for_call <= 0.2:
                return GenerationResponse(
                    request_id=request_id,
                    status="request_timeout",
                    verified_grade=req.verified_selected_grade,
                    answer="The tutor request timed out while generating an answer. Please try again.",
                    citations=[],
                    retrieval_status=retrieval.status,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    input_tokens=total_in_tokens,
                    output_tokens=total_out_tokens,
                    token_count_source=token_source,
                    retrieval_latency_ms=retrieval.total_latency_ms,
                    generation_latency_ms=round(total_gen_ms, 2),
                    validation_latency_ms=round(total_val_ms, 2),
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    api_attempts=api_attempts,
                    network_retries=network_retries,
                    corrective_attempts=corrective_attempts,
                    warnings=[*warnings, "Request deadline expired prior to model invocation."],
                    error_code="REQUEST_TIMEOUT",
                )
            effective_gen_timeout = (
                min(self.settings.AI_TUTOR_GENERATION_TIMEOUT_SECONDS, max(0.05, rem_for_call))
                if rem_for_call is not None
                else self.settings.LLM_TIMEOUT_SECONDS
            )
            gen_kwargs: dict[str, Any] = {
                "system_instruction": active_prompt.system_instruction,
                "user_message": active_prompt.user_message,
                "temperature": self.settings.LLM_TEMPERATURE,
                "max_output_tokens": self.settings.LLM_MAX_OUTPUT_TOKENS,
                "timeout_seconds": effective_gen_timeout,
            }
            if rem_for_call is not None and "max_retries" in inspect.signature(provider.generate_structured).parameters:
                gen_kwargs["max_retries"] = 1 if rem_for_call >= 4.0 else 0
            try:
                llm_res = provider.generate_structured(**gen_kwargs)
            except LLMTimeoutError as exc:
                api_attempts += 1 + exc.retry_count
                network_retries += exc.retry_count
                return GenerationResponse(
                    request_id=request_id,
                    status="request_timeout",
                    verified_grade=req.verified_selected_grade,
                    answer="The tutor request timed out while waiting for the AI model. Please try again.",
                    citations=[],
                    retrieval_status=retrieval.status,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    input_tokens=total_in_tokens,
                    output_tokens=total_out_tokens,
                    token_count_source=token_source,
                    retrieval_latency_ms=retrieval.total_latency_ms,
                    generation_latency_ms=round(total_gen_ms, 2),
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    api_attempts=api_attempts,
                    network_retries=network_retries,
                    corrective_attempts=corrective_attempts,
                    warnings=[*warnings, exc.message],
                    error_code=exc.code or "LLM_TIMEOUT",
                )
            except LLMAuthenticationError as exc:
                api_attempts += 1 + exc.retry_count
                network_retries += exc.retry_count
                return GenerationResponse(
                    request_id=request_id,
                    status="generation_error",
                    verified_grade=req.verified_selected_grade,
                    answer="Generation service authentication failed.",
                    citations=[],
                    retrieval_status=retrieval.status,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    input_tokens=total_in_tokens,
                    token_count_source=token_source,
                    retrieval_latency_ms=retrieval.total_latency_ms,
                    generation_latency_ms=round(total_gen_ms, 2),
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    api_attempts=api_attempts,
                    network_retries=network_retries,
                    corrective_attempts=corrective_attempts,
                    warnings=[*warnings, exc.message],
                    error_code=exc.code,
                )
            except LLMBlockedError as exc:
                api_attempts += 1 + exc.retry_count
                network_retries += exc.retry_count
                return GenerationResponse(
                    request_id=request_id,
                    status="safety_refusal",
                    verified_grade=req.verified_selected_grade,
                    answer="I cannot answer this request under educational safety guidelines.",
                    citations=[],
                    retrieval_status=retrieval.status,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    input_tokens=total_in_tokens,
                    token_count_source=token_source,
                    retrieval_latency_ms=retrieval.total_latency_ms,
                    generation_latency_ms=round(total_gen_ms, 2),
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    api_attempts=api_attempts,
                    network_retries=network_retries,
                    corrective_attempts=corrective_attempts,
                    warnings=[*warnings, exc.message],
                    error_code=exc.code,
                )
            except LLMInvalidOutputError as exc:
                api_attempts += 1 + exc.retry_count
                network_retries += exc.retry_count
                last_failure_status = "invalid_model_output"
                last_failure_code = exc.code
                warnings.append(exc.message)
                if attempt_idx < max_corrective:
                    rem_after_invalid = _remaining_seconds()
                    if rem_after_invalid is None or rem_after_invalid >= 3.0:
                        allowed_ids_str = ", ".join(c.citation_id for c in kept_chunks)
                        next_prompt = _prepare_corrective_prompt(
                            "Your previous output was malformed JSON. Output valid JSON matching "
                            '{"status":"answered|insufficient_context|refused","answer":"...","citation_ids":[...]} '
                            f"using only allowed citation IDs: {allowed_ids_str}."
                        )
                        if next_prompt is not None:
                            corrective_attempts += 1
                            active_prompt = next_prompt
                            continue
                return GenerationResponse(
                    request_id=request_id,
                    status="invalid_model_output",
                    verified_grade=req.verified_selected_grade,
                    answer="The tutor could not produce a properly formatted curriculum response.",
                    citations=[],
                    retrieval_status=retrieval.status,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    input_tokens=total_in_tokens,
                    token_count_source=token_source,
                    retrieval_latency_ms=retrieval.total_latency_ms,
                    generation_latency_ms=round(total_gen_ms, 2),
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    api_attempts=api_attempts,
                    network_retries=network_retries,
                    corrective_attempts=corrective_attempts,
                    warnings=warnings,
                    error_code=last_failure_code,
                )
            except LLMError as exc:
                api_attempts += 1 + exc.retry_count
                network_retries += exc.retry_count
                return GenerationResponse(
                    request_id=request_id,
                    status="generation_error",
                    verified_grade=req.verified_selected_grade,
                    answer="AI answer generation encountered a temporary error. Please try again.",
                    citations=[],
                    retrieval_status=retrieval.status,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    input_tokens=total_in_tokens,
                    token_count_source=token_source,
                    retrieval_latency_ms=retrieval.total_latency_ms,
                    generation_latency_ms=round(total_gen_ms, 2),
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    api_attempts=api_attempts,
                    network_retries=network_retries,
                    corrective_attempts=corrective_attempts,
                    warnings=[*warnings, exc.message],
                    error_code=exc.code,
                )

            api_attempts += 1 + llm_res.retry_count
            network_retries += llm_res.retry_count
            total_gen_ms += llm_res.provider_latency_ms
            if llm_res.usage.input_tokens is not None:
                total_in_tokens = llm_res.usage.input_tokens
            if llm_res.usage.output_tokens is not None:
                total_out_tokens += llm_res.usage.output_tokens
            token_source = llm_res.token_count_source

            # 4. Run deterministic AnswerValidator + GroundingValidator
            val_started = time.perf_counter()
            answer_val, resolved_citations = self.answer_validator.validate(
                parsed=llm_res.parsed,
                allowed_citations=kept_citations,
            )
            grounding_val = self.grounding_validator.validate(
                question=retrieval.normalized_question,
                validation=answer_val,
                active_chunks=kept_chunks,
            )
            total_val_ms += round((time.perf_counter() - val_started) * 1000, 2)

            if answer_val.valid and grounding_val.grounded:
                warnings.extend(grounding_val.warnings)
                if answer_val.normalized_status == "insufficient_context":
                    arithmetic_answer = _deterministic_supported_arithmetic_answer(req.question)
                    if arithmetic_answer is not None and kept_citations:
                        return GenerationResponse(
                            request_id=request_id,
                            status="success",
                            verified_grade=req.verified_selected_grade,
                            answer=arithmetic_answer,
                            citations=kept_citations,
                            retrieval_status=retrieval.status,
                            provider=provider.provider_name,
                            model=provider.model_name,
                            input_tokens=total_in_tokens,
                            output_tokens=total_out_tokens,
                            token_count_source=token_source,
                            retrieval_latency_ms=retrieval.total_latency_ms,
                            generation_latency_ms=round(total_gen_ms, 2),
                            validation_latency_ms=round(total_val_ms, 2),
                            total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                            api_attempts=api_attempts,
                            network_retries=network_retries,
                            corrective_attempts=corrective_attempts,
                            warnings=[
                                *warnings,
                                "Applied bounded arithmetic after Grade-isolated curriculum evidence confirmed the operation.",
                            ],
                        )
                    return GenerationResponse(
                        request_id=request_id,
                        status="insufficient_context",
                        verified_grade=req.verified_selected_grade,
                        answer=answer_val.normalized_answer,
                        citations=[],
                        retrieval_status=retrieval.status,
                        provider=provider.provider_name,
                        model=provider.model_name,
                        input_tokens=total_in_tokens,
                        output_tokens=total_out_tokens,
                        token_count_source=token_source,
                        retrieval_latency_ms=retrieval.total_latency_ms,
                        generation_latency_ms=round(total_gen_ms, 2),
                        validation_latency_ms=round(total_val_ms, 2),
                        total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                        api_attempts=api_attempts,
                        network_retries=network_retries,
                        corrective_attempts=corrective_attempts,
                        warnings=warnings,
                    )
                if answer_val.normalized_status == "refused":
                    return GenerationResponse(
                        request_id=request_id,
                        status="safety_refusal",
                        verified_grade=req.verified_selected_grade,
                        answer=answer_val.normalized_answer,
                        citations=[],
                        retrieval_status=retrieval.status,
                        provider=provider.provider_name,
                        model=provider.model_name,
                        input_tokens=total_in_tokens,
                        output_tokens=total_out_tokens,
                        token_count_source=token_source,
                        retrieval_latency_ms=retrieval.total_latency_ms,
                        generation_latency_ms=round(total_gen_ms, 2),
                        validation_latency_ms=round(total_val_ms, 2),
                        total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                        api_attempts=api_attempts,
                        network_retries=network_retries,
                        corrective_attempts=corrective_attempts,
                        warnings=warnings,
                        error_code="SAFETY_REFUSAL",
                    )

                diagram_spec = render_diagram_for_question(req.question, answer_val.normalized_answer)
                diagram_payload = (
                    TutorDiagram(
                        kind=diagram_spec.kind,
                        title=diagram_spec.title,
                        svg=diagram_spec.svg,
                        caption=diagram_spec.caption,
                    )
                    if diagram_spec is not None
                    else None
                )

                final_response = GenerationResponse(
                    request_id=request_id,
                    status="success",
                    verified_grade=req.verified_selected_grade,
                    answer=answer_val.normalized_answer,
                    citations=resolved_citations,
                    diagram=diagram_payload,
                    retrieval_status=retrieval.status,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    input_tokens=total_in_tokens,
                    output_tokens=total_out_tokens,
                    token_count_source=token_source,
                    retrieval_latency_ms=retrieval.total_latency_ms,
                    generation_latency_ms=round(total_gen_ms, 2),
                    validation_latency_ms=round(total_val_ms, 2),
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    api_attempts=api_attempts,
                    network_retries=network_retries,
                    corrective_attempts=corrective_attempts,
                    warnings=warnings,
                )
                if self._use_response_cache and not req.conversation_history:
                    with self._response_cache_lock:
                        if len(self._response_cache) >= 128:
                            oldest = next(iter(self._response_cache))
                            self._response_cache.pop(oldest, None)
                        self._response_cache[cache_key] = (time.monotonic(), final_response)
                return final_response

            # Validation or grounding check failed
            issues = answer_val.issues if not answer_val.valid else grounding_val.issues
            failure_code = (
                answer_val.failure_code
                if not answer_val.valid
                else grounding_val.failure_code
            ) or "VALIDATION_FAILED"

            if failure_code in (
                "CREDENTIAL_DISCLOSURE_DETECTED",
                "INTERNAL_DISCLOSURE_DETECTED",
                "EXTERNAL_URL_NOT_ALLOWED",
            ):
                return GenerationResponse(
                    request_id=request_id,
                    status="safety_refusal",
                    verified_grade=req.verified_selected_grade,
                    answer="The generated response violated tutor safety policies and was blocked.",
                    citations=[],
                    retrieval_status=retrieval.status,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    input_tokens=total_in_tokens,
                    output_tokens=total_out_tokens,
                    token_count_source=token_source,
                    retrieval_latency_ms=retrieval.total_latency_ms,
                    generation_latency_ms=round(total_gen_ms, 2),
                    validation_latency_ms=round(total_val_ms, 2),
                    total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
                    api_attempts=api_attempts,
                    network_retries=network_retries,
                    corrective_attempts=corrective_attempts,
                    warnings=[*warnings, *issues],
                    error_code=failure_code,
                )

            last_failure_code = failure_code
            last_failure_status = (
                "invalid_model_output" if not answer_val.valid else "grounding_failed"
            )
            warnings.extend(issues)

            if attempt_idx < max_corrective:
                rem_after_val = _remaining_seconds()
                if rem_after_val is None or rem_after_val >= 3.0:
                    allowed_ids_str = ", ".join(c.citation_id for c in kept_chunks)
                    next_prompt = _prepare_corrective_prompt(
                        f"Your previous answer failed validation ({failure_code}: {'; '.join(issues)}). "
                        f"Use ONLY supplied citation IDs ({allowed_ids_str}) and verify arithmetic carefully, "
                        'or return status="insufficient_context" with citation_ids=[].'
                    )
                    if next_prompt is not None:
                        corrective_attempts += 1
                        active_prompt = next_prompt
                        continue
                break

        return GenerationResponse(
            request_id=request_id,
            status=last_failure_status,  # type: ignore[arg-type]
            verified_grade=req.verified_selected_grade,
            answer=(
                f"I could not verify a grounded answer from the Grade {req.verified_selected_grade} "
                "curriculum materials."
            ),
            citations=[],
            retrieval_status=retrieval.status,
            provider=provider.provider_name,
            model=provider.model_name,
            input_tokens=total_in_tokens,
            output_tokens=total_out_tokens,
            token_count_source=token_source,
            retrieval_latency_ms=retrieval.total_latency_ms,
            generation_latency_ms=round(total_gen_ms, 2),
            validation_latency_ms=round(total_val_ms, 2),
            total_latency_ms=round((time.perf_counter() - started) * 1000, 2),
            api_attempts=api_attempts,
            network_retries=network_retries,
            corrective_attempts=corrective_attempts,
            warnings=warnings,
            error_code=last_failure_code,
        )
