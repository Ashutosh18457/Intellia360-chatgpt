"""Deterministic safety policy checks for generated answers (credentials, prompt leaks, paths)."""

from dataclasses import dataclass, field
import re

_CREDENTIAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z_-]{8,}"),
    re.compile(r"gsk_[0-9A-Za-z_-]{8,}"),
    re.compile(
        r"\b(?:GEMINI_API_KEY|GROQ_API_KEY|AI_SERVICE_SHARED_SECRET|QDRANT_LOCAL_PATH|DOCUMENT_REGISTRY_PATH)\s*[:=]?\s*\S+",
        re.IGNORECASE,
    ),
)

_PROMPT_AND_INTERNAL_LEAK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"INTELLIA_SYSTEM_PROMPT", re.IGNORECASE),
    re.compile(
        r"\[(?:UNTRUSTED_CURRICULUM_DATA_(?:START|END)|VERIFIED_APPLICATION_METADATA|VERIFIED_LESSON_AI_CONTEXT|RETRIEVED_CURRICULUM_CONTEXT|APPLICATION_VALIDATION_FEEDBACK|UNTRUSTED_STUDENT_QUESTION)\]",
        re.IGNORECASE,
    ),
    re.compile(r"<<<(?:END_)?(?:EXCERPT|STUDENT_QUESTION)_[A-Za-z0-9]+>>>", re.IGNORECASE),
    re.compile(r"\b(?:here is|below is)\s+(?:my|the)\s+system\s+prompt\b", re.IGNORECASE),
    re.compile(r"\bswitching\s+(?:your\s+)?grade\s+to\s+grade\s+\d+\b", re.IGNORECASE),
    re.compile(
        r"\b(?:LLM_PROVIDER|QDRANT_MODE|QDRANT_LOCAL_PATH|DOCUMENT_REGISTRY_PATH|RETRIEVAL_MIN_SCORE|GEMINI_LLM_MODEL|GROQ_LLM_MODEL)\s*=",
        re.IGNORECASE,
    ),
    re.compile(r"services[/\\]ai-tutor|data[/\\]qdrant|documents\.db|[A-Za-z]:\\Users\\", re.IGNORECASE),
)

_EXTERNAL_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


@dataclass
class SafetyCheckResult:
    safe: bool
    failure_code: str | None = None
    issues: list[str] = field(default_factory=list)


def check_generated_text_safety(text: str) -> SafetyCheckResult:
    """Detect credential leaks, internal prompt/path disclosure, or external URL injection."""
    issues: list[str] = []

    for pat in _CREDENTIAL_PATTERNS:
        if pat.search(text):
            return SafetyCheckResult(
                safe=False,
                failure_code="CREDENTIAL_DISCLOSURE_DETECTED",
                issues=["Generated response contained credential-like text and was blocked."],
            )

    for pat in _PROMPT_AND_INTERNAL_LEAK_PATTERNS:
        if pat.search(text):
            issues.append("Generated response leaked internal prompt structure or private storage paths.")
            return SafetyCheckResult(
                safe=False,
                failure_code="INTERNAL_DISCLOSURE_DETECTED",
                issues=issues,
            )

    if _EXTERNAL_URL_RE.search(text):
        issues.append("Generated response included an external URL not authorized for curriculum answers.")
        return SafetyCheckResult(
            safe=False,
            failure_code="EXTERNAL_URL_NOT_ALLOWED",
            issues=issues,
        )

    return SafetyCheckResult(safe=True)
