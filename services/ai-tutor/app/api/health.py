"""Liveness and readiness endpoints reporting foundation, Gemini embeddings, Qdrant, and LLM status."""

from datetime import datetime, timezone

from pathlib import Path

from fastapi import APIRouter, Depends, Request

from app.api.dependencies import get_active_settings
from app.config import Settings
from app.ingestion.document_registry import SQLiteDocumentRegistry, resolve_registry_path
from app.rag.vector_store import QdrantVectorStore, VectorStoreError

router = APIRouter(prefix="/health", tags=["Health"])


def _inspect_vector_store_readiness(
    settings: Settings,
    *,
    shared_store: QdrantVectorStore | None = None,
    shared_error: str | None = None,
) -> dict[str, object]:
    """Perform a fast, read-only Qdrant connectivity & 12-collection check."""
    if shared_error:
        return {
            "status": "not_initialized",
            "provider": "qdrant",
            "mode": settings.QDRANT_MODE,
            "connected": False,
            "grade_collections": {
                "expected": 12,
                "existing": 0,
                "valid": 0,
                "initialized": False,
                "status": "locked_or_unavailable",
            },
            "error": shared_error,
        }

    def _inspect_open_store(store: QdrantVectorStore) -> dict[str, object]:
        connected, error = store.check_connectivity()
        if not connected:
            return {
                "status": "not_initialized",
                "provider": "qdrant",
                "mode": settings.QDRANT_MODE,
                "connected": False,
                "grade_collections": {
                    "expected": 12,
                    "existing": 0,
                    "valid": 0,
                    "initialized": False,
                    "status": "unreachable",
                },
                "error": error or "Qdrant is unavailable.",
            }

        statuses = store.list_collections_status()
        existing_count = sum(1 for s in statuses if s.exists)
        valid_count = sum(1 for s in statuses if s.exists and s.compatible)
        initialized = existing_count == 12 and valid_count == 12
        collection_state = (
            "initialized"
            if initialized
            else "not_initialized"
            if existing_count == 0
            else "partial_or_incompatible"
        )

        return {
            "status": "ready" if initialized else "not_initialized",
            "provider": "qdrant",
            "mode": settings.QDRANT_MODE,
            "connected": True,
            "grade_collections": {
                "expected": 12,
                "existing": existing_count,
                "valid": valid_count,
                "initialized": initialized,
                "status": collection_state,
            },
        }

    if shared_store is not None:
        return _inspect_open_store(shared_store)

    probe_settings = settings.model_copy(
        update={"QDRANT_TIMEOUT_SECONDS": min(settings.QDRANT_TIMEOUT_SECONDS, 1.5)}
    )
    try:
        store_cm = QdrantVectorStore(settings=probe_settings)
    except VectorStoreError as exc:
        return {
            "status": "not_initialized",
            "provider": "qdrant",
            "mode": settings.QDRANT_MODE,
            "connected": False,
            "grade_collections": {
                "expected": 12,
                "existing": 0,
                "valid": 0,
                "initialized": False,
                "status": "locked_or_unavailable",
            },
            "error": exc.message,
        }

    with store_cm as store:
        return _inspect_open_store(store)


def _inspect_document_registry_readiness(settings: Settings) -> dict[str, object]:
    """Perform a fast, read-only SQLite document registry inspection without creating missing storage."""
    db_path: Path = resolve_registry_path(settings.DOCUMENT_REGISTRY_PATH)
    registry = SQLiteDocumentRegistry(
        db_path=db_path,
        settings=settings,
        create_if_missing=False,
    )
    info = registry.inspect_readiness()
    configured = bool(info["configured"])
    initialized = bool(info["initialized"])
    accessible = bool(info["accessible"])

    if not configured:
        status = "not_configured"
    elif info.get("error") and not accessible:
        status = "unavailable"
    elif not initialized:
        status = "not_initialized"
    elif info.get("interrupted_attempts", 0) > 0 or info.get("pending_cleanup_documents", 0) > 0:
        status = "needs_reconciliation"
    else:
        status = "ready"

    result: dict[str, object] = {
        "status": status,
        "backend": "sqlite",
        "configured": configured,
        "initialized": initialized,
        "accessible": accessible,
        "database_exists": info["database_exists"],
        "schema_initialized": info["schema_initialized"],
        "total_documents": info["total_documents"],
        "counts_by_status": info["counts_by_status"],
        "active_documents_total": info.get("active_documents_total", 0),
        "active_allowed_documents": info.get("active_allowed_documents", 0),
        "active_production_documents": info.get("active_production_documents", 0),
        "active_development_documents": info.get("active_development_documents", 0),
        "active_test_documents": info.get("active_test_documents", 0),
        "unverified_legacy_documents": info.get("unverified_legacy_documents", 0),
        "counts_by_dataset_tier": info.get("counts_by_dataset_tier", {}),
        "allowed_dataset_tiers": info.get(
            "allowed_dataset_tiers", list(settings.allowed_dataset_tiers())
        ),
        "interrupted_attempts": info["interrupted_attempts"],
        "pending_cleanup_documents": info["pending_cleanup_documents"],
    }
    if info.get("error"):
        result["error"] = info["error"]
    return result


@router.get("/live")
async def health_live(
    settings: Settings = Depends(get_active_settings),
) -> dict[str, str]:
    """Confirm the FastAPI process is alive and serving HTTP requests."""
    return {
        "status": "alive",
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "environment": settings.APP_ENV,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/ready")
async def health_ready(
    request: Request,
    settings: Settings = Depends(get_active_settings),
) -> dict[str, object]:
    """
    Report foundation, embedding provider, Qdrant, dataset policy, and LLM readiness accurately.

    Does not make paid external API calls during health checks and dynamically derives
    `ai_tutor_ready` from live prerequisites (including allowed/production dataset availability).
    """
    secret_raw = (
        settings.AI_SERVICE_SHARED_SECRET.get_secret_value().strip()
        if settings.AI_SERVICE_SHARED_SECRET is not None
        else ""
    )
    secret_configured = bool(secret_raw)
    secret_strength_ok = len(secret_raw) >= settings.AI_SERVICE_SHARED_SECRET_MIN_LENGTH
    previous_secret_raw = (
        settings.AI_SERVICE_SHARED_SECRET_PREVIOUS.get_secret_value().strip()
        if settings.AI_SERVICE_SHARED_SECRET_PREVIOUS is not None
        else ""
    )
    previous_secret_valid = (
        not previous_secret_raw
        or len(previous_secret_raw) >= settings.AI_SERVICE_SHARED_SECRET_MIN_LENGTH
    )
    internal_auth_ready = secret_configured and secret_strength_ok and previous_secret_valid

    gemini_key_configured = bool(
        settings.GEMINI_API_KEY is not None
        and settings.GEMINI_API_KEY.get_secret_value().strip()
    )
    groq_key_configured = bool(
        settings.GROQ_API_KEY is not None
        and settings.GROQ_API_KEY.get_secret_value().strip()
    )
    active_llm_provider = settings.LLM_PROVIDER
    active_llm_model = (
        settings.GEMINI_LLM_MODEL
        if active_llm_provider == "gemini"
        else settings.GROQ_LLM_MODEL
    )
    active_llm_configured = (
        gemini_key_configured
        if active_llm_provider == "gemini"
        else groq_key_configured
    )

    lifespan_ready = bool(getattr(request.app.state, "foundation_initialized", False))
    shared_store = getattr(request.app.state, "vector_store", None)
    shared_store_error = getattr(request.app.state, "vector_store_error", None)
    vector_store_info = _inspect_vector_store_readiness(
        settings,
        shared_store=shared_store if isinstance(shared_store, QdrantVectorStore) else None,
        shared_error=shared_store_error if isinstance(shared_store_error, str) else None,
    )
    registry_info = _inspect_document_registry_readiness(settings)

    vector_ready = bool(
        vector_store_info.get("connected")
        and isinstance(vector_store_info.get("grade_collections"), dict)
        and vector_store_info["grade_collections"].get("initialized")
    )
    registry_ready = bool(
        registry_info.get("configured")
        and registry_info.get("initialized")
        and registry_info.get("accessible")
    )
    storage_ready = vector_ready and registry_ready
    needs_reconciliation = bool(
        registry_info.get("interrupted_attempts", 0) > 0
        or registry_info.get("pending_cleanup_documents", 0) > 0
    )

    if not vector_ready or not registry_ready:
        ingestion_status = "storage_not_initialized"
    elif needs_reconciliation:
        ingestion_status = "degraded"
    elif not gemini_key_configured:
        ingestion_status = "configured_without_api_key"
    else:
        ingestion_status = "ready"

    completed_docs = 0
    if isinstance(registry_info.get("counts_by_status"), dict):
        completed_docs = int(registry_info["counts_by_status"].get("completed", 0) or 0)
    active_allowed_docs = int(registry_info.get("active_allowed_documents", 0) or 0)
    active_production_docs = int(registry_info.get("active_production_documents", 0) or 0)
    active_development_docs = int(registry_info.get("active_development_documents", 0) or 0)
    unverified_legacy_docs = int(registry_info.get("unverified_legacy_documents", 0) or 0)
    knowledge_available = storage_ready and active_allowed_docs > 0
    production_dataset_ready = storage_ready and active_production_docs > 0

    if not vector_ready or not registry_ready:
        retrieval_status = "storage_not_initialized"
    elif needs_reconciliation:
        retrieval_status = "degraded"
    elif not gemini_key_configured:
        retrieval_status = "configured_without_api_key"
    elif not knowledge_available:
        retrieval_status = "ready_empty_knowledge_base"
    else:
        retrieval_status = "ready"

    if not storage_ready:
        generation_status = "storage_not_initialized"
        generation_state_level = "configured"
    elif needs_reconciliation:
        generation_status = "degraded"
        generation_state_level = "initialized"
    elif not gemini_key_configured or not active_llm_configured:
        generation_status = "provider_not_configured"
        generation_state_level = "initialized"
    elif not knowledge_available:
        generation_status = "configured_empty_knowledge_base"
        generation_state_level = "initialized"
    elif not internal_auth_ready:
        generation_status = "configured_without_internal_auth"
        generation_state_level = "initialized"
    else:
        generation_status = "operational"
        generation_state_level = "operational"

    ai_tutor_ready = bool(
        lifespan_ready
        and storage_ready
        and gemini_key_configured
        and active_llm_configured
        and knowledge_available
        and internal_auth_ready
        and not needs_reconciliation
    )

    return {
        "status": "foundation_ready" if lifespan_ready else "initializing",
        "ai_tutor_ready": ai_tutor_ready,
        "phase": "phase_6_grounded_answer_generation",
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "environment": settings.APP_ENV,
        "foundation": {
            "lifespan_initialized": lifespan_ready,
            "config_loaded": True,
            "internal_auth_configured": secret_configured,
            "internal_auth_ready": internal_auth_ready,
        },
        "dataset_policy": {
            "environment": settings.APP_ENV,
            "allowed_dataset_tiers": list(settings.allowed_dataset_tiers()),
            "allow_non_production_datasets": settings.allow_non_production_datasets_effective,
            "require_verified_production": settings.require_verified_production_dataset_tier,
            "active_allowed_documents": active_allowed_docs,
            "active_production_documents": active_production_docs,
            "active_development_documents": active_development_docs,
            "unverified_legacy_documents": unverified_legacy_docs,
            "production_dataset_ready": production_dataset_ready,
        },
        "tutor_api": {
            "endpoint": "/v1/tutor/ask",
            "ready": ai_tutor_ready,
            "max_concurrent_requests": settings.AI_TUTOR_MAX_CONCURRENT_REQUESTS,
            "max_queued_requests": settings.AI_TUTOR_MAX_QUEUED_REQUESTS,
            "request_timeout_seconds": settings.AI_TUTOR_REQUEST_TIMEOUT_SECONDS,
            "embedding_timeout_seconds": settings.AI_TUTOR_EMBEDDING_TIMEOUT_SECONDS,
            "generation_timeout_seconds": settings.AI_TUTOR_GENERATION_TIMEOUT_SECONDS,
            "max_request_bytes": settings.MAX_INTERNAL_REQUEST_BYTES,
            "max_history_pairs": settings.CONVERSATION_MAX_PAIRS,
        },
        "components": {
            "embeddings": {
                "status": "configured" if gemini_key_configured else "not_initialized",
                "provider": settings.EMBEDDING_PROVIDER,
                "api_key_configured": gemini_key_configured,
                "configured_model": settings.GEMINI_EMBEDDING_MODEL,
                "dimension": settings.EMBEDDING_DIMENSION,
            },
            "vector_store": vector_store_info,
            "document_registry": registry_info,
            "ingestion": {
                "status": ingestion_status,
                "pipeline_available": True,
                "storage_ready": storage_ready,
                "vector_store_ready": vector_ready,
                "registry_ready": registry_ready,
                "embeddings_configured": gemini_key_configured,
                "supported_formats": ["pdf", "txt", "md"],
                "dry_run_supported": True,
                "registry_backend": "sqlite",
            },
            "retrieval": {
                "status": retrieval_status,
                "pipeline_available": True,
                "storage_ready": storage_ready,
                "registry_ready": registry_ready,
                "vector_store_ready": vector_ready,
                "embeddings_configured": gemini_key_configured,
                "knowledge_available": knowledge_available,
                "registered_completed_documents": completed_docs,
                "config_valid": True,
                "config": {
                    "candidate_k": settings.RETRIEVAL_CANDIDATE_K,
                    "top_k": settings.RETRIEVAL_TOP_K,
                    "min_score": settings.RETRIEVAL_MIN_SCORE,
                    "max_context_tokens": settings.RETRIEVAL_MAX_CONTEXT_TOKENS,
                    "max_query_chars": settings.RETRIEVAL_MAX_QUERY_CHARS,
                    "max_query_tokens": settings.RETRIEVAL_MAX_QUERY_TOKENS,
                },
            },
            "llm": {
                "status": "configured" if active_llm_configured else "not_initialized",
                "provider": active_llm_provider,
                "configured_model": active_llm_model,
                "api_key_configured": active_llm_configured,
                "auto_fallback": False,
                "providers": {
                    "gemini": {
                        "api_key_configured": gemini_key_configured,
                        "configured_model": settings.GEMINI_LLM_MODEL,
                    },
                    "groq": {
                        "api_key_configured": groq_key_configured,
                        "configured_model": settings.GROQ_LLM_MODEL,
                    },
                },
                "temperature": settings.LLM_TEMPERATURE,
                "max_output_tokens": settings.LLM_MAX_OUTPUT_TOKENS,
                "max_input_tokens": settings.LLM_MAX_INPUT_TOKENS,
            },
            "generation": {
                "status": generation_status,
                "state_level": generation_state_level,
                "pipeline_available": True,
                "storage_ready": storage_ready,
                "embeddings_configured": gemini_key_configured,
                "active_llm_configured": active_llm_configured,
                "knowledge_available": knowledge_available,
                "internal_auth_configured": secret_configured,
                "internal_auth_ready": internal_auth_ready,
                "single_turn_only": True,
                "max_history_pairs": settings.CONVERSATION_MAX_PAIRS,
            },
        },
        "message": (
            "Internal /v1/tutor/ask API, grounded RAG pipeline, and dataset-tier policy are active."
            if ai_tutor_ready
            else "Foundation and pipelines initialized; verify allowed datasets, credentials, and internal auth for readiness."
        ),
    }
