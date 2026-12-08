"""Phase 4 orchestration service: document registry, duplicate check, dry-run, embedding, and Qdrant sync."""

import hashlib
import json
from pathlib import Path
import time
from typing import Any
import uuid

from tokenizers import Tokenizer

from app.config import Settings, get_settings
from app.ingestion.chunker import TokenizerChunker
from app.ingestion.cleaner import clean_pages
from app.ingestion.document_registry import (
    DocumentRegistry,
    DocumentRegistryError,
    SQLiteDocumentRegistry,
)
from app.ingestion.extractor import extract_document
from app.ingestion.ingestion_result import IngestionError, IngestionReport
from app.ingestion.prepared_adapter import adapt_prepared_curriculum_for_ingestion
from app.ingestion.validator import (
    DocumentValidationError,
    validate_document_file,
    validate_metadata,
)
from app.rag.collections import resolve_collection_name, validate_grade
from app.rag.embedder import (
    EmbeddingError,
    EmbeddingProvider,
    create_embedding_provider,
)
from app.rag.vector_store import (
    QdrantVectorStore,
    VectorStoreError,
)
from app.schemas.curriculum_prep import PreparedCurriculumDocument
from app.schemas.ingestion import (
    DocumentDeleteResult,
    DocumentManifestInput,
    DocumentRegistryRecord,
    DryRunReport,
    DuplicateCheckResult,
    PageLessonMapping,
)
from app.schemas.knowledge import (
    DatasetTier,
    DocumentMetadataInput,
    ExtractedDocument,
    ExtractedPage,
    KnowledgeChunk,
)


def compute_file_sha256(file_path: Path | str) -> str:
    """Compute lowercase hexadecimal SHA-256 hash of file contents."""
    path = Path(file_path)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(65536)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def build_processing_configuration(
    settings: Settings,
    *,
    page_overrides: list[PageLessonMapping] | None = None,
) -> dict[str, Any]:
    """Capture processing and tokenizer configuration used to detect config drift."""
    overrides_payload = [
        item.model_dump(mode="json") for item in (page_overrides or [])
    ]
    overrides_hash = hashlib.sha256(
        json.dumps(overrides_payload, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {
        "chunk_size": settings.CHUNK_SIZE,
        "chunk_overlap": settings.CHUNK_OVERLAP,
        "model_max_sequence_length": settings.MODEL_MAX_SEQUENCE_LENGTH,
        "tokenizer_model": settings.TOKENIZER_MODEL,
        "tokenizer_revision": settings.TOKENIZER_REVISION,
        "page_overrides_hash": overrides_hash,
    }


def _resolve_page_metadata(
    base_metadata: DocumentMetadataInput,
    pages: list[ExtractedPage],
    page_overrides: list[PageLessonMapping],
) -> dict[int, DocumentMetadataInput]:
    """Build explicit per-page DocumentMetadataInput entries using explicit page overrides."""
    if not page_overrides:
        return {}

    available_pages = {page.page_number for page in pages}
    max_page = max(available_pages) if available_pages else 0
    mapping: dict[int, DocumentMetadataInput] = {}

    for override in page_overrides:
        if override.end_page > max_page:
            raise DocumentValidationError(
                code="PAGE_OVERRIDE_OUT_OF_RANGE",
                message=(
                    f"Page override range {override.start_page}-{override.end_page} "
                    f"exceeds document page count ({max_page})."
                ),
            )
        for page_num in range(override.start_page, override.end_page + 1):
            mapping[page_num] = DocumentMetadataInput(
                document_id=base_metadata.document_id,
                document_title=base_metadata.document_title,
                grade=base_metadata.grade,
                subject=base_metadata.subject,
                chapter=override.chapter or base_metadata.chapter,
                lesson=override.lesson or base_metadata.lesson,
                topic=override.topic or base_metadata.topic,
            )
    return mapping


def _sanitize_error_message(exc: Exception) -> str:
    """Produce a concise, secret-free error message."""
    raw = str(exc).strip() or exc.__class__.__name__
    if "AIza" in raw:
        raw = raw.replace("AIza", "[REDACTED]")
    return raw[:500]


class KnowledgeIngestionService:
    """Orchestrates grade-isolated knowledge ingestion, replacement, recovery, and deletion."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        registry: DocumentRegistry | None = None,
        vector_store: QdrantVectorStore | None = None,
        embedder: EmbeddingProvider | None = None,
        tokenizer: Tokenizer | None = None,
        collection_prefix: str = "intellia_kb_",
    ) -> None:
        self.settings = settings or get_settings()
        self.registry = registry or SQLiteDocumentRegistry(settings=self.settings)
        self._external_vector_store = vector_store
        self._collection_prefix = (
            vector_store.collection_prefix
            if vector_store is not None
            else collection_prefix
        )
        self._embedder = embedder
        self._tokenizer = tokenizer

    def _get_vector_store(self) -> tuple[QdrantVectorStore, bool]:
        """Return active vector store and whether this call owns/closes it."""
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

    def _prepare_chunks(
        self,
        *,
        file_path: Path,
        metadata: DocumentMetadataInput,
        page_overrides: list[PageLessonMapping],
    ) -> tuple[ExtractedDocument, list[ExtractedPage], list[KnowledgeChunk], bytes]:
        _, raw_bytes = validate_document_file(
            file_path,
            max_size_bytes=self.settings.MAX_DOCUMENT_SIZE_BYTES,
        )
        extracted = extract_document(
            file_path,
            metadata,
            max_size_bytes=self.settings.MAX_DOCUMENT_SIZE_BYTES,
        )
        cleaned_pages = clean_pages(extracted.pages)
        if sum(len(page.cleaned_text) for page in cleaned_pages) == 0:
            raise DocumentValidationError(
                code="EMPTY_DOCUMENT",
                message="No meaningful educational text remained after cleaning.",
            )

        page_metadata = _resolve_page_metadata(metadata, cleaned_pages, page_overrides)
        chunker = TokenizerChunker(
            tokenizer=self._tokenizer,
            model_id=self.settings.TOKENIZER_MODEL,
            model_revision=self.settings.TOKENIZER_REVISION,
            target_chunk_size=self.settings.CHUNK_SIZE,
            chunk_overlap=self.settings.CHUNK_OVERLAP,
            max_sequence_length=self.settings.MODEL_MAX_SEQUENCE_LENGTH,
        )
        chunks = chunker.chunk_pages(
            cleaned_pages,
            metadata=metadata,
            page_metadata=page_metadata or None,
        )
        if metadata.dataset_tier != "production":
            chunks = [
                c.model_copy(update={"dataset_tier": metadata.dataset_tier})
                for c in chunks
            ]
        if not chunks:
            raise DocumentValidationError(
                code="EMPTY_DOCUMENT",
                message="Document produced zero valid knowledge chunks.",
            )
        return extracted, cleaned_pages, chunks, raw_bytes

    def check_duplicate(
        self,
        *,
        metadata: DocumentMetadataInput,
        file_hash: str,
        processing_configuration: dict[str, Any],
        embedding_provider: str | None = None,
        embedding_model: str | None = None,
        embedding_dimension: int | None = None,
    ) -> DuplicateCheckResult:
        """Analyze grade-scoped duplicate, update, or cross-grade copy status."""
        target_provider = embedding_provider or self.settings.EMBEDDING_PROVIDER
        target_model = embedding_model or self.settings.GEMINI_EMBEDDING_MODEL
        target_dim = embedding_dimension or self.settings.EMBEDDING_DIMENSION

        existing = self.registry.get_document(metadata.grade, metadata.document_id)
        hash_matches = self.registry.find_by_file_hash(file_hash)
        other_grade_matches = sorted(
            {record.grade for record in hash_matches if record.grade != metadata.grade}
        )

        if existing is not None:
            if existing.ingestion_status == "failed":
                return DuplicateCheckResult(
                    status="new",
                    existing_record=existing,
                    other_grade_matches=other_grade_matches,
                    changed_reasons=["previous_attempt_failed"],
                    message=(
                        f"Previous ingestion attempt for '{metadata.document_id}' in '{metadata.grade}' failed; "
                        "document is eligible for re-ingestion."
                    ),
                )
            if existing.ingestion_status in ("processing", "updating", "deleting"):
                raise IngestionError(
                    code="INGESTION_STATE_CONFLICT",
                    message=(
                        f"Document '{metadata.document_id}' in '{metadata.grade}' is currently in status "
                        f"'{existing.ingestion_status}'. Run reconciliation or wait before retrying."
                    ),
                )

            changed_reasons: list[str] = []
            if existing.file_hash != file_hash:
                changed_reasons.append("file_content_changed")
            for field_name in ("document_title", "subject", "chapter", "lesson", "topic", "dataset_tier"):
                if getattr(existing, field_name) != getattr(metadata, field_name):
                    changed_reasons.append(f"metadata_{field_name}_changed")
            if existing.embedding_provider != target_provider:
                changed_reasons.append("embedding_provider_changed")
            if existing.embedding_model != target_model:
                changed_reasons.append("embedding_model_changed")
            if existing.embedding_dimension != target_dim:
                changed_reasons.append("embedding_dimension_changed")
            if existing.processing_configuration != processing_configuration:
                changed_reasons.append("processing_configuration_changed")

            if not changed_reasons:
                return DuplicateCheckResult(
                    status="unchanged_duplicate",
                    existing_record=existing,
                    other_grade_matches=other_grade_matches,
                    changed_reasons=[],
                    message=(
                        f"Document '{metadata.document_id}' in '{metadata.grade}' is unchanged "
                        f"(version {existing.document_version}); skipping duplicate ingestion."
                    ),
                )

            if any(
                reason.startswith("embedding_") or reason == "processing_configuration_changed"
                for reason in changed_reasons
            ) and "file_content_changed" not in changed_reasons:
                return DuplicateCheckResult(
                    status="config_changed_requires_update",
                    existing_record=existing,
                    other_grade_matches=other_grade_matches,
                    changed_reasons=changed_reasons,
                    message=(
                        f"Document '{metadata.document_id}' in '{metadata.grade}' already exists, "
                        f"but configuration changed ({', '.join(changed_reasons)}). Explicit replacement required."
                    ),
                )

            return DuplicateCheckResult(
                status="content_changed_requires_update",
                existing_record=existing,
                other_grade_matches=other_grade_matches,
                changed_reasons=changed_reasons,
                message=(
                    f"Document '{metadata.document_id}' in '{metadata.grade}' changed "
                    f"({', '.join(changed_reasons)}). Explicit replacement required."
                ),
            )

        same_grade_hash_match = next(
            (
                record
                for record in hash_matches
                if record.grade == metadata.grade
                and record.ingestion_status == "completed"
                and record.document_id != metadata.document_id
            ),
            None,
        )
        if same_grade_hash_match is not None:
            return DuplicateCheckResult(
                status="unchanged_duplicate",
                existing_record=same_grade_hash_match,
                other_grade_matches=other_grade_matches,
                changed_reasons=["identical_file_hash_in_same_grade"],
                message=(
                    f"Identical content (SHA-256 {file_hash[:12]}...) is already indexed in "
                    f"'{metadata.grade}' under document_id '{same_grade_hash_match.document_id}'."
                ),
            )

        if other_grade_matches:
            return DuplicateCheckResult(
                status="grade_isolated_copy",
                existing_record=None,
                other_grade_matches=other_grade_matches,
                changed_reasons=[],
                message=(
                    f"Identical file hash exists in other grade(s) ({', '.join(other_grade_matches)}); "
                    f"target '{metadata.grade}' remains strictly isolated and will index independently."
                ),
            )

        return DuplicateCheckResult(
            status="new",
            existing_record=None,
            other_grade_matches=[],
            changed_reasons=[],
            message=f"Document '{metadata.document_id}' is new to '{metadata.grade}'.",
        )

    def ingest_manifest(
        self,
        manifest: DocumentManifestInput | Path | str | dict[str, Any],
        *,
        file_path: Path | str | None = None,
        dry_run: bool = True,
        replace: bool = False,
    ) -> DryRunReport | IngestionReport:
        """Load and validate a manifest JSON/dict and run dry-run or live ingestion."""
        resolved_manifest_dir: Path | None = None
        if isinstance(manifest, (Path, str)):
            manifest_path = Path(manifest)
            if not manifest_path.is_file():
                raise DocumentValidationError(
                    code="MANIFEST_NOT_FOUND",
                    message=f"Manifest file was not found: {manifest_path.name}",
                )
            resolved_manifest_dir = manifest_path.parent
            raw_data = json.loads(manifest_path.read_text(encoding="utf-8"))
            parsed = DocumentManifestInput.model_validate(raw_data)
        elif isinstance(manifest, dict):
            parsed = DocumentManifestInput.model_validate(manifest)
        else:
            parsed = manifest

        target_file = file_path or parsed.file_path
        if not target_file:
            raise DocumentValidationError(
                code="MISSING_FILE_PATH",
                message="Either --file or manifest file_path must be specified.",
            )
        target_path = Path(target_file)
        if not target_path.is_absolute() and resolved_manifest_dir is not None:
            candidate = resolved_manifest_dir / target_path
            if candidate.exists():
                target_path = candidate

        return self.ingest_document(
            target_path,
            parsed.metadata,
            page_overrides=parsed.page_overrides,
            dry_run=dry_run,
            replace=replace,
        )

    def ingest_prepared_curriculum(
        self,
        prepared_source: PreparedCurriculumDocument | Path | str | dict[str, Any],
        *,
        dataset_tier: DatasetTier | None = None,
        dry_run: bool = True,
        replace: bool = False,
    ) -> DryRunReport | IngestionReport:
        """Ingest Phase 7.5.1 prepared curriculum chunks using the shared safety, versioning, and isolation workflow."""
        started = time.perf_counter()
        bundle = adapt_prepared_curriculum_for_ingestion(
            prepared_source,
            settings=self.settings,
            dataset_tier=dataset_tier,
        )
        return self._execute_or_preview_chunk_set(
            started=started,
            validated_metadata=bundle.metadata,
            chunks=bundle.chunks,
            total_pages=bundle.total_pages,
            pages_with_text=bundle.pages_with_text,
            source_filename=bundle.source_filename,
            file_path_label=bundle.source_path_label,
            file_size_bytes=max(1, sum(len(c.text.encode("utf-8")) for c in bundle.chunks)),
            file_hash=bundle.file_hash,
            processing_cfg=bundle.processing_configuration,
            base_warnings=bundle.warnings,
            prepared_filter_summary=bundle.filter_summary.model_dump(mode="json"),
            dry_run=dry_run,
            replace=replace,
        )

    def ingest_document(
        self,
        file_path: Path | str,
        metadata: DocumentMetadataInput | dict[str, Any],
        *,
        page_overrides: list[PageLessonMapping] | None = None,
        dry_run: bool = True,
        replace: bool = False,
    ) -> DryRunReport | IngestionReport:
        """
        Execute Phase 4 document ingestion (defaults to zero-API dry-run).

        - `dry_run=True`: validates, extracts, cleans, chunks, and checks registry duplicates
          without calling Gemini APIs, modifying Qdrant, or writing to the SQLite registry.
        - `dry_run=False`: performs Gemini embedding, count verification, grade-isolated Qdrant
          upsert, safe version activation/swap, and persistent SQLite tracking with rollback.
        """
        started = time.perf_counter()
        validated_metadata = validate_metadata(metadata)
        overrides = [
            item if isinstance(item, PageLessonMapping) else PageLessonMapping.model_validate(item)
            for item in (page_overrides or [])
        ]
        if overrides:
            DocumentManifestInput(metadata=validated_metadata, page_overrides=overrides)

        path = Path(file_path)
        extracted, cleaned_pages, chunks, raw_bytes = self._prepare_chunks(
            file_path=path,
            metadata=validated_metadata,
            page_overrides=overrides,
        )
        file_hash = hashlib.sha256(raw_bytes).hexdigest()
        processing_cfg = build_processing_configuration(
            self.settings,
            page_overrides=overrides,
        )
        pages_with_text = sum(1 for page in cleaned_pages if page.cleaned_text.strip())
        return self._execute_or_preview_chunk_set(
            started=started,
            validated_metadata=validated_metadata,
            chunks=chunks,
            total_pages=extracted.total_pages,
            pages_with_text=pages_with_text,
            source_filename=path.name,
            file_path_label=str(path),
            file_size_bytes=len(raw_bytes),
            file_hash=file_hash,
            processing_cfg=processing_cfg,
            base_warnings=extracted.warnings,
            prepared_filter_summary=None,
            dry_run=dry_run,
            replace=replace,
        )

    def _execute_or_preview_chunk_set(
        self,
        *,
        started: float,
        validated_metadata: DocumentMetadataInput,
        chunks: list[KnowledgeChunk],
        total_pages: int,
        pages_with_text: int,
        source_filename: str,
        file_path_label: str,
        file_size_bytes: int,
        file_hash: str,
        processing_cfg: dict[str, Any],
        base_warnings: list[str],
        prepared_filter_summary: dict[str, Any] | None,
        dry_run: bool,
        replace: bool,
    ) -> DryRunReport | IngestionReport:
        """Shared duplicate check, dry-run preview, staged upsert, version swap, and rollback flow."""
        # In dry-run mode, never instantiate live Gemini provider or call Gemini APIs.
        active_provider = (
            self._embedder.provider_name
            if self._embedder is not None
            else self.settings.EMBEDDING_PROVIDER
        )
        active_model = (
            self._embedder.model_name
            if self._embedder is not None
            else self.settings.GEMINI_EMBEDDING_MODEL
        )
        active_dimension = (
            self._embedder.dimension
            if self._embedder is not None
            else self.settings.EMBEDDING_DIMENSION
        )

        dup = self.check_duplicate(
            metadata=validated_metadata,
            file_hash=file_hash,
            processing_configuration=processing_cfg,
            embedding_provider=active_provider,
            embedding_model=active_model,
            embedding_dimension=active_dimension,
        )

        collection_name = resolve_collection_name(
            validated_metadata.grade,
            prefix=self._collection_prefix,
        )
        token_counts = [chunk.token_count for chunk in chunks]

        if dry_run:
            if dup.status == "unchanged_duplicate":
                preview_action = "skip_duplicate"
                planned_version = (
                    dup.existing_record.document_version
                    if dup.existing_record is not None
                    else 1
                )
            elif dup.status in (
                "content_changed_requires_update",
                "config_changed_requires_update",
            ):
                preview_action = "replace" if replace else "replace_required"
                planned_version = (
                    dup.existing_record.document_version + 1
                    if dup.existing_record is not None
                    else 2
                )
            else:
                preview_action = "create"
                planned_version = (
                    dup.existing_record.document_version
                    if dup.existing_record is not None
                    else 1
                )

            sample_metadata = [
                {
                    "chunk_index": c.chunk_index,
                    "page_number": c.page_number,
                    "page_range": c.page_range,
                    "chapter": c.chapter,
                    "lesson": c.lesson,
                    "lesson_number": c.lesson_number,
                    "topic": c.topic,
                    "dataset_tier": c.dataset_tier,
                    "token_count_estimate": c.token_count,
                }
                for c in chunks[:5]
            ]
            return DryRunReport(
                dry_run=True,
                action=preview_action,
                duplicate_status=dup.status,
                file_path=file_path_label,
                file_hash=file_hash,
                file_size_bytes=file_size_bytes,
                document_id=validated_metadata.document_id,
                grade=validated_metadata.grade,
                subject=validated_metadata.subject,
                dataset_tier=validated_metadata.dataset_tier,
                collection_name=collection_name,
                total_pages=total_pages,
                pages_with_text=pages_with_text,
                total_chunks=len(chunks),
                chunk_token_estimate_min=min(token_counts),
                chunk_token_estimate_max=max(token_counts),
                chunk_token_estimate_avg=round(sum(token_counts) / len(token_counts), 2),
                token_count_source="local_hf_tokenizer_estimate",
                gemini_native_token_counts_called=False,
                gemini_embedding_api_called=False,
                registry_modified=False,
                vector_store_modified=False,
                embedding_provider=active_provider,
                embedding_model=active_model,
                embedding_dimension=active_dimension,
                existing_document_version=(
                    dup.existing_record.document_version
                    if dup.existing_record is not None
                    else None
                ),
                planned_document_version=planned_version,
                warnings=base_warnings,
                sample_chunk_metadata=sample_metadata,
                prepared_filter_summary=prepared_filter_summary,
            )

        # Live execution path (`dry_run=False`)
        if dup.status == "unchanged_duplicate":
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            assert dup.existing_record is not None
            return IngestionReport(
                success=True,
                action="skipped_duplicate",
                document_id=validated_metadata.document_id,
                document_title=validated_metadata.document_title,
                grade=validated_metadata.grade,
                subject=validated_metadata.subject,
                dataset_tier=dup.existing_record.dataset_tier,
                collection_name=collection_name,
                file_hash=file_hash,
                document_version=dup.existing_record.document_version,
                embedding_provider=dup.existing_record.embedding_provider,
                embedding_model=dup.existing_record.embedding_model,
                embedding_dimension=dup.existing_record.embedding_dimension,
                total_pages=total_pages,
                total_chunks=len(chunks),
                embedded_vectors=0,
                indexed_vectors=dup.existing_record.indexed_vectors,
                skipped_duplicates=len(chunks),
                token_count_source="local_hf_tokenizer_estimate",
                gemini_native_token_counts_checked=False,
                processing_duration_ms=elapsed_ms,
                registry_status=dup.existing_record.ingestion_status,
                warnings=[dup.message, *base_warnings],
                other_grade_matches=dup.other_grade_matches,
                changed_reasons=dup.changed_reasons,
                prepared_filter_summary=prepared_filter_summary,
            )

        is_replacement = False
        previous_version: int | None = None
        target_version = 1

        if dup.status in (
            "content_changed_requires_update",
            "config_changed_requires_update",
        ):
            if not replace:
                raise IngestionError(
                    code="DOCUMENT_REQUIRES_REPLACE",
                    message=dup.message,
                )
            assert dup.existing_record is not None
            is_replacement = True
            previous_version = dup.existing_record.document_version
            target_version = previous_version + 1
        elif dup.existing_record is not None and dup.existing_record.ingestion_status == "failed":
            target_version = dup.existing_record.document_version

        try:
            embedder = self._get_embedder()
        except EmbeddingError as exc:
            raise IngestionError(
                code=exc.code,
                message=_sanitize_error_message(exc),
            ) from exc

        vector_store, owns_store = self._get_vector_store()
        attempt_id = str(uuid.uuid4())
        written_point_ids: list[str] = []
        rollback_performed = False
        rollback_details: str | None = None
        registry_committed = False

        try:
            # Verify grade collection exists and is dimension/model compatible before writing state.
            vector_store._require_compatible_collection(validated_metadata.grade)

            self.registry.begin_ingestion(
                attempt_id=attempt_id,
                metadata=validated_metadata,
                source_filename=source_filename,
                file_hash=file_hash,
                document_version=target_version,
                embedding_provider=embedder.provider_name,
                embedding_model=embedder.model_name,
                embedding_dimension=embedder.dimension,
                processing_configuration=processing_cfg,
                is_replacement=is_replacement,
            )

            # Verify native embedding model token limit before sending documents to embed API.
            gemini_native_checked = False
            token_count_source = "local_hf_tokenizer_estimate"
            if hasattr(embedder, "count_tokens"):
                for chunk in chunks:
                    native_tokens = embedder.count_tokens(chunk.text)
                    if native_tokens > self.settings.GEMINI_EMBEDDING_MAX_INPUT_TOKENS:
                        raise IngestionError(
                            code="CHUNK_EXCEEDS_EMBEDDING_LIMIT",
                            message=(
                                f"Chunk {chunk.chunk_index} ({native_tokens} tokens) exceeds embedding model limit "
                                f"({self.settings.GEMINI_EMBEDDING_MAX_INPUT_TOKENS})."
                            ),
                        )
                gemini_native_checked = True
                token_count_source = (
                    "gemini_native"
                    if embedder.provider_name == "gemini"
                    else "provider_count_tokens"
                )

            # Batch embed and stage vectors with is_active=False for atomic cutover.
            batch_size = self.settings.EMBEDDING_BATCH_SIZE
            total_embedded = 0
            total_skipped = 0
            batch_title = f"{validated_metadata.document_title} | {validated_metadata.grade} | {validated_metadata.subject}"

            for start in range(0, len(chunks), batch_size):
                batch_chunks = chunks[start : start + batch_size]
                batch_texts = [chunk.text for chunk in batch_chunks]
                batch_embeddings = embedder.embed_documents(
                    batch_texts,
                    batch_size=batch_size,
                    title=batch_title,
                )
                if len(batch_embeddings) != len(batch_chunks):
                    raise IngestionError(
                        code="PARTIAL_EMBEDDING_FAILURE",
                        message=(
                            f"Embedding count mismatch ({len(batch_embeddings)} != {len(batch_chunks)}) "
                            "on batch upload."
                        ),
                    )
                total_embedded += len(batch_embeddings)

                upsert_res = vector_store.upsert_chunks(
                    grade=validated_metadata.grade,
                    chunks=batch_chunks,
                    embeddings=batch_embeddings,
                    embedding_provider=embedder.provider_name,
                    embedding_model=embedder.model_name,
                    document_version=target_version,
                    is_active=False,
                    ingestion_attempt_id=attempt_id,
                )
                total_skipped += upsert_res.skipped_duplicates
                if upsert_res.point_ids:
                    written_point_ids.extend(upsert_res.point_ids)
                    self.registry.update_attempt_points(attempt_id, upsert_res.point_ids)

            verified_count = vector_store.count_document_points(
                grade=validated_metadata.grade,
                document_id=validated_metadata.document_id,
                document_version=target_version,
            )
            if verified_count != len(chunks):
                raise IngestionError(
                    code="VECTOR_COUNT_VERIFICATION_FAILED",
                    message=(
                        f"Expected {len(chunks)} indexed vectors for version {target_version}, "
                        f"verified {verified_count}."
                    ),
                )

            vector_store.activate_document_version(
                grade=validated_metadata.grade,
                document_id=validated_metadata.document_id,
                document_version=target_version,
            )

            active_verified_count = vector_store.count_document_points(
                grade=validated_metadata.grade,
                document_id=validated_metadata.document_id,
                document_version=target_version,
                active_only=True,
            )
            if active_verified_count != len(chunks):
                raise IngestionError(
                    code="VECTOR_ACTIVATION_VERIFICATION_FAILED",
                    message=(
                        f"Expected {len(chunks)} active vectors for version {target_version}, "
                        f"verified {active_verified_count}."
                    ),
                )

            # Durably commit the replacement/new version in SQLite BEFORE retiring/deleting the prior version.
            completed_record = self.registry.complete_ingestion(
                attempt_id=attempt_id,
                grade=validated_metadata.grade,
                document_id=validated_metadata.document_id,
                total_pages=total_pages,
                total_chunks=len(chunks),
                indexed_vectors=active_verified_count,
                previous_version_to_cleanup=previous_version if is_replacement else None,
            )
            registry_committed = True

            warnings = [*base_warnings]
            if dup.other_grade_matches:
                warnings.append(dup.message)

            if is_replacement and previous_version is not None:
                try:
                    vector_store.delete_document_version(
                        grade=validated_metadata.grade,
                        document_id=validated_metadata.document_id,
                        document_version=previous_version,
                    )
                    self.registry.clear_pending_cleanup(
                        grade=validated_metadata.grade,
                        document_id=validated_metadata.document_id,
                    )
                    completed_record = (
                        self.registry.get_document(
                            validated_metadata.grade,
                            validated_metadata.document_id,
                        )
                        or completed_record
                    )
                except Exception as cleanup_exc:
                    warnings.append(
                        f"Replacement v{target_version} durably committed, but deferred cleanup of previous "
                        f"v{previous_version} is queued for reconciliation: {_sanitize_error_message(cleanup_exc)}"
                    )

            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)

            return IngestionReport(
                success=True,
                action="replaced" if is_replacement else "ingested",
                document_id=validated_metadata.document_id,
                document_title=validated_metadata.document_title,
                grade=validated_metadata.grade,
                subject=validated_metadata.subject,
                dataset_tier=completed_record.dataset_tier,
                collection_name=collection_name,
                file_hash=file_hash,
                document_version=completed_record.document_version,
                embedding_provider=embedder.provider_name,
                embedding_model=embedder.model_name,
                embedding_dimension=embedder.dimension,
                total_pages=total_pages,
                total_chunks=len(chunks),
                embedded_vectors=total_embedded,
                indexed_vectors=completed_record.indexed_vectors,
                skipped_duplicates=total_skipped,
                token_count_source=token_count_source,  # type: ignore[arg-type]
                gemini_native_token_counts_checked=gemini_native_checked,
                processing_duration_ms=elapsed_ms,
                registry_status=completed_record.ingestion_status,
                warnings=warnings,
                other_grade_matches=dup.other_grade_matches,
                changed_reasons=dup.changed_reasons,
                prepared_filter_summary=prepared_filter_summary,
            )
        except (IngestionError, EmbeddingError, VectorStoreError, DocumentRegistryError, Exception) as exc:
            err_msg = _sanitize_error_message(exc)
            rollback_notes: list[str] = []

            if not registry_committed:
                try:
                    if written_point_ids:
                        deleted = vector_store.delete_point_ids(
                            grade=validated_metadata.grade,
                            point_ids=written_point_ids,
                        )
                        rollback_notes.append(f"deleted {deleted} partial point(s)")
                        rollback_performed = True
                    remaining_new = vector_store.count_document_points(
                        grade=validated_metadata.grade,
                        document_id=validated_metadata.document_id,
                        document_version=target_version,
                    )
                    if remaining_new > 0:
                        vector_store.delete_document_version(
                            grade=validated_metadata.grade,
                            document_id=validated_metadata.document_id,
                            document_version=target_version,
                        )
                        rollback_notes.append(
                            f"removed {remaining_new} staged v{target_version} point(s)"
                        )
                        rollback_performed = True
                except Exception as rollback_exc:
                    rollback_notes.append(
                        f"vector rollback warning: {_sanitize_error_message(rollback_exc)}"
                    )

                try:
                    self.registry.fail_or_rollback_ingestion(
                        attempt_id=attempt_id,
                        grade=validated_metadata.grade,
                        document_id=validated_metadata.document_id,
                        error_summary=err_msg,
                        restore_previous_if_available=True,
                    )
                    if is_replacement:
                        rollback_notes.append(
                            f"restored registry to completed v{previous_version}"
                        )
                        rollback_performed = True
                    else:
                        rollback_notes.append("recorded failed registry status")
                except Exception as reg_exc:
                    rollback_notes.append(
                        f"registry rollback warning: {_sanitize_error_message(reg_exc)}"
                    )

            rollback_details = "; ".join(rollback_notes) if rollback_notes else None
            code = getattr(exc, "code", "INGESTION_FAILED")
            raise IngestionError(
                code=code,
                message=err_msg,
                rollback_performed=rollback_performed,
                rollback_details=rollback_details,
            ) from exc
        finally:
            if owns_store:
                vector_store.close()

    def reconcile_interrupted_ingestions(self) -> list[dict[str, Any]]:
        """Recover interrupted `processing`/`updating`/`deleting` states consistently."""
        actions: list[dict[str, Any]] = []
        vector_store, owns_store = self._get_vector_store()
        try:
            for attempt in self.registry.list_interrupted_attempts():
                removed = 0
                if attempt.point_ids:
                    removed += vector_store.delete_point_ids(
                        grade=attempt.grade,
                        point_ids=attempt.point_ids,
                    )
                vector_store.delete_document_version(
                    grade=attempt.grade,
                    document_id=attempt.document_id,
                    document_version=attempt.document_version,
                )
                restored = self.registry.fail_or_rollback_ingestion(
                    attempt_id=attempt.attempt_id,
                    grade=attempt.grade,
                    document_id=attempt.document_id,
                    error_summary=(
                        "Recovered interrupted ingestion attempt and rolled back partial vectors."
                    ),
                    restore_previous_if_available=True,
                )
                actions.append(
                    {
                        "type": "attempt_rollback",
                        "attempt_id": attempt.attempt_id,
                        "grade": attempt.grade,
                        "document_id": attempt.document_id,
                        "document_version": attempt.document_version,
                        "removed_point_ids": removed,
                        "resulting_status": restored.ingestion_status if restored else None,
                    }
                )

            for doc_record, cleanup_version in self.registry.list_documents_pending_cleanup():
                vector_store.delete_document_version(
                    grade=doc_record.grade,
                    document_id=doc_record.document_id,
                    document_version=cleanup_version,
                )
                remaining_old = vector_store.count_document_points(
                    grade=doc_record.grade,
                    document_id=doc_record.document_id,
                    document_version=cleanup_version,
                )
                if remaining_old == 0:
                    self.registry.clear_pending_cleanup(
                        grade=doc_record.grade,
                        document_id=doc_record.document_id,
                    )
                    actions.append(
                        {
                            "type": "cleaned_superseded_version",
                            "grade": doc_record.grade,
                            "document_id": doc_record.document_id,
                            "cleaned_version": cleanup_version,
                        }
                    )

            for deleting_doc in self.registry.list_documents(status="deleting"):
                vector_store.delete_document(
                    grade=deleting_doc.grade,
                    document_id=deleting_doc.document_id,
                )
                remaining_after_del = vector_store.count_document_points(
                    grade=deleting_doc.grade,
                    document_id=deleting_doc.document_id,
                )
                if remaining_after_del == 0:
                    self.registry.delete_document_record(
                        grade=deleting_doc.grade,
                        document_id=deleting_doc.document_id,
                    )
                    actions.append(
                        {
                            "type": "completed_interrupted_deletion",
                            "grade": deleting_doc.grade,
                            "document_id": deleting_doc.document_id,
                        }
                    )
            return actions
        finally:
            if owns_store:
                vector_store.close()

    def search_trusted_knowledge(
        self,
        *,
        grade: str,
        query_vector: list[float],
        limit: int = 5,
        subject: str | None = None,
        lesson: str | None = None,
        score_threshold: float | None = None,
    ):
        """Query Qdrant enforcing authoritative SQLite registry state and active version isolation."""
        validated_grade = validate_grade(grade)
        authoritative_versions = self.registry.get_authoritative_active_versions(validated_grade)
        vector_store, owns_store = self._get_vector_store()
        try:
            return vector_store.search(
                grade=validated_grade,
                query_vector=query_vector,
                limit=limit,
                subject=subject,
                lesson=lesson,
                score_threshold=score_threshold,
                active_only=True,
                authoritative_versions=authoritative_versions,
            )
        finally:
            if owns_store:
                vector_store.close()

    def delete_document(
        self,
        *,
        grade: str,
        document_id: str,
        confirm: bool = False,
    ) -> DocumentDeleteResult:
        """Delete a single document strictly within the specified grade after explicit confirmation."""
        if not confirm:
            raise IngestionError(
                code="DELETION_CONFIRMATION_REQUIRED",
                message="Explicit confirmation (confirm=True / --confirm) is required to delete a document.",
            )

        validated_grade = validate_grade(grade)
        cleaned_doc_id = (document_id or "").strip()
        if not cleaned_doc_id:
            raise IngestionError(
                code="INVALID_DOCUMENT_ID",
                message="document_id must not be empty.",
            )

        existing = self.registry.get_document(validated_grade, cleaned_doc_id)
        if existing is None:
            raise IngestionError(
                code="DOCUMENT_NOT_FOUND",
                message=f"Document '{cleaned_doc_id}' is not registered in '{validated_grade}'.",
            )

        vector_store, owns_store = self._get_vector_store()
        collection_name = resolve_collection_name(
            validated_grade,
            prefix=vector_store.collection_prefix,
        )
        try:
            self.registry.mark_deleting(grade=validated_grade, document_id=cleaned_doc_id)
            points_before = vector_store.count_points(grade=validated_grade)
            doc_points_before = vector_store.count_document_points(
                grade=validated_grade,
                document_id=cleaned_doc_id,
            )

            vector_store.delete_document(grade=validated_grade, document_id=cleaned_doc_id)

            remaining_doc_points = vector_store.count_document_points(
                grade=validated_grade,
                document_id=cleaned_doc_id,
            )
            if remaining_doc_points != 0:
                raise IngestionError(
                    code="DELETION_VERIFICATION_FAILED",
                    message=(
                        f"Expected 0 remaining points for '{cleaned_doc_id}' in '{validated_grade}', "
                        f"found {remaining_doc_points}."
                    ),
                )

            points_after = vector_store.count_points(grade=validated_grade)
            removed_record = self.registry.delete_document_record(
                grade=validated_grade,
                document_id=cleaned_doc_id,
            )

            return DocumentDeleteResult(
                success=True,
                document_id=cleaned_doc_id,
                grade=validated_grade,
                collection_name=collection_name,
                deleted_vectors_expected=doc_points_before,
                collection_points_before=points_before,
                collection_points_after=points_after,
                registry_record_removed=removed_record,
                message=(
                    f"Deleted '{cleaned_doc_id}' from '{validated_grade}' ({collection_name}); "
                    f"collection points went from {points_before} to {points_after}."
                ),
            )
        finally:
            if owns_store:
                vector_store.close()
