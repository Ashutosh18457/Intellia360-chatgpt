"""Internal authenticated student tutor endpoint (`POST /v1/tutor/ask`)."""

import asyncio
from dataclasses import dataclass
import hashlib
import logging
import time
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.api.dependencies import (
    InternalAuthContext,
    get_active_settings,
    parse_bounded_json_object,
    require_internal_auth,
)
from app.config import Settings
from app.conversation import handle_basic_conversation
from app.generation.answer_generator import CurriculumAnswerGenerator
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.rag.retriever import GradeIsolatedRetriever
from app.rag.vector_store import QdrantVectorStore
from app.schemas.generation import (
    ConversationHistoryTurn,
    GenerationRequest,
    GenerationResponse,
    GenerationStatus,
    TutorDiagram,
    clean_optional_ai_context,
)
from app.schemas.retrieval import SourceCitation, _SUBJECT_FILTER_RE, _clean_optional_filter

logger = logging.getLogger("intellia.ai_tutor.api")

router = APIRouter(prefix="/v1/tutor", tags=["Tutor"])


class TutorAskRequest(BaseModel):
    """Strict backend-to-Python internal tutor request contract (server-enforced bounds)."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    question: str
    verified_selected_grade: int
    subject: str | None = None
    lesson: str | None = None
    topic: str | None = None
    ai_context: str | None = None
    conversation_history: list[ConversationHistoryTurn] = Field(
        default_factory=list,
        max_length=6,
    )

    @field_validator("request_id", mode="before")
    @classmethod
    def validate_request_id_uuid(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("request_id must be a valid UUID string.")
        cleaned = value.strip()
        try:
            parsed = UUID(cleaned)
        except ValueError as exc:
            raise ValueError("request_id must be a valid UUID string.") from exc
        return str(parsed)

    @field_validator("verified_selected_grade", mode="before")
    @classmethod
    def validate_strict_grade_int(cls, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(
                "verified_selected_grade must be an integer from 1 through 12."
            )
        if value < 1 or value > 12:
            raise ValueError(
                "verified_selected_grade must be between 1 and 12 inclusive."
            )
        return value

    @field_validator("question", mode="before")
    @classmethod
    def validate_question_text(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("question must be a string.")
        if "\x00" in value:
            raise ValueError("question must not contain null bytes.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question must not be empty.")
        if len(cleaned) > 1000:
            raise ValueError("question must not exceed 1000 characters.")
        return cleaned

    @field_validator("subject")
    @classmethod
    def validate_subject(cls, value: str | None) -> str | None:
        cleaned = _clean_optional_filter(value, "subject")
        if cleaned is None:
            return None
        lowered = cleaned.lower()
        if not _SUBJECT_FILTER_RE.match(lowered):
            raise ValueError("subject filter must be a lowercase identifier.")
        return lowered

    @field_validator("lesson", "topic")
    @classmethod
    def validate_optional_label(cls, value: str | None, info) -> str | None:
        return _clean_optional_filter(value, info.field_name)

    @field_validator("ai_context", mode="before")
    @classmethod
    def validate_ai_context(cls, value: Any) -> str | None:
        return clean_optional_ai_context(value)

    @model_validator(mode="after")
    def validate_history_turns(self) -> "TutorAskRequest":
        history = self.conversation_history
        if not history:
            return self
        if len(history) % 2 != 0:
            raise ValueError(
                "conversation_history must contain complete alternating user/assistant exchanges."
            )
        total_chars = 0
        for idx, turn in enumerate(history):
            expected_role = "user" if idx % 2 == 0 else "assistant"
            if turn.role != expected_role:
                raise ValueError(
                    "conversation_history must start with 'user' and alternate with 'assistant'."
                )
            total_chars += len(turn.content)
        if total_chars > 4000:
            raise ValueError(
                "conversation_history total character length must not exceed 4000."
            )
        return self


class TutorCitation(BaseModel):
    """Sanitized student- and website-facing citation object."""

    model_config = ConfigDict(extra="forbid")

    citation_id: str
    document_title: str
    grade: int = Field(..., ge=1, le=12)
    subject: str
    chapter: str
    lesson: str
    topic: str
    page_number: int = Field(..., ge=1)
    page_range: str | None = None
    lesson_number: int | None = Field(default=None, ge=1)
    similarity_score: float


class TutorAskResponse(BaseModel):
    """Sanitized response returned to the authenticated website backend."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    status: GenerationStatus
    verified_selected_grade: int = Field(..., ge=1, le=12)
    answer: str
    citations: list[TutorCitation] = Field(default_factory=list)
    diagram: TutorDiagram | None = None
    error_code: str | None = None


def _to_tutor_citations(citations: list[SourceCitation]) -> list[TutorCitation]:
    return [
        TutorCitation(
            citation_id=cit.citation_id,
            document_title=cit.document_title,
            grade=cit.grade,
            subject=cit.subject,
            chapter=cit.chapter,
            lesson=cit.lesson,
            topic=cit.topic,
            page_number=cit.page_number,
            page_range=cit.page_range,
            lesson_number=cit.lesson_number,
            similarity_score=cit.similarity_score,
        )
        for cit in citations
    ]


def _generation_to_tutor_response(gen: GenerationResponse) -> TutorAskResponse:
    safe_citations = _to_tutor_citations(gen.citations) if gen.status == "success" else []
    safe_error_code = None if gen.status == "success" else (gen.error_code or gen.status.upper())
    return TutorAskResponse(
        request_id=gen.request_id,
        status=gen.status,
        verified_selected_grade=gen.verified_grade,
        answer=gen.answer,
        citations=safe_citations,
        diagram=gen.diagram if gen.status == "success" else None,
        error_code=safe_error_code,
    )


def _http_status_for_generation(status_value: GenerationStatus) -> int:
    if status_value == "invalid_query":
        return 400
    if status_value == "request_timeout":
        return 504
    if status_value == "service_overloaded":
        return 429
    if status_value in ("invalid_model_output", "grounding_failed"):
        return 502
    if status_value in ("provider_not_configured", "retrieval_error", "generation_error"):
        return 503
    return 200


@dataclass
class _InFlightRequest:
    body_digest: str
    future: asyncio.Future[GenerationResponse]


class TutorExecutionController:
    """Bounded interactive concurrency, queue control, duplicate in-flight tracking, and safe worker exit."""

    def __init__(self, *, max_concurrent: int, max_queued: int) -> None:
        self._max_concurrent = max(1, int(max_concurrent))
        self._max_queued = max(0, int(max_queued))
        self._semaphore = asyncio.Semaphore(self._max_concurrent)
        self._active_workers = 0
        self._waiting_count = 0
        self._inflight: dict[str, _InFlightRequest] = {}
        self._idle_event: asyncio.Event | None = None

    def _get_idle_event(self) -> asyncio.Event:
        if self._idle_event is None:
            self._idle_event = asyncio.Event()
            if self._active_workers == 0:
                self._idle_event.set()
        return self._idle_event

    async def wait_for_active_workers(self, timeout_seconds: float = 32.0) -> bool:
        """Wait up to `timeout_seconds` for all active worker threads to finish cleanly."""
        if self._active_workers <= 0:
            return True
        idle_evt = self._get_idle_event()
        try:
            await asyncio.wait_for(idle_evt.wait(), timeout=max(0.05, timeout_seconds))
            return True
        except asyncio.TimeoutError:
            return self._active_workers <= 0

    @property
    def active_workers(self) -> int:
        return self._active_workers

    @property
    def waiting_count(self) -> int:
        return self._waiting_count

    async def execute(
        self,
        *,
        request_id: str,
        body_digest: str,
        deadline_monotonic: float,
        work_fn,
    ) -> GenerationResponse:
        loop = asyncio.get_running_loop()

        existing = self._inflight.get(request_id)
        if existing is not None:
            if existing.body_digest != body_digest:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "REQUEST_ID_CONFLICT",
                        "message": "An in-flight request with the same request_id and different payload exists.",
                    },
                )
            remaining = deadline_monotonic - time.monotonic()
            if remaining <= 0.05:
                return _timeout_generation_response(request_id=request_id)
            try:
                return await asyncio.wait_for(asyncio.shield(existing.future), timeout=remaining)
            except asyncio.TimeoutError:
                return _timeout_generation_response(request_id=request_id)

        if self._active_workers >= self._max_concurrent and self._waiting_count >= self._max_queued:
            raise _OverloadedSignal()

        self._waiting_count += 1
        permit_acquired = False
        try:
            remaining_for_queue = deadline_monotonic - time.monotonic()
            if remaining_for_queue <= 0.05:
                return _timeout_generation_response(request_id=request_id)
            queue_cap = 2.0
            queue_timeout = min(remaining_for_queue, queue_cap)
            try:
                await asyncio.wait_for(self._semaphore.acquire(), timeout=queue_timeout)
                permit_acquired = True
            except asyncio.TimeoutError as exc:
                if remaining_for_queue <= queue_cap:
                    return _timeout_generation_response(request_id=request_id)
                raise _OverloadedSignal() from exc
        finally:
            self._waiting_count -= 1

        # Re-check after queue wake-up in case same request_id entered while waiting
        existing_after = self._inflight.get(request_id)
        if existing_after is not None:
            self._semaphore.release()
            if existing_after.body_digest != body_digest:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "REQUEST_ID_CONFLICT",
                        "message": "An in-flight request with the same request_id and different payload exists.",
                    },
                )
            remaining = deadline_monotonic - time.monotonic()
            if remaining <= 0.05:
                return _timeout_generation_response(request_id=request_id)
            try:
                return await asyncio.wait_for(
                    asyncio.shield(existing_after.future), timeout=remaining
                )
            except asyncio.TimeoutError:
                return _timeout_generation_response(request_id=request_id)

        entry = _InFlightRequest(body_digest=body_digest, future=loop.create_future())
        self._inflight[request_id] = entry
        idle_evt = self._get_idle_event()
        idle_evt.clear()
        self._active_workers += 1

        worker_future = loop.run_in_executor(None, work_fn)

        def _on_worker_exit(done_fut: asyncio.Future[GenerationResponse]) -> None:
            # Concurrency permit is released ONLY once the underlying synchronous worker actually exits.
            try:
                if self._inflight.get(request_id) is entry:
                    self._inflight.pop(request_id, None)
                if not entry.future.done():
                    if done_fut.cancelled():
                        entry.future.set_result(_timeout_generation_response(request_id=request_id))
                    elif (exc := done_fut.exception()) is not None:
                        entry.future.set_exception(exc)
                    else:
                        entry.future.set_result(done_fut.result())
            finally:
                self._active_workers = max(0, self._active_workers - 1)
                if self._active_workers == 0 and self._idle_event is not None:
                    self._idle_event.set()
                if permit_acquired:
                    self._semaphore.release()

        worker_future.add_done_callback(_on_worker_exit)

        remaining_exec = deadline_monotonic - time.monotonic()
        if remaining_exec <= 0.01:
            return _timeout_generation_response(request_id=request_id)
        try:
            return await asyncio.wait_for(asyncio.shield(entry.future), timeout=remaining_exec)
        except asyncio.TimeoutError:
            return _timeout_generation_response(request_id=request_id)


class _OverloadedSignal(Exception):
    """Internal signal raised when concurrency/queue limits reject a request."""


def _timeout_generation_response(
    *, request_id: str, verified_grade: int = 1
) -> GenerationResponse:
    return GenerationResponse(
        request_id=request_id,
        status="request_timeout",
        verified_grade=verified_grade,
        answer="The tutor request timed out before completion. Please try again.",
        citations=[],
        retrieval_status="retrieval_error",
        error_code="REQUEST_TIMEOUT",
    )


def get_tutor_controller(
    request: Request,
    settings: Settings = Depends(get_active_settings),
) -> TutorExecutionController:
    """Return app-scoped TutorExecutionController, creating lazily if absent."""
    controller = getattr(request.app.state, "tutor_controller", None)
    if isinstance(controller, TutorExecutionController):
        return controller
    controller = TutorExecutionController(
        max_concurrent=settings.AI_TUTOR_MAX_CONCURRENT_REQUESTS,
        max_queued=settings.AI_TUTOR_MAX_QUEUED_REQUESTS,
    )
    request.app.state.tutor_controller = controller
    return controller


def get_answer_generator(
    request: Request,
    settings: Settings = Depends(get_active_settings),
) -> CurriculumAnswerGenerator:
    """Return shared app-scoped CurriculumAnswerGenerator reusing lifespan Qdrant & SQLite state."""
    existing = getattr(request.app.state, "answer_generator", None)
    if existing is not None:
        return existing

    registry = getattr(request.app.state, "document_registry", None)
    if not isinstance(registry, SQLiteDocumentRegistry):
        registry = SQLiteDocumentRegistry(settings=settings, create_if_missing=False)
        request.app.state.document_registry = registry

    vector_store = getattr(request.app.state, "vector_store", None)
    if not isinstance(vector_store, QdrantVectorStore):
        try:
            vector_store = QdrantVectorStore(settings=settings)
            request.app.state.vector_store = vector_store
        except Exception:
            vector_store = None

    retriever = GradeIsolatedRetriever(
        settings=settings,
        registry=registry,
        vector_store=vector_store,
    )
    generator = CurriculumAnswerGenerator(settings=settings, retriever=retriever)
    request.app.state.answer_generator = generator
    return generator


@router.post("/ask", response_model=TutorAskResponse)
async def ask_tutor(
    request: Request,
    auth: InternalAuthContext = Depends(require_internal_auth),
    raw_payload: dict[str, Any] = Depends(parse_bounded_json_object),
    settings: Settings = Depends(get_active_settings),
    controller: TutorExecutionController = Depends(get_tutor_controller),
    generator: CurriculumAnswerGenerator = Depends(get_answer_generator),
) -> JSONResponse:
    """Process one signed, grade-isolated, bounded interactive student tutor question."""
    del auth  # Auth verification side-effects already enforced before dependency resolves.
    if getattr(request.app.state, "shutting_down", False):
        raise HTTPException(
            status_code=503,
            detail={
                "code": "SERVICE_SHUTTING_DOWN",
                "message": "AI Tutor service is shutting down; retry shortly.",
            },
        )
    try:
        ask_req = TutorAskRequest.model_validate(raw_payload)
    except ValidationError as exc:
        details = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "")),
                "type": str(err.get("type", "")),
            }
            for err in exc.errors()
        ]
        raise HTTPException(
            status_code=422,
            detail={
                "code": "VALIDATION_ERROR",
                "message": "Invalid tutor request payload.",
                "details": details,
            },
        ) from exc

    max_messages = settings.CONVERSATION_MAX_PAIRS * 2
    if len(ask_req.conversation_history) > max_messages:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "CONVERSATION_HISTORY_LIMIT_EXCEEDED",
                "message": (
                    f"conversation_history must not exceed {settings.CONVERSATION_MAX_PAIRS} "
                    "user/assistant exchanges."
                ),
            },
        )

    request.state.request_id = ask_req.request_id
    body_digest = getattr(request.state, "raw_body_sha256", None)
    if not isinstance(body_digest, str) or not body_digest:
        raw_bytes = getattr(request.state, "raw_body", b"")
        body_digest = hashlib.sha256(raw_bytes).hexdigest()

    # Handle standalone greetings & chatbot identity queries before retrieval/embedding/LLM.
    conv_match = handle_basic_conversation(ask_req.question)
    if conv_match.is_conversational and conv_match.response_text is not None:
        conv_res = TutorAskResponse(
            request_id=ask_req.request_id,
            status="conversational_response",
            verified_selected_grade=ask_req.verified_selected_grade,
            answer=conv_match.response_text,
            citations=[],
            error_code=None,
        )
        logger.info(
            "Tutor conversational intent handled without retrieval or LLM",
            extra={
                "event": "tutor_ask_conversational",
                "request_id": ask_req.request_id,
                "verified_selected_grade": ask_req.verified_selected_grade,
                "status": "conversational_response",
                "intent": conv_match.intent,
                "citation_count": 0,
                "history_turns": len(ask_req.conversation_history),
            },
        )
        return JSONResponse(
            status_code=200,
            content=conv_res.model_dump(),
            headers={"X-Request-Id": ask_req.request_id},
        )

    deadline_monotonic = time.monotonic() + settings.AI_TUTOR_REQUEST_TIMEOUT_SECONDS
    gen_req = GenerationRequest(
        request_id=ask_req.request_id,
        question=ask_req.question,
        verified_selected_grade=ask_req.verified_selected_grade,
        subject=ask_req.subject,
        lesson=ask_req.lesson,
        topic=ask_req.topic,
        ai_context=ask_req.ai_context,
        conversation_history=ask_req.conversation_history,
    )

    started = time.perf_counter()
    try:
        gen_res = await controller.execute(
            request_id=ask_req.request_id,
            body_digest=body_digest,
            deadline_monotonic=deadline_monotonic,
            work_fn=lambda: generator.generate(
                gen_req, deadline_monotonic=deadline_monotonic
            ),
        )
    except _OverloadedSignal:
        overloaded = TutorAskResponse(
            request_id=ask_req.request_id,
            status="service_overloaded",
            verified_selected_grade=ask_req.verified_selected_grade,
            answer="The AI Tutor is currently handling peak demand. Please retry in a few seconds.",
            citations=[],
            error_code="SERVICE_OVERLOADED",
        )
        logger.warning(
            "Tutor request rejected due to service overload",
            extra={
                "event": "tutor_overloaded",
                "request_id": ask_req.request_id,
                "verified_selected_grade": ask_req.verified_selected_grade,
                "status": "service_overloaded",
                "active_workers": controller.active_workers,
                "waiting_count": controller.waiting_count,
            },
        )
        return JSONResponse(
            status_code=429,
            content=overloaded.model_dump(),
            headers={"Retry-After": "2", "X-Request-Id": ask_req.request_id},
        )

    # Ensure timeout fallback preserves exact verified_selected_grade from request.
    if gen_res.status == "request_timeout" and gen_res.verified_grade != ask_req.verified_selected_grade:
        gen_res = gen_res.model_copy(
            update={"verified_grade": ask_req.verified_selected_grade}
        )

    tutor_res = _generation_to_tutor_response(gen_res)
    http_status = _http_status_for_generation(gen_res.status)
    wall_ms = round((time.perf_counter() - started) * 1000, 2)

    # Sanitized telemetry only: never log raw student questions, history, excerpts, answers, or secrets.
    logger.info(
        "Tutor ask request completed",
        extra={
            "event": "tutor_ask",
            "request_id": ask_req.request_id,
            "verified_selected_grade": ask_req.verified_selected_grade,
            "status": gen_res.status,
            "retrieval_status": gen_res.retrieval_status,
            "error_code": tutor_res.error_code,
            "provider": gen_res.provider,
            "model": gen_res.model,
            "input_tokens": gen_res.input_tokens,
            "output_tokens": gen_res.output_tokens,
            "retrieval_latency_ms": gen_res.retrieval_latency_ms,
            "generation_latency_ms": gen_res.generation_latency_ms,
            "validation_latency_ms": gen_res.validation_latency_ms,
            "total_latency_ms": wall_ms,
            "api_attempts": gen_res.api_attempts,
            "network_retries": gen_res.network_retries,
            "corrective_attempts": gen_res.corrective_attempts,
            "citation_count": len(tutor_res.citations),
            "history_turns": len(ask_req.conversation_history),
        },
    )
    return JSONResponse(
        status_code=http_status,
        content=tutor_res.model_dump(),
        headers={"X-Request-Id": ask_req.request_id},
    )
