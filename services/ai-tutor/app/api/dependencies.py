"""Reusable internal service-to-service HMAC-SHA256 authentication utilities."""

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import threading
import time
from typing import Any

from fastapi import Depends, HTTPException, Request, status

from app.config import Settings, get_settings

HEADER_TIMESTAMP = "X-Internal-Timestamp"
HEADER_NONCE = "X-Internal-Nonce"
HEADER_SIGNATURE = "X-Internal-Signature"

_TIMESTAMP_RE = re.compile(r"^\d{1,20}$")
_NONCE_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_HEX_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class NonceStoreFullError(Exception):
    """Raised when the bounded nonce replay cache cannot accept new entries without evicting active nonces."""


class NonceReplayStore:
    """Bounded thread-safe TTL cache to reject replayed request nonces.

    Multi-instance deployment note: this store is process-local memory and assumes
    a single AI Tutor worker (`--workers 1`) in local development. Multi-instance or
    multi-worker deployments must back nonce replay protection with a shared atomic
    store such as Redis (`SET key value NX EX ttl`).
    """

    def __init__(self, max_entries: int = 10_000) -> None:
        self._max_entries = max(1, int(max_entries))
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    def check_and_record(self, nonce: str, expires_at: float, now: float) -> bool:
        """Return True if nonce is fresh and recorded, False if replayed.

        Raises `NonceStoreFullError` instead of evicting unexpired nonces when at capacity
        so active replay protection is never weakened under flood conditions.
        """
        with self._lock:
            self._prune_expired(now)
            if nonce in self._seen:
                return False
            if len(self._seen) >= self._max_entries:
                raise NonceStoreFullError(
                    "Nonce replay cache is full of unexpired entries."
                )
            self._seen[nonce] = expires_at
            return True

    def _prune_expired(self, now: float) -> None:
        expired_keys = [k for k, exp in self._seen.items() if exp <= now]
        for key in expired_keys:
            self._seen.pop(key, None)


def body_sha256_hex(body: bytes) -> str:
    """Return lowercase hex SHA-256 digest of the raw request body."""
    return hashlib.sha256(body).hexdigest()


def build_canonical_string(
    *,
    timestamp: str,
    nonce: str,
    method: str,
    path: str,
    body: bytes,
) -> str:
    """Build deterministic signing input binding timestamp, nonce, route, and body."""
    digest = body_sha256_hex(body)
    return f"{timestamp}.{nonce}.{method.upper()}.{path}.{digest}"


def sign_internal_request(
    *,
    secret: str,
    method: str,
    path: str,
    body: bytes,
    timestamp: int,
    nonce: str,
) -> str:
    """Compute hex HMAC-SHA256 signature for an internal request."""
    canonical = build_canonical_string(
        timestamp=str(timestamp),
        nonce=nonce,
        method=method,
        path=path,
        body=body,
    )
    return hmac.new(
        secret.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


@dataclass(frozen=True)
class InternalAuthContext:
    """Verified metadata produced by internal request authentication."""

    timestamp: int
    nonce: str


def _unauthorized(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": code, "message": message},
    )


def get_replay_store(request: Request) -> NonceReplayStore:
    """Return the app-scoped replay store, initializing lazily if needed."""
    store = getattr(request.app.state, "nonce_replay_store", None)
    if store is None:
        settings = get_active_settings(request)
        store = NonceReplayStore(max_entries=settings.AI_SERVICE_NONCE_MAX_ENTRIES)
        request.app.state.nonce_replay_store = store
    return store


def get_active_settings(request: Request) -> Settings:
    """Resolve Settings attached to app.state, falling back to cached defaults."""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else get_settings()


async def read_bounded_raw_body(request: Request, *, max_bytes: int) -> bytes:
    """Read raw request body without buffering more than `max_bytes` bytes."""
    cached = getattr(request.state, "raw_body", None)
    if isinstance(cached, bytes):
        if len(cached) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail={
                    "code": "PAYLOAD_TOO_LARGE",
                    "message": f"Request body exceeds maximum allowed size of {max_bytes} bytes.",
                },
            )
        return cached

    raw_len = request.headers.get("content-length")
    if raw_len is not None:
        try:
            declared_len = int(raw_len.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "INVALID_CONTENT_LENGTH",
                    "message": "Invalid Content-Length header.",
                },
            ) from exc
        if declared_len < 0:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "INVALID_CONTENT_LENGTH",
                    "message": "Invalid Content-Length header.",
                },
            )
        if declared_len > max_bytes:
            raise HTTPException(
                status_code=413,
                detail={
                    "code": "PAYLOAD_TOO_LARGE",
                    "message": f"Request body exceeds maximum allowed size of {max_bytes} bytes.",
                },
            )

    chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise HTTPException(
                status_code=413,
                detail={
                    "code": "PAYLOAD_TOO_LARGE",
                    "message": f"Request body exceeds maximum allowed size of {max_bytes} bytes.",
                },
            )
        chunks.append(chunk)

    raw_body = b"".join(chunks)
    request.state.raw_body = raw_body
    # Populate Starlette internal cache so downstream `await request.json()` sees the bounded body.
    request._body = raw_body  # type: ignore[attr-defined]
    return raw_body


def require_json_content_type(request: Request) -> None:
    """Reject non-JSON media types cleanly with HTTP 415."""
    raw_ct = request.headers.get("content-type") or ""
    media_type = raw_ct.split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(
            status_code=415,
            detail={
                "code": "UNSUPPORTED_MEDIA_TYPE",
                "message": "Content-Type must be application/json.",
            },
        )


async def parse_bounded_json_object(
    request: Request,
    settings: Settings = Depends(get_active_settings),
) -> dict[str, Any]:
    """Parse strictly validated UTF-8 JSON object from the bounded raw request body."""
    require_json_content_type(request)
    raw_body = await read_bounded_raw_body(
        request, max_bytes=settings.MAX_INTERNAL_REQUEST_BYTES
    )
    if not raw_body:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "EMPTY_REQUEST_BODY",
                "message": "Request body must not be empty.",
            },
        )
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_JSON",
                "message": "Request body must contain valid UTF-8 JSON.",
            },
        ) from exc
    if not isinstance(parsed, dict):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_JSON_OBJECT",
                "message": "Request JSON payload must be an object.",
            },
        )
    return parsed


async def require_internal_auth(
    request: Request,
    settings: Settings = Depends(get_active_settings),
) -> InternalAuthContext:
    """Validate HMAC-SHA256 signature, secret strength, rotation secret, replay nonce, and bounded body."""
    secret_value = (
        settings.AI_SERVICE_SHARED_SECRET.get_secret_value().strip()
        if settings.AI_SERVICE_SHARED_SECRET is not None
        else ""
    )
    if not secret_value:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "INTERNAL_AUTH_NOT_CONFIGURED",
                "message": "Internal service authentication secret is not configured.",
            },
        )
    min_secret_len = settings.AI_SERVICE_SHARED_SECRET_MIN_LENGTH
    if len(secret_value) < min_secret_len:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "INTERNAL_AUTH_WEAK_SECRET",
                "message": (
                    f"Internal service authentication secret must be at least {min_secret_len} characters."
                ),
            },
        )

    previous_secret = (
        settings.AI_SERVICE_SHARED_SECRET_PREVIOUS.get_secret_value().strip()
        if settings.AI_SERVICE_SHARED_SECRET_PREVIOUS is not None
        else ""
    )
    if previous_secret and len(previous_secret) < min_secret_len:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "INTERNAL_AUTH_WEAK_SECRET",
                "message": (
                    f"Previous rotation secret must be at least {min_secret_len} characters."
                ),
            },
        )

    raw_ts = (request.headers.get(HEADER_TIMESTAMP) or "").strip()
    nonce = (request.headers.get(HEADER_NONCE) or "").strip()
    provided_sig = (request.headers.get(HEADER_SIGNATURE) or "").strip().lower()

    if not raw_ts or not nonce or not provided_sig:
        raise _unauthorized(
            "MISSING_AUTH_HEADERS",
            "Missing required internal authentication headers.",
        )

    if not _NONCE_RE.match(nonce):
        raise _unauthorized("INVALID_NONCE", "Invalid request nonce.")

    if not _TIMESTAMP_RE.match(raw_ts):
        raise _unauthorized("INVALID_TIMESTAMP", "Invalid internal request timestamp.")

    req_ts = int(raw_ts)
    now = int(time.time())
    if now - req_ts > settings.INTERNAL_AUTH_MAX_AGE_SECONDS:
        raise _unauthorized("EXPIRED_TIMESTAMP", "Internal request signature has expired.")
    if req_ts - now > settings.INTERNAL_AUTH_CLOCK_SKEW_SECONDS:
        raise _unauthorized("FUTURE_TIMESTAMP", "Internal request timestamp is too far in the future.")

    if not _HEX_SHA256_RE.match(provided_sig):
        raise _unauthorized("INVALID_SIGNATURE", "Internal request signature verification failed.")

    body = await read_bounded_raw_body(
        request, max_bytes=settings.MAX_INTERNAL_REQUEST_BYTES
    )
    request.state.raw_body_sha256 = body_sha256_hex(body)

    expected_primary = sign_internal_request(
        secret=secret_value,
        method=request.method,
        path=request.url.path,
        body=body,
        timestamp=req_ts,
        nonce=nonce,
    )
    sig_valid = hmac.compare_digest(expected_primary, provided_sig)
    if previous_secret:
        expected_previous = sign_internal_request(
            secret=previous_secret,
            method=request.method,
            path=request.url.path,
            body=body,
            timestamp=req_ts,
            nonce=nonce,
        )
        sig_valid = sig_valid or hmac.compare_digest(expected_previous, provided_sig)

    if not sig_valid:
        raise _unauthorized("INVALID_SIGNATURE", "Internal request signature verification failed.")

    replay_store = get_replay_store(request)
    expires_at = float(req_ts + settings.INTERNAL_AUTH_MAX_AGE_SECONDS + settings.INTERNAL_AUTH_CLOCK_SKEW_SECONDS)
    try:
        fresh = replay_store.check_and_record(nonce, expires_at=expires_at, now=float(now))
    except NonceStoreFullError as exc:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "NONCE_STORE_CAPACITY_EXCEEDED",
                "message": "Internal authentication replay cache capacity exceeded; retry shortly.",
            },
        ) from exc

    if not fresh:
        raise _unauthorized("REPLAYED_NONCE", "Duplicate request nonce detected.")

    return InternalAuthContext(timestamp=req_ts, nonce=nonce)
