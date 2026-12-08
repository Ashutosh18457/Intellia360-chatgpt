"""CLI tool to inspect configured Gemini and Groq LLM settings without exposing credentials."""

import argparse
import json
from pathlib import Path
import sys

_SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(_SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVICE_ROOT))

from app.config import get_settings  # noqa: E402
from app.llm.base import LLMError  # noqa: E402
from app.llm.provider_factory import create_llm_provider  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect Phase 6 LLM configuration cleanly without printing credentials."
    )
    parser.add_argument(
        "--verify-active",
        action="store_true",
        help="Optionally perform a lightweight read-only token count / model check on the active provider.",
    )
    parser.add_argument("--json", action="store_true", help="Output structured JSON.")
    args = parser.parse_args(argv)

    settings = get_settings()
    gemini_set = bool(settings.GEMINI_API_KEY and settings.GEMINI_API_KEY.get_secret_value().strip())
    groq_set = bool(settings.GROQ_API_KEY and settings.GROQ_API_KEY.get_secret_value().strip())

    report: dict[str, object] = {
        "llm_provider": settings.LLM_PROVIDER,
        "embedding_provider": settings.EMBEDDING_PROVIDER,
        "auto_fallback": False,
        "gemini": {
            "api_key_configured": gemini_set,
            "model": settings.GEMINI_LLM_MODEL,
        },
        "groq": {
            "api_key_configured": groq_set,
            "model": settings.GROQ_LLM_MODEL,
        },
        "parameters": {
            "temperature": settings.LLM_TEMPERATURE,
            "max_output_tokens": settings.LLM_MAX_OUTPUT_TOKENS,
            "max_input_tokens": settings.LLM_MAX_INPUT_TOKENS,
            "timeout_seconds": settings.LLM_TIMEOUT_SECONDS,
            "max_retries": settings.LLM_MAX_RETRIES,
            "max_corrective_attempts": settings.LLM_MAX_CORRECTIVE_ATTEMPTS,
        },
        "active_provider_instantiable": False,
        "live_verification": None,
    }

    exit_code = 0
    try:
        provider = create_llm_provider(settings)
        report["active_provider_instantiable"] = True
        if args.verify_active:
            toks, src = provider.count_input_tokens(
                system_instruction="Short verification probe.",
                user_message="What is 1/2 + 1/2?",
            )
            report["live_verification"] = {
                "ok": True,
                "provider": provider.provider_name,
                "model": provider.model_name,
                "probe_input_tokens": toks,
                "token_count_source": src,
            }
    except LLMError as exc:
        report["error"] = {"code": exc.code, "message": exc.message}
        exit_code = 1

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=== INTELLIA AI TUTOR — LLM CONFIGURATION INSPECTION ===")
        print(f"Active LLM provider      : {report['llm_provider']} (auto_fallback=False)")
        print(f"Active embedding provider: {report['embedding_provider']}")
        print(f"Gemini key configured    : {gemini_set} | model={settings.GEMINI_LLM_MODEL}")
        print(f"Groq key configured      : {groq_set} | model={settings.GROQ_LLM_MODEL}")
        print(
            f"Generation settings      : temp={settings.LLM_TEMPERATURE}, "
            f"max_out={settings.LLM_MAX_OUTPUT_TOKENS}, timeout={settings.LLM_TIMEOUT_SECONDS}s, "
            f"retries={settings.LLM_MAX_RETRIES}, corrective={settings.LLM_MAX_CORRECTIVE_ATTEMPTS}"
        )
        print(f"Provider instantiable    : {report['active_provider_instantiable']}")
        if report.get("live_verification"):
            print(f"Live probe               : {report['live_verification']}")
        if report.get("error"):
            print(f"Configuration issue      : {report['error']}", file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
