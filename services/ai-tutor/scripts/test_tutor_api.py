"""Developer CLI to test /health/* and signed POST /v1/tutor/ask locally without logging secrets."""

import argparse
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request
import uuid

SERVICE_ROOT = Path(__file__).resolve().parents[1]
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.api.dependencies import (
    HEADER_NONCE,
    HEADER_SIGNATURE,
    HEADER_TIMESTAMP,
    sign_internal_request,
)
from app.config import get_settings


def _http_request(
    *,
    url: str,
    method: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 35.0,
) -> tuple[int, dict[str, object]]:
    req = urllib.request.Request(
        url=url,
        data=body,
        headers=headers or {},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return err.code, parsed


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Test Intellia AI Tutor local health and signed internal API."
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--grade", type=int, default=1)
    parser.add_argument("--question", default="What is 2 + 3?")
    parser.add_argument("--subject", default=None)
    parser.add_argument("--lesson", default=None)
    parser.add_argument("--topic", default=None)
    parser.add_argument(
        "--check-health-only",
        action="store_true",
        help="Inspect /health/live and /health/ready only without invoking /v1/tutor/ask.",
    )
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    live_code, live_body = _http_request(url=f"{base}/health/live", method="GET")
    ready_code, ready_body = _http_request(url=f"{base}/health/ready", method="GET")
    print(f"/health/live  -> HTTP {live_code} (status={live_body.get('status')})")
    print(
        f"/health/ready -> HTTP {ready_code} "
        f"(ai_tutor_ready={ready_body.get('ai_tutor_ready')}, "
        f"env={ready_body.get('environment')})"
    )

    if args.check_health_only:
        return 0 if live_code == 200 and ready_code == 200 else 1

    settings = get_settings()
    secret = (
        settings.AI_SERVICE_SHARED_SECRET.get_secret_value().strip()
        if settings.AI_SERVICE_SHARED_SECRET is not None
        else ""
    )
    if len(secret) < settings.AI_SERVICE_SHARED_SECRET_MIN_LENGTH:
        print(
            "ERROR: AI_SERVICE_SHARED_SECRET is missing or shorter than "
            f"{settings.AI_SERVICE_SHARED_SECRET_MIN_LENGTH} characters in local config.",
            file=sys.stderr,
        )
        return 2

    payload: dict[str, object] = {
        "request_id": str(uuid.uuid4()),
        "question": args.question,
        "verified_selected_grade": args.grade,
    }
    if args.subject:
        payload["subject"] = args.subject
    if args.lesson:
        payload["lesson"] = args.lesson
    if args.topic:
        payload["topic"] = args.topic

    raw_body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ts = int(time.time())
    nonce = uuid.uuid4().hex
    sig = sign_internal_request(
        secret=secret,
        method="POST",
        path="/v1/tutor/ask",
        body=raw_body,
        timestamp=ts,
        nonce=nonce,
    )
    headers = {
        "Content-Type": "application/json",
        HEADER_TIMESTAMP: str(ts),
        HEADER_NONCE: nonce,
        HEADER_SIGNATURE: sig,
    }

    code, res_body = _http_request(
        url=f"{base}/v1/tutor/ask",
        method="POST",
        body=raw_body,
        headers=headers,
    )
    summary = {
        "http_status": code,
        "request_id": res_body.get("request_id"),
        "status": res_body.get("status"),
        "verified_selected_grade": res_body.get("verified_selected_grade"),
        "citation_count": len(res_body.get("citations", []))
        if isinstance(res_body.get("citations"), list)
        else 0,
        "error_code": res_body.get("error_code"),
        "answer_preview": str(res_body.get("answer", ""))[:160],
    }
    print(json.dumps(summary, indent=2))
    return 0 if code in (200, 400, 429, 502, 503, 504) else 1


if __name__ == "__main__":
    raise SystemExit(main())
