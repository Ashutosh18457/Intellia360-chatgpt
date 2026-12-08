"""FastAPI application entrypoint for Intellia AI Tutor (Phase 1 Foundation)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import json
import logging
import re
import time
import uuid

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.dependencies import NonceReplayStore
from app.api.health import router as health_router
from app.api.tutor import TutorExecutionController, router as tutor_router
from app.config import Settings, get_settings
from app.generation.answer_generator import CurriculumAnswerGenerator
from app.ingestion.document_registry import SQLiteDocumentRegistry
from app.rag.retriever import GradeIsolatedRetriever
from app.rag.vector_store import QdrantVectorStore, VectorStoreError
from app.schemas.errors import ErrorDetail, ErrorResponse

REQUEST_ID_HEADER = "X-Request-Id"
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON without leaking secret values."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in (
            "request_id",
            "method",
            "path",
            "status_code",
            "duration_ms",
            "event",
            "intent",
            "verified_selected_grade",
            "status",
            "retrieval_status",
            "error_code",
            "provider",
            "model",
            "input_tokens",
            "output_tokens",
            "retrieval_latency_ms",
            "generation_latency_ms",
            "validation_latency_ms",
            "total_latency_ms",
            "api_attempts",
            "network_retries",
            "corrective_attempts",
            "citation_count",
            "history_turns",
            "active_workers",
            "waiting_count",
        ):
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        return json.dumps(payload, default=str)


def configure_logging(level_name: str) -> logging.Logger:
    """Configure structured JSON logging on the service logger."""
    logger = logging.getLogger("intellia_ai_tutor")
    level = getattr(logging, level_name.upper(), logging.INFO)
    logger.setLevel(level)
    logger.propagate = False

    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(StructuredJsonFormatter())
        logger.addHandler(handler)
    else:
        for handler in logger.handlers:
            handler.setFormatter(StructuredJsonFormatter())
            handler.setLevel(level)
    return logger


def _resolve_request_id(request: Request) -> str:
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str) and existing:
        return existing
    incoming = (request.headers.get(REQUEST_ID_HEADER) or "").strip()
    if incoming and _SAFE_REQUEST_ID_RE.match(incoming):
        return incoming
    return str(uuid.uuid4())


def _error_json(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str,
    details: list[dict[str, object]] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        success=False,
        error=ErrorDetail(
            code=code,
            message=message,
            request_id=request_id,
            details=details,
        ),
    )
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(),
        headers={REQUEST_ID_HEADER: request_id},
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Application factory for Intellia AI Tutor."""
    active_settings = settings or get_settings()
    logger = configure_logging(active_settings.LOG_LEVEL)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = active_settings
        application.state.nonce_replay_store = NonceReplayStore(
            max_entries=active_settings.AI_SERVICE_NONCE_MAX_ENTRIES
        )
        application.state.tutor_controller = TutorExecutionController(
            max_concurrent=active_settings.AI_TUTOR_MAX_CONCURRENT_REQUESTS,
            max_queued=active_settings.AI_TUTOR_MAX_QUEUED_REQUESTS,
        )
        shared_registry = SQLiteDocumentRegistry(
            settings=active_settings,
            create_if_missing=False,
        )
        application.state.document_registry = shared_registry

        shared_vector_store: QdrantVectorStore | None = None
        vector_store_error: str | None = None
        try:
            shared_vector_store = QdrantVectorStore(settings=active_settings)
        except VectorStoreError as exc:
            vector_store_error = exc.message
        except Exception as exc:
            vector_store_error = f"Vector store initialization error ({type(exc).__name__})."

        application.state.vector_store = shared_vector_store
        application.state.vector_store_error = vector_store_error

        shared_retriever = GradeIsolatedRetriever(
            settings=active_settings,
            registry=shared_registry,
            vector_store=shared_vector_store,
        )
        application.state.retriever = shared_retriever
        application.state.answer_generator = CurriculumAnswerGenerator(
            settings=active_settings,
            retriever=shared_retriever,
        )
        application.state.shutting_down = False
        application.state.foundation_initialized = True
        logger.info(
            "Intellia AI Tutor foundation started",
            extra={
                "event": "startup",
                "path": f"{active_settings.APP_HOST}:{active_settings.APP_PORT}",
            },
        )
        try:
            yield
        finally:
            application.state.foundation_initialized = False
            application.state.shutting_down = True
            controller = getattr(application.state, "tutor_controller", None)
            drained = True
            if isinstance(controller, TutorExecutionController):
                drain_timeout = active_settings.AI_TUTOR_REQUEST_TIMEOUT_SECONDS + 2.0
                drained = await controller.wait_for_active_workers(timeout_seconds=drain_timeout)
            store = getattr(application.state, "vector_store", None)
            if drained and store is not None and hasattr(store, "close"):
                store.close()
                application.state.vector_store = None
            elif not drained:
                logger.warning(
                    "Shutdown timeout reached with active worker threads still running; skipping premature Qdrant close",
                    extra={
                        "event": "shutdown_worker_drain_timeout",
                        "active_workers": controller.active_workers if isinstance(controller, TutorExecutionController) else None,
                    },
                )
            logger.info("Intellia AI Tutor foundation stopped", extra={"event": "shutdown"})

    application = FastAPI(
        title=active_settings.APP_NAME,
        version=active_settings.APP_VERSION,
        docs_url="/docs" if active_settings.APP_ENV != "production" else None,
        redoc_url="/redoc" if active_settings.APP_ENV != "production" else None,
        lifespan=lifespan,
    )
    application.state.settings = active_settings
    application.state.nonce_replay_store = NonceReplayStore(
        max_entries=active_settings.AI_SERVICE_NONCE_MAX_ENTRIES
    )
    application.state.tutor_controller = TutorExecutionController(
        max_concurrent=active_settings.AI_TUTOR_MAX_CONCURRENT_REQUESTS,
        max_queued=active_settings.AI_TUTOR_MAX_QUEUED_REQUESTS,
    )
    application.state.vector_store = None
    application.state.vector_store_error = None
    application.state.foundation_initialized = False

    @application.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        request_id = _resolve_request_id(request)
        request.state.request_id = request_id
        started = time.perf_counter()

        response = await call_next(request)
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        final_request_id = getattr(request.state, "request_id", request_id)
        response.headers[REQUEST_ID_HEADER] = final_request_id

        logger.info(
            "HTTP request completed",
            extra={
                "event": "http_request",
                "request_id": final_request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        request_id = _resolve_request_id(request)
        details: list[dict[str, object]] | None = None
        if isinstance(exc.detail, dict):
            code = str(exc.detail.get("code") or f"HTTP_{exc.status_code}")
            message = str(exc.detail.get("message") or "Request failed.")
            raw_details = exc.detail.get("details")
            if isinstance(raw_details, list):
                details = raw_details
        else:
            code = f"HTTP_{exc.status_code}"
            message = str(exc.detail) if exc.detail else "Request failed."
        return _error_json(
            status_code=exc.status_code,
            code=code,
            message=message,
            request_id=request_id,
            details=details,
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        request_id = _resolve_request_id(request)
        details = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "")),
                "type": str(err.get("type", "")),
            }
            for err in exc.errors()
        ]
        return _error_json(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="VALIDATION_ERROR",
            message="Request validation failed.",
            request_id=request_id,
            details=details,
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = _resolve_request_id(request)
        logger.error(
            "Unhandled server error",
            extra={
                "event": "unhandled_error",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
            },
        )
        return _error_json(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="INTERNAL_SERVER_ERROR",
            message="An unexpected internal error occurred.",
            request_id=request_id,
        )

    application.include_router(health_router)
    application.include_router(tutor_router)
    return application


app = create_app()
