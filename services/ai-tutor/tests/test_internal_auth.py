"""Tests for HMAC-SHA256 internal service-to-service authentication."""

import json
import time

from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from app.api.dependencies import (
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    InternalAuthContext,
    require_internal_auth,
    sign_internal_request,
)
from app.config import Settings
from app.main import create_app

TEST_SECRET = "test-internal-shared-secret-32-bytes-minimum"


def _create_auth_test_app(secret: str | None = TEST_SECRET) -> FastAPI:
    settings = Settings(
        _env_file=None,
        APP_ENV="test",
        LOG_LEVEL="WARNING",
        AI_SERVICE_SHARED_SECRET=secret,
        INTERNAL_AUTH_MAX_AGE_SECONDS=300,
        INTERNAL_AUTH_CLOCK_SKEW_SECONDS=30,
    )
    app = create_app(settings)

    # Test-only internal route; no public AI chat route is exposed in Phase 1.
    @app.post("/_internal/test-verify")
    async def _test_verify(
        request: Request,
        auth: InternalAuthContext = Depends(require_internal_auth),
    ) -> dict[str, object]:
        body = await request.json()
        return {"ok": True, "nonce": auth.nonce, "echo": body}

    return app


def _signed_headers(
    *,
    body: bytes,
    timestamp: int | None = None,
    nonce: str = "nonce-1",
    secret: str = TEST_SECRET,
    method: str = "POST",
    path: str = "/_internal/test-verify",
) -> dict[str, str]:
    ts = int(time.time()) if timestamp is None else timestamp
    signature = sign_internal_request(
        secret=secret,
        method=method,
        path=path,
        body=body,
        timestamp=ts,
        nonce=nonce,
    )
    return {
        "Content-Type": "application/json",
        HEADER_TIMESTAMP: str(ts),
        HEADER_NONCE: nonce,
        HEADER_SIGNATURE: signature,
    }


def test_valid_hmac_signature_succeeds() -> None:
    app = _create_auth_test_app()
    body = json.dumps({"message": "hello"}).encode("utf-8")
    headers = _signed_headers(body=body, nonce="nonce-valid-1")

    with TestClient(app) as client:
        response = client.post("/_internal/test-verify", content=body, headers=headers)

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["nonce"] == "nonce-valid-1"


def test_invalid_signature_is_rejected() -> None:
    app = _create_auth_test_app()
    body = json.dumps({"message": "hello"}).encode("utf-8")
    headers = _signed_headers(body=body, nonce="nonce-bad-sig", secret="wrong-secret")

    with TestClient(app) as client:
        response = client.post("/_internal/test-verify", content=body, headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"


def test_expired_timestamp_is_rejected() -> None:
    app = _create_auth_test_app()
    body = json.dumps({"message": "hello"}).encode("utf-8")
    expired_ts = int(time.time()) - 600
    headers = _signed_headers(body=body, timestamp=expired_ts, nonce="nonce-expired")

    with TestClient(app) as client:
        response = client.post("/_internal/test-verify", content=body, headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "EXPIRED_TIMESTAMP"


def test_future_timestamp_beyond_skew_is_rejected() -> None:
    app = _create_auth_test_app()
    body = json.dumps({"message": "hello"}).encode("utf-8")
    future_ts = int(time.time()) + 120
    headers = _signed_headers(body=body, timestamp=future_ts, nonce="nonce-future")

    with TestClient(app) as client:
        response = client.post("/_internal/test-verify", content=body, headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "FUTURE_TIMESTAMP"


def test_modified_request_body_fails_integrity_check() -> None:
    app = _create_auth_test_app()
    original_body = json.dumps({"grade": "grade2", "message": "What is 2+2?"}).encode("utf-8")
    tampered_body = json.dumps({"grade": "grade8", "message": "What is 2+2?"}).encode("utf-8")
    headers = _signed_headers(body=original_body, nonce="nonce-tampered")

    with TestClient(app) as client:
        response = client.post("/_internal/test-verify", content=tampered_body, headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"


def test_replayed_nonce_is_rejected() -> None:
    app = _create_auth_test_app()
    body = json.dumps({"message": "hello"}).encode("utf-8")
    headers = _signed_headers(body=body, nonce="nonce-replay-check")

    with TestClient(app) as client:
        first = client.post("/_internal/test-verify", content=body, headers=headers)
        second = client.post("/_internal/test-verify", content=body, headers=headers)

    assert first.status_code == 200
    assert second.status_code == 401
    assert second.json()["error"]["code"] == "REPLAYED_NONCE"


def test_missing_secret_fails_closed() -> None:
    app = _create_auth_test_app(secret=None)
    body = json.dumps({"message": "hello"}).encode("utf-8")
    headers = _signed_headers(body=body, nonce="nonce-no-secret")

    with TestClient(app) as client:
        response = client.post("/_internal/test-verify", content=body, headers=headers)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "INTERNAL_AUTH_NOT_CONFIGURED"
