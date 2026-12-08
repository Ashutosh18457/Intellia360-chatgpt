"""Standardized error response schemas."""

from typing import Any

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    """Structured error payload returned by all exception handlers."""

    code: str = Field(..., description="Machine-readable error code.")
    message: str = Field(..., description="Human-readable error summary.")
    request_id: str = Field(..., description="Correlation ID for this request.")
    details: list[dict[str, Any]] | None = Field(
        default=None,
        description="Optional field-level validation details.",
    )


class ErrorResponse(BaseModel):
    """Top-level error envelope."""

    success: bool = False
    error: ErrorDetail
