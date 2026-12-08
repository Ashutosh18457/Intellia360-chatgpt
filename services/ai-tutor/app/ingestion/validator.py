"""File, signature, size, encoding, and curriculum metadata validation."""

from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.schemas.knowledge import DocumentFormat, DocumentMetadataInput

EXTENSION_TO_FORMAT: dict[str, DocumentFormat] = {
    ".pdf": "pdf",
    ".txt": "txt",
    ".md": "md",
    ".markdown": "md",
}

_BINARY_SIGNATURES: tuple[bytes, ...] = (
    b"%PDF-",
    b"PK\x03\x04",
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
    b"\x7fELF",
    b"MZ",
)


class DocumentValidationError(Exception):
    """Structured validation or extraction error for ingestion inputs."""

    def __init__(
        self,
        code: str,
        message: str,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or []


def validate_metadata(raw_metadata: DocumentMetadataInput | dict[str, Any]) -> DocumentMetadataInput:
    """Validate explicit curriculum metadata without guessing grade from file or text."""
    if isinstance(raw_metadata, DocumentMetadataInput):
        return raw_metadata
    try:
        return DocumentMetadataInput.model_validate(raw_metadata)
    except ValidationError as exc:
        details = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "")),
                "type": str(err.get("type", "")),
            }
            for err in exc.errors()
        ]
        raise DocumentValidationError(
            code="INVALID_METADATA",
            message="Curriculum metadata validation failed.",
            details=details,
        ) from exc


def validate_document_file(
    file_path: Path,
    *,
    max_size_bytes: int,
) -> tuple[DocumentFormat, bytes]:
    """Validate file existence, extension, size, signature, and text encoding."""
    if not file_path.exists():
        raise DocumentValidationError(
            code="FILE_NOT_FOUND",
            message=f"Document file was not found: {file_path.name}",
        )
    if not file_path.is_file():
        raise DocumentValidationError(
            code="NOT_A_FILE",
            message=f"Document path is not a regular file: {file_path.name}",
        )

    ext = file_path.suffix.lower()
    doc_format = EXTENSION_TO_FORMAT.get(ext)
    if doc_format is None:
        raise DocumentValidationError(
            code="UNSUPPORTED_FORMAT",
            message=f"Unsupported document format '{ext or '<none>'}'. Supported formats: .pdf, .txt, .md.",
        )

    size_bytes = file_path.stat().st_size
    if size_bytes == 0:
        raise DocumentValidationError(
            code="EMPTY_DOCUMENT",
            message="Document file is empty (0 bytes).",
        )
    if size_bytes > max_size_bytes:
        raise DocumentValidationError(
            code="FILE_TOO_LARGE",
            message=f"Document size ({size_bytes} bytes) exceeds maximum allowed ({max_size_bytes} bytes).",
        )

    raw_bytes = file_path.read_bytes()
    if len(raw_bytes) == 0:
        raise DocumentValidationError(
            code="EMPTY_DOCUMENT",
            message="Document file is empty (0 bytes).",
        )

    if doc_format == "pdf":
        header_window = raw_bytes[:1024].lstrip()
        if not header_window.startswith(b"%PDF-"):
            raise DocumentValidationError(
                code="INVALID_FILE_SIGNATURE",
                message="File has a .pdf extension but lacks a valid %PDF- file signature.",
            )
        return doc_format, raw_bytes

    # Text / Markdown validation: reject binary payloads & enforce strict UTF-8.
    if b"\x00" in raw_bytes or any(raw_bytes.startswith(sig) for sig in _BINARY_SIGNATURES):
        raise DocumentValidationError(
            code="INVALID_FILE_SIGNATURE",
            message=f"File '{file_path.name}' appears to be binary rather than UTF-8 text.",
        )

    try:
        decoded = raw_bytes.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise DocumentValidationError(
            code="INVALID_ENCODING",
            message=f"Document '{file_path.name}' is not valid UTF-8 text.",
        ) from exc

    if not decoded.strip():
        raise DocumentValidationError(
            code="EMPTY_DOCUMENT",
            message="Text document contains only whitespace.",
        )

    return doc_format, raw_bytes
