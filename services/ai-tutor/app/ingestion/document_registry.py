"""Persistent local SQLite document registry with an abstract backend boundary.

This module implements Phase 4 persistent tracking for ingested curriculum
documents per `(grade, document_id)` while defining an abstract `DocumentRegistry`
interface so future AWS deployments can swap in PostgreSQL or MongoDB cleanly.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any

from app.config import Settings, get_settings
from app.rag.collections import validate_grade
from app.schemas.ingestion import (
    DocumentRegistryRecord,
    IngestionAttemptRecord,
    IngestionStatus,
)
from app.schemas.knowledge import DatasetTier, DocumentMetadataInput, GradeId

VALID_DATASET_TIERS: tuple[DatasetTier, ...] = ("production", "development", "test")

_SERVICE_ROOT = Path(__file__).resolve().parents[2]


class DocumentRegistryError(Exception):
    """Raised on registry configuration, persistence, or state transition errors."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def resolve_registry_path(raw_path: str) -> Path:
    """Resolve DOCUMENT_REGISTRY_PATH portably relative to services/ai-tutor when relative."""
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate
    return (_SERVICE_ROOT / candidate).resolve()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class DocumentRegistry(ABC):
    """Abstract repository interface for document ingestion metadata & audit attempts.

    Future production AWS deployments can replace `SQLiteDocumentRegistry` with
    a PostgreSQL or MongoDB implementation adhering to this interface without
    changing the ingestion service or vector store logic.
    """

    @abstractmethod
    def get_document(self, grade: GradeId, document_id: str) -> DocumentRegistryRecord | None:
        """Fetch a single registry record scoped strictly to (grade, document_id)."""

    @abstractmethod
    def list_documents(
        self,
        *,
        grade: GradeId | None = None,
        subject: str | None = None,
        status: IngestionStatus | None = None,
    ) -> list[DocumentRegistryRecord]:
        """List registered documents with optional grade, subject, and status filters."""

    @abstractmethod
    def find_by_file_hash(self, file_hash: str) -> list[DocumentRegistryRecord]:
        """Find all records matching a file SHA-256 hash across grades for audit/reporting."""

    @abstractmethod
    def get_status_counts(self) -> dict[str, int]:
        """Return counts grouped by ingestion_status for health/readiness reporting."""

    @abstractmethod
    def get_authoritative_active_versions(self, grade: GradeId) -> dict[str, int]:
        """Return authoritative `{document_id: document_version}` allowed for retrieval in `grade`."""

    @abstractmethod
    def begin_ingestion(
        self,
        *,
        attempt_id: str,
        metadata: DocumentMetadataInput,
        source_filename: str,
        file_hash: str,
        document_version: int,
        embedding_provider: str,
        embedding_model: str,
        embedding_dimension: int,
        processing_configuration: dict[str, Any],
        is_replacement: bool,
    ) -> DocumentRegistryRecord:
        """Record start of an ingestion or replacement attempt (`processing` or `updating`)."""

    @abstractmethod
    def update_attempt_points(self, attempt_id: str, point_ids: list[str]) -> None:
        """Persist vector point IDs written during an attempt to support crash recovery."""

    @abstractmethod
    def complete_ingestion(
        self,
        *,
        attempt_id: str,
        grade: GradeId,
        document_id: str,
        total_pages: int,
        total_chunks: int,
        indexed_vectors: int,
        previous_version_to_cleanup: int | None = None,
    ) -> DocumentRegistryRecord:
        """Durably commit new version in registry BEFORE deleting previous Qdrant version."""

    @abstractmethod
    def clear_pending_cleanup(self, *, grade: GradeId, document_id: str) -> None:
        """Clear `pending_cleanup_version` after the retired Qdrant version has been deleted."""

    @abstractmethod
    def list_documents_pending_cleanup(self) -> list[tuple[DocumentRegistryRecord, int]]:
        """List completed documents whose superseded Qdrant version still awaits cleanup."""

    @abstractmethod
    def fail_or_rollback_ingestion(
        self,
        *,
        attempt_id: str,
        grade: GradeId,
        document_id: str,
        error_summary: str,
        restore_previous_if_available: bool = True,
    ) -> DocumentRegistryRecord | None:
        """Record failure and restore previous completed version snapshot when replacing."""

    @abstractmethod
    def list_interrupted_attempts(self) -> list[IngestionAttemptRecord]:
        """Return attempts still marked `processing` or `updating` after an abnormal exit."""

    @abstractmethod
    def mark_attempt_status(
        self,
        *,
        attempt_id: str,
        status: str,
        error_summary: str | None = None,
    ) -> None:
        """Update an ingestion attempt audit status."""

    @abstractmethod
    def mark_deleting(self, *, grade: GradeId, document_id: str) -> DocumentRegistryRecord:
        """Transition a registered document to `deleting` before Qdrant removal."""

    @abstractmethod
    def delete_document_record(self, *, grade: GradeId, document_id: str) -> bool:
        """Remove the registry record after vectors have been removed from Qdrant."""


class SQLiteDocumentRegistry(DocumentRegistry):
    """Local persistent SQLite implementation of `DocumentRegistry`."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        settings: Settings | None = None,
        create_if_missing: bool = True,
    ) -> None:
        active = settings or get_settings()
        self.settings = active
        if db_path is not None:
            resolved = Path(db_path)
            if not resolved.is_absolute():
                resolved = (_SERVICE_ROOT / resolved).resolve()
            self.db_path = resolved
        else:
            self.db_path = resolve_registry_path(active.DOCUMENT_REGISTRY_PATH)

        if create_if_missing or self.db_path.exists():
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    grade TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    document_title TEXT NOT NULL,
                    source_filename TEXT NOT NULL,
                    file_hash TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    chapter TEXT NOT NULL,
                    lesson TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    dataset_tier TEXT NOT NULL DEFAULT 'production',
                    dataset_tier_verified INTEGER NOT NULL DEFAULT 0,
                    document_version INTEGER NOT NULL,
                    embedding_provider TEXT NOT NULL,
                    embedding_model TEXT NOT NULL,
                    embedding_dimension INTEGER NOT NULL,
                    processing_configuration_json TEXT NOT NULL,
                    total_pages INTEGER NOT NULL DEFAULT 0,
                    total_chunks INTEGER NOT NULL DEFAULT 0,
                    indexed_vectors INTEGER NOT NULL DEFAULT 0,
                    ingestion_status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    error_summary TEXT,
                    previous_completed_json TEXT,
                    pending_cleanup_version INTEGER DEFAULT NULL,
                    PRIMARY KEY (grade, document_id)
                );

                CREATE INDEX IF NOT EXISTS idx_documents_grade_status
                    ON documents (grade, ingestion_status);
                CREATE INDEX IF NOT EXISTS idx_documents_file_hash
                    ON documents (file_hash);

                CREATE TABLE IF NOT EXISTS ingestion_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    grade TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    document_version INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    point_ids_json TEXT NOT NULL DEFAULT '[]',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    error_summary TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_attempts_grade_doc
                    ON ingestion_attempts (grade, document_id, status);
                """
            )
            doc_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(documents)").fetchall()
            }
            if "pending_cleanup_version" not in doc_cols:
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN pending_cleanup_version INTEGER DEFAULT NULL"
                )
            if "dataset_tier" not in doc_cols:
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN dataset_tier TEXT NOT NULL DEFAULT 'production'"
                )
            if "dataset_tier_verified" not in doc_cols:
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN dataset_tier_verified INTEGER NOT NULL DEFAULT 0"
                )
            att_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(ingestion_attempts)").fetchall()
            }
            if "metadata_json" not in att_cols:
                conn.execute(
                    "ALTER TABLE ingestion_attempts ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"
                )

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> DocumentRegistryRecord:
        pending_cleanup = (
            int(row["pending_cleanup_version"])
            if "pending_cleanup_version" in row.keys() and row["pending_cleanup_version"] is not None
            else None
        )
        dataset_tier = (
            str(row["dataset_tier"])
            if "dataset_tier" in row.keys() and row["dataset_tier"]
            else "production"
        )
        dataset_tier_verified = (
            bool(int(row["dataset_tier_verified"]))
            if "dataset_tier_verified" in row.keys() and row["dataset_tier_verified"] is not None
            else False
        )
        return DocumentRegistryRecord(
            document_id=row["document_id"],
            document_title=row["document_title"],
            source_filename=row["source_filename"],
            file_hash=row["file_hash"],
            grade=validate_grade(row["grade"]),
            subject=row["subject"],
            chapter=row["chapter"],
            lesson=row["lesson"],
            topic=row["topic"],
            dataset_tier=dataset_tier,  # type: ignore[arg-type]
            dataset_tier_verified=dataset_tier_verified,
            document_version=int(row["document_version"]),
            embedding_provider=row["embedding_provider"],
            embedding_model=row["embedding_model"],
            embedding_dimension=int(row["embedding_dimension"]),
            processing_configuration=json.loads(row["processing_configuration_json"] or "{}"),
            total_pages=int(row["total_pages"]),
            total_chunks=int(row["total_chunks"]),
            indexed_vectors=int(row["indexed_vectors"]),
            ingestion_status=row["ingestion_status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            error_summary=row["error_summary"],
            pending_cleanup_version=pending_cleanup,
        )

    @staticmethod
    def _row_to_attempt(row: sqlite3.Row) -> IngestionAttemptRecord:
        return IngestionAttemptRecord(
            attempt_id=row["attempt_id"],
            grade=validate_grade(row["grade"]),
            document_id=row["document_id"],
            document_version=int(row["document_version"]),
            status=row["status"],
            point_ids=json.loads(row["point_ids_json"] or "[]"),
            error_summary=row["error_summary"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def inspect_readiness(self) -> dict[str, Any]:
        """Read-only readiness inspection distinguishing configured, initialized, and accessible."""
        configured = bool(str(self.db_path).strip())
        if not self.db_path.exists():
            return {
                "configured": configured,
                "initialized": False,
                "accessible": False,
                "database_exists": False,
                "schema_initialized": False,
                "total_documents": 0,
                "counts_by_status": {},
                "interrupted_attempts": 0,
                "pending_cleanup_documents": 0,
                "error": None,
            }

        try:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=3.0)
            conn.row_factory = sqlite3.Row
            try:
                tables = {
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                schema_ok = {"documents", "ingestion_attempts"}.issubset(tables)
                if not schema_ok:
                    return {
                        "configured": configured,
                        "initialized": False,
                        "accessible": True,
                        "database_exists": True,
                        "schema_initialized": False,
                        "total_documents": 0,
                        "counts_by_status": {},
                        "interrupted_attempts": 0,
                        "pending_cleanup_documents": 0,
                        "error": "SQLite database exists but registry schema is uninitialized.",
                    }

                status_rows = conn.execute(
                    "SELECT ingestion_status, COUNT(*) AS cnt FROM documents GROUP BY ingestion_status"
                ).fetchall()
                counts = {str(r["ingestion_status"]): int(r["cnt"]) for r in status_rows}
                doc_cols = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(documents)").fetchall()
                }
                has_tier_col = "dataset_tier" in doc_cols
                has_verified_col = "dataset_tier_verified" in doc_cols
                allowed_tiers = set(self.settings.allowed_dataset_tiers())
                require_verified = self.settings.require_verified_production_dataset_tier
                tier_counts: dict[str, int] = {}
                active_total = 0
                active_allowed = 0
                active_production = 0
                active_development = 0
                active_test = 0
                unverified_legacy = 0
                if has_tier_col:
                    select_cols = (
                        "dataset_tier, dataset_tier_verified"
                        if has_verified_col
                        else "dataset_tier, 0 AS dataset_tier_verified"
                    )
                    active_rows = conn.execute(
                        f"SELECT {select_cols} FROM documents WHERE ingestion_status IN ('completed', 'updating')"
                    ).fetchall()
                    for row in active_rows:
                        active_total += 1
                        tier_val = str(row["dataset_tier"] or "").strip()
                        tier_key = tier_val if tier_val in VALID_DATASET_TIERS else "unknown"
                        tier_counts[tier_key] = tier_counts.get(tier_key, 0) + 1
                        verified_flag = bool(int(row["dataset_tier_verified"] or 0))
                        if tier_val == "production" and verified_flag:
                            active_production += 1
                        elif tier_val == "development":
                            active_development += 1
                        elif tier_val == "test":
                            active_test += 1
                        if tier_val not in VALID_DATASET_TIERS or (
                            tier_val == "production" and not verified_flag
                        ):
                            unverified_legacy += 1
                        if tier_val in VALID_DATASET_TIERS and tier_val in allowed_tiers:
                            if not require_verified or verified_flag:
                                active_allowed += 1
                interrupted_cnt = int(
                    conn.execute(
                        "SELECT COUNT(*) AS cnt FROM ingestion_attempts WHERE status IN ('processing', 'updating')"
                    ).fetchone()["cnt"]
                )
                cleanup_cnt = int(
                    conn.execute(
                        "SELECT COUNT(*) AS cnt FROM documents WHERE pending_cleanup_version IS NOT NULL"
                    ).fetchone()["cnt"]
                )
                return {
                    "configured": configured,
                    "initialized": True,
                    "accessible": True,
                    "database_exists": True,
                    "schema_initialized": True,
                    "total_documents": sum(counts.values()),
                    "counts_by_status": counts,
                    "active_documents_total": active_total,
                    "active_allowed_documents": active_allowed,
                    "active_production_documents": active_production,
                    "active_development_documents": active_development,
                    "active_test_documents": active_test,
                    "unverified_legacy_documents": unverified_legacy,
                    "counts_by_dataset_tier": tier_counts,
                    "allowed_dataset_tiers": list(self.settings.allowed_dataset_tiers()),
                    "interrupted_attempts": interrupted_cnt,
                    "pending_cleanup_documents": cleanup_cnt,
                    "error": None,
                }
            finally:
                conn.close()
        except Exception as exc:
            return {
                "configured": configured,
                "initialized": False,
                "accessible": False,
                "database_exists": True,
                "schema_initialized": False,
                "total_documents": 0,
                "counts_by_status": {},
                "interrupted_attempts": 0,
                "pending_cleanup_documents": 0,
                "error": str(exc),
            }

    def get_document(self, grade: GradeId, document_id: str) -> DocumentRegistryRecord | None:
        validated_grade = validate_grade(grade)
        cleaned_doc_id = (document_id or "").strip()
        if not cleaned_doc_id or not self.db_path.exists():
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, cleaned_doc_id),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_documents(
        self,
        *,
        grade: GradeId | None = None,
        subject: str | None = None,
        status: IngestionStatus | None = None,
    ) -> list[DocumentRegistryRecord]:
        if not self.db_path.exists():
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if grade is not None:
            clauses.append("grade = ?")
            params.append(validate_grade(grade))
        if subject is not None:
            clauses.append("subject = ?")
            params.append(subject.strip().lower())
        if status is not None:
            clauses.append("ingestion_status = ?")
            params.append(status)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM documents {where_sql} ORDER BY grade ASC, document_id ASC",
                params,
            ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def find_by_file_hash(self, file_hash: str) -> list[DocumentRegistryRecord]:
        if not self.db_path.exists():
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM documents WHERE file_hash = ? ORDER BY grade ASC, document_id ASC",
                (file_hash,),
            ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def get_status_counts(self) -> dict[str, int]:
        if not self.db_path.exists():
            return {}
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT ingestion_status, COUNT(*) AS cnt FROM documents GROUP BY ingestion_status"
            ).fetchall()
        return {str(row["ingestion_status"]): int(row["cnt"]) for row in rows}

    def _query_authoritative_active_docs(
        self,
        grade: GradeId,
        *,
        allowed_dataset_tiers: Sequence[DatasetTier] | None = None,
        require_verified_tier: bool | None = None,
    ) -> list[tuple[str, int, DatasetTier]]:
        """Query committed/updating active documents enforcing positive dataset_tier allowlist."""
        validated_grade = validate_grade(grade)
        if not self.db_path.exists():
            return []
        effective_tiers = tuple(
            tier
            for tier in (
                allowed_dataset_tiers
                if allowed_dataset_tiers is not None
                else self.settings.allowed_dataset_tiers()
            )
            if tier in VALID_DATASET_TIERS
        )
        if not effective_tiers:
            return []
        must_verify = (
            self.settings.require_verified_production_dataset_tier
            if require_verified_tier is None
            else bool(require_verified_tier)
        )
        with self._connect() as conn:
            doc_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(documents)").fetchall()
            }
            if "dataset_tier" not in doc_cols:
                # Fail closed: unclassified legacy table without dataset_tier cannot serve queries.
                return []
            verified_expr = (
                "dataset_tier_verified"
                if "dataset_tier_verified" in doc_cols
                else "0 AS dataset_tier_verified"
            )
            placeholders = ", ".join("?" for _ in effective_tiers)
            rows = conn.execute(
                f"""
                SELECT document_id, document_version, dataset_tier, {verified_expr}
                FROM documents
                WHERE grade = ?
                  AND ingestion_status IN ('completed', 'updating')
                  AND dataset_tier IN ({placeholders})
                """,
                (validated_grade, *effective_tiers),
            ).fetchall()

        results: list[tuple[str, int, DatasetTier]] = []
        for row in rows:
            tier_val = str(row["dataset_tier"] or "").strip()
            if tier_val not in VALID_DATASET_TIERS or tier_val not in effective_tiers:
                continue
            verified_flag = bool(int(row["dataset_tier_verified"] or 0))
            if must_verify and not verified_flag:
                continue
            results.append((str(row["document_id"]), int(row["document_version"]), tier_val))  # type: ignore[arg-type]
        return results

    def get_authoritative_active_versions(
        self,
        grade: GradeId,
        *,
        allowed_dataset_tiers: Sequence[DatasetTier] | None = None,
        require_verified_tier: bool | None = None,
    ) -> dict[str, int]:
        """Return `{document_id: document_version}` for trusted, tier-allowed active documents in `grade`.

        Documents with `processing`, `failed`, or `deleting` status, disallowed `dataset_tier`,
        missing/unknown tier metadata, or unverified legacy `'production'` defaults are excluded
        fail-closed. Documents in `updating` retain their previously committed valid
        `document_version` until replacement completes durably.
        """
        docs = self._query_authoritative_active_docs(
            grade,
            allowed_dataset_tiers=allowed_dataset_tiers,
            require_verified_tier=require_verified_tier,
        )
        return {doc_id: doc_ver for doc_id, doc_ver, _ in docs}

    def get_authoritative_active_tiers(
        self,
        grade: GradeId,
        *,
        allowed_dataset_tiers: Sequence[DatasetTier] | None = None,
        require_verified_tier: bool | None = None,
    ) -> dict[str, DatasetTier]:
        """Return `{document_id: dataset_tier}` for trusted, tier-allowed active documents in `grade`."""
        docs = self._query_authoritative_active_docs(
            grade,
            allowed_dataset_tiers=allowed_dataset_tiers,
            require_verified_tier=require_verified_tier,
        )
        return {doc_id: doc_tier for doc_id, _, doc_tier in docs}

    def approve_document_dataset_tier(
        self,
        *,
        grade: GradeId,
        document_id: str,
        dataset_tier: DatasetTier,
    ) -> DocumentRegistryRecord:
        """Explicitly verify and classify an existing registry record's `dataset_tier`."""
        validated_grade = validate_grade(grade)
        if dataset_tier not in VALID_DATASET_TIERS:
            raise DocumentRegistryError(
                code="INVALID_DATASET_TIER",
                message=f"Unsupported dataset_tier '{dataset_tier}'.",
            )
        cleaned_doc_id = (document_id or "").strip()
        now = _utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE documents
                SET dataset_tier = ?, dataset_tier_verified = 1, updated_at = ?
                WHERE grade = ? AND document_id = ?
                """,
                (dataset_tier, now, validated_grade, cleaned_doc_id),
            )
            if cursor.rowcount == 0:
                raise DocumentRegistryError(
                    code="DOCUMENT_NOT_FOUND",
                    message=f"Document '{cleaned_doc_id}' not found in '{validated_grade}'.",
                )
            row = conn.execute(
                "SELECT * FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, cleaned_doc_id),
            ).fetchone()
        assert row is not None
        return self._row_to_record(row)

    def begin_ingestion(
        self,
        *,
        attempt_id: str,
        metadata: DocumentMetadataInput,
        source_filename: str,
        file_hash: str,
        document_version: int,
        embedding_provider: str,
        embedding_model: str,
        embedding_dimension: int,
        processing_configuration: dict[str, Any],
        is_replacement: bool,
        approve_production: bool = False,
    ) -> DocumentRegistryRecord:
        now = _utc_now_iso()
        validated_grade = validate_grade(metadata.grade)
        config_json = json.dumps(processing_configuration, sort_keys=True)
        initial_status: IngestionStatus = "updating" if is_replacement else "processing"
        tier_explicit = "dataset_tier" in metadata.model_fields_set
        if metadata.dataset_tier == "production":
            tier_verified_int = 1 if (approve_production and tier_explicit) else 0
        elif tier_explicit and metadata.dataset_tier in ("development", "test"):
            tier_verified_int = 1
        else:
            tier_verified_int = 0
        candidate_meta_json = json.dumps(
            {
                "document_title": metadata.document_title,
                "source_filename": source_filename,
                "file_hash": file_hash,
                "subject": metadata.subject,
                "chapter": metadata.chapter,
                "lesson": metadata.lesson,
                "topic": metadata.topic,
                "dataset_tier": metadata.dataset_tier,
                "dataset_tier_verified": bool(tier_verified_int),
                "document_version": document_version,
                "embedding_provider": embedding_provider,
                "embedding_model": embedding_model,
                "embedding_dimension": embedding_dimension,
                "processing_configuration": processing_configuration,
            },
            sort_keys=True,
        )

        with self._connect() as conn:
            existing_row = conn.execute(
                "SELECT * FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, metadata.document_id),
            ).fetchone()

            if existing_row is not None and existing_row["ingestion_status"] in ("processing", "updating", "deleting"):
                raise DocumentRegistryError(
                    code="INGESTION_IN_PROGRESS",
                    message=(
                        f"Document '{metadata.document_id}' in '{validated_grade}' is currently in status "
                        f"'{existing_row['ingestion_status']}'."
                    ),
                )

            if is_replacement and existing_row is not None and existing_row["ingestion_status"] == "completed":
                # Keep currently active valid v(N-1) metadata/version in `documents` while marking `updating`,
                # storing the candidate v(N) payload in `ingestion_attempts.metadata_json` until durable commit!
                prev_snapshot_json = self._row_to_record(existing_row).model_dump_json()
                conn.execute(
                    """
                    UPDATE documents SET
                        ingestion_status = 'updating',
                        updated_at = ?,
                        error_summary = NULL,
                        previous_completed_json = ?
                    WHERE grade = ? AND document_id = ?
                    """,
                    (now, prev_snapshot_json, validated_grade, metadata.document_id),
                )
            else:
                created_at = str(existing_row["created_at"]) if existing_row is not None else now
                conn.execute(
                    """
                    INSERT INTO documents (
                        grade, document_id, document_title, source_filename, file_hash,
                        subject, chapter, lesson, topic, dataset_tier, dataset_tier_verified,
                        document_version,
                        embedding_provider, embedding_model, embedding_dimension,
                        processing_configuration_json, total_pages, total_chunks,
                        indexed_vectors, ingestion_status, created_at, updated_at,
                        error_summary, previous_completed_json, pending_cleanup_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?, ?, NULL, NULL, NULL)
                    ON CONFLICT(grade, document_id) DO UPDATE SET
                        document_title = excluded.document_title,
                        source_filename = excluded.source_filename,
                        file_hash = excluded.file_hash,
                        subject = excluded.subject,
                        chapter = excluded.chapter,
                        lesson = excluded.lesson,
                        topic = excluded.topic,
                        dataset_tier = excluded.dataset_tier,
                        dataset_tier_verified = excluded.dataset_tier_verified,
                        document_version = excluded.document_version,
                        embedding_provider = excluded.embedding_provider,
                        embedding_model = excluded.embedding_model,
                        embedding_dimension = excluded.embedding_dimension,
                        processing_configuration_json = excluded.processing_configuration_json,
                        total_pages = 0,
                        total_chunks = 0,
                        indexed_vectors = 0,
                        ingestion_status = excluded.ingestion_status,
                        updated_at = excluded.updated_at,
                        error_summary = NULL,
                        previous_completed_json = NULL,
                        pending_cleanup_version = NULL
                    """,
                    (
                        validated_grade,
                        metadata.document_id,
                        metadata.document_title,
                        source_filename,
                        file_hash,
                        metadata.subject,
                        metadata.chapter,
                        metadata.lesson,
                        metadata.topic,
                        metadata.dataset_tier,
                        tier_verified_int,
                        document_version,
                        embedding_provider,
                        embedding_model,
                        embedding_dimension,
                        config_json,
                        initial_status,
                        created_at,
                        now,
                    ),
                )

            conn.execute(
                """
                INSERT INTO ingestion_attempts (
                    attempt_id, grade, document_id, document_version, status,
                    point_ids_json, metadata_json, error_summary, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '[]', ?, NULL, ?, ?)
                """,
                (
                    attempt_id,
                    validated_grade,
                    metadata.document_id,
                    document_version,
                    initial_status,
                    candidate_meta_json,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, metadata.document_id),
            ).fetchone()
        assert row is not None
        return self._row_to_record(row)

    def update_attempt_points(self, attempt_id: str, point_ids: list[str]) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT point_ids_json FROM ingestion_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            existing_ids: list[str] = json.loads(row["point_ids_json"]) if row else []
            merged = list(dict.fromkeys([*existing_ids, *point_ids]))
            conn.execute(
                "UPDATE ingestion_attempts SET point_ids_json = ?, updated_at = ? WHERE attempt_id = ?",
                (json.dumps(merged), now, attempt_id),
            )

    def complete_ingestion(
        self,
        *,
        attempt_id: str,
        grade: GradeId,
        document_id: str,
        total_pages: int,
        total_chunks: int,
        indexed_vectors: int,
        previous_version_to_cleanup: int | None = None,
    ) -> DocumentRegistryRecord:
        now = _utc_now_iso()
        validated_grade = validate_grade(grade)
        with self._connect() as conn:
            attempt_row = conn.execute(
                "SELECT document_version, metadata_json FROM ingestion_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            candidate_meta = (
                json.loads(attempt_row["metadata_json"] or "{}")
                if attempt_row is not None
                else {}
            )

            if candidate_meta:
                candidate_tier = str(candidate_meta.get("dataset_tier", "production"))
                # Explicit approval metadata is preserved; unapproved production remains unverified (0).
                candidate_verified = (
                    1
                    if bool(candidate_meta.get("dataset_tier_verified", False))
                    else (1 if candidate_tier in ("development", "test") else 0)
                )
                conn.execute(
                    """
                    UPDATE documents SET
                        document_title = ?,
                        source_filename = ?,
                        file_hash = ?,
                        subject = ?,
                        chapter = ?,
                        lesson = ?,
                        topic = ?,
                        dataset_tier = ?,
                        dataset_tier_verified = ?,
                        document_version = ?,
                        embedding_provider = ?,
                        embedding_model = ?,
                        embedding_dimension = ?,
                        processing_configuration_json = ?,
                        total_pages = ?,
                        total_chunks = ?,
                        indexed_vectors = ?,
                        ingestion_status = 'completed',
                        updated_at = ?,
                        error_summary = NULL,
                        previous_completed_json = NULL,
                        pending_cleanup_version = ?
                    WHERE grade = ? AND document_id = ?
                    """,
                    (
                        candidate_meta["document_title"],
                        candidate_meta["source_filename"],
                        candidate_meta["file_hash"],
                        candidate_meta["subject"],
                        candidate_meta["chapter"],
                        candidate_meta["lesson"],
                        candidate_meta["topic"],
                        candidate_tier,
                        candidate_verified,
                        int(candidate_meta["document_version"]),
                        candidate_meta["embedding_provider"],
                        candidate_meta["embedding_model"],
                        int(candidate_meta["embedding_dimension"]),
                        json.dumps(candidate_meta["processing_configuration"], sort_keys=True),
                        total_pages,
                        total_chunks,
                        indexed_vectors,
                        now,
                        previous_version_to_cleanup,
                        validated_grade,
                        document_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE documents SET
                        total_pages = ?,
                        total_chunks = ?,
                        indexed_vectors = ?,
                        ingestion_status = 'completed',
                        updated_at = ?,
                        error_summary = NULL,
                        previous_completed_json = NULL,
                        pending_cleanup_version = ?
                    WHERE grade = ? AND document_id = ?
                    """,
                    (
                        total_pages,
                        total_chunks,
                        indexed_vectors,
                        now,
                        previous_version_to_cleanup,
                        validated_grade,
                        document_id,
                    ),
                )
            conn.execute(
                "UPDATE ingestion_attempts SET status = 'completed', updated_at = ?, error_summary = NULL WHERE attempt_id = ?",
                (now, attempt_id),
            )
            row = conn.execute(
                "SELECT * FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, document_id),
            ).fetchone()
        if row is None:
            raise DocumentRegistryError(
                code="REGISTRY_RECORD_MISSING",
                message=f"Registry record missing for ({validated_grade}, {document_id}).",
            )
        return self._row_to_record(row)

    def clear_pending_cleanup(self, *, grade: GradeId, document_id: str) -> None:
        validated_grade = validate_grade(grade)
        if not self.db_path.exists():
            return
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE documents
                SET pending_cleanup_version = NULL, updated_at = ?
                WHERE grade = ? AND document_id = ?
                """,
                (_utc_now_iso(), validated_grade, document_id),
            )

    def list_documents_pending_cleanup(self) -> list[tuple[DocumentRegistryRecord, int]]:
        if not self.db_path.exists():
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM documents
                WHERE ingestion_status = 'completed' AND pending_cleanup_version IS NOT NULL
                ORDER BY grade ASC, document_id ASC
                """
            ).fetchall()
        return [
            (self._row_to_record(row), int(row["pending_cleanup_version"]))
            for row in rows
        ]

    def fail_or_rollback_ingestion(
        self,
        *,
        attempt_id: str,
        grade: GradeId,
        document_id: str,
        error_summary: str,
        restore_previous_if_available: bool = True,
    ) -> DocumentRegistryRecord | None:
        now = _utc_now_iso()
        validated_grade = validate_grade(grade)
        with self._connect() as conn:
            att_row = conn.execute(
                "SELECT document_version FROM ingestion_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            failed_version = int(att_row["document_version"]) if att_row else "?"
            conn.execute(
                """
                UPDATE ingestion_attempts
                SET status = 'failed', error_summary = ?, updated_at = ?
                WHERE attempt_id = ?
                """,
                (error_summary, now, attempt_id),
            )
            row = conn.execute(
                "SELECT * FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, document_id),
            ).fetchone()
            if row is None:
                return None

            prev_json = row["previous_completed_json"]
            if restore_previous_if_available and prev_json:
                prev = DocumentRegistryRecord.model_validate_json(prev_json)
                restored_note = (
                    f"Update to version {failed_version} failed and rolled back "
                    f"(previous version {prev.document_version} preserved): {error_summary}"
                )
                conn.execute(
                    """
                    UPDATE documents SET
                        document_title = ?,
                        source_filename = ?,
                        file_hash = ?,
                        subject = ?,
                        chapter = ?,
                        lesson = ?,
                        topic = ?,
                        dataset_tier = ?,
                        dataset_tier_verified = ?,
                        document_version = ?,
                        embedding_provider = ?,
                        embedding_model = ?,
                        embedding_dimension = ?,
                        processing_configuration_json = ?,
                        total_pages = ?,
                        total_chunks = ?,
                        indexed_vectors = ?,
                        ingestion_status = 'completed',
                        created_at = ?,
                        updated_at = ?,
                        error_summary = ?,
                        previous_completed_json = NULL,
                        pending_cleanup_version = NULL
                    WHERE grade = ? AND document_id = ?
                    """,
                    (
                        prev.document_title,
                        prev.source_filename,
                        prev.file_hash,
                        prev.subject,
                        prev.chapter,
                        prev.lesson,
                        prev.topic,
                        prev.dataset_tier,
                        1 if prev.dataset_tier_verified else 0,
                        prev.document_version,
                        prev.embedding_provider,
                        prev.embedding_model,
                        prev.embedding_dimension,
                        json.dumps(prev.processing_configuration, sort_keys=True),
                        prev.total_pages,
                        prev.total_chunks,
                        prev.indexed_vectors,
                        prev.created_at,
                        now,
                        restored_note,
                        validated_grade,
                        document_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE documents SET
                        indexed_vectors = 0,
                        ingestion_status = 'failed',
                        updated_at = ?,
                        error_summary = ?,
                        previous_completed_json = NULL,
                        pending_cleanup_version = NULL
                    WHERE grade = ? AND document_id = ?
                    """,
                    (now, error_summary, validated_grade, document_id),
                )
            updated = conn.execute(
                "SELECT * FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, document_id),
            ).fetchone()
        return self._row_to_record(updated) if updated is not None else None

    def list_interrupted_attempts(self) -> list[IngestionAttemptRecord]:
        if not self.db_path.exists():
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM ingestion_attempts
                WHERE status IN ('processing', 'updating')
                ORDER BY created_at ASC
                """
            ).fetchall()
        return [self._row_to_attempt(row) for row in rows]

    def mark_attempt_status(
        self,
        *,
        attempt_id: str,
        status: str,
        error_summary: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE ingestion_attempts SET status = ?, error_summary = ?, updated_at = ? WHERE attempt_id = ?",
                (status, error_summary, _utc_now_iso(), attempt_id),
            )

    def mark_deleting(self, *, grade: GradeId, document_id: str) -> DocumentRegistryRecord:
        validated_grade = validate_grade(grade)
        now = _utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, document_id),
            ).fetchone()
            if row is None:
                raise DocumentRegistryError(
                    code="DOCUMENT_NOT_FOUND",
                    message=f"Document '{document_id}' is not registered in '{validated_grade}'.",
                )
            conn.execute(
                "UPDATE documents SET ingestion_status = 'deleting', updated_at = ? WHERE grade = ? AND document_id = ?",
                (now, validated_grade, document_id),
            )
            updated = conn.execute(
                "SELECT * FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, document_id),
            ).fetchone()
        assert updated is not None
        return self._row_to_record(updated)

    def delete_document_record(self, *, grade: GradeId, document_id: str) -> bool:
        validated_grade = validate_grade(grade)
        if not self.db_path.exists():
            return False
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM documents WHERE grade = ? AND document_id = ?",
                (validated_grade, document_id),
            )
            return cursor.rowcount > 0
