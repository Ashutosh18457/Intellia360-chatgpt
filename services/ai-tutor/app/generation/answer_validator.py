"""Deterministic validation of structured LLM responses against allowed context citations."""

import re

from app.config import Settings, get_settings
from app.generation.safety_policy import check_generated_text_safety
from app.schemas.generation import AnswerValidationResult
from app.schemas.llm import StructuredLLMOutput
from app.schemas.retrieval import SourceCitation

_INLINE_CITATION_RE = re.compile(r"\[S(\d+)\]")


class AnswerValidator:
    """Validate structured status, size, safety, citation validity, and application metadata mapping."""

    def __init__(self, *, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def validate(
        self,
        *,
        parsed: StructuredLLMOutput,
        allowed_citations: list[SourceCitation],
    ) -> tuple[AnswerValidationResult, list[SourceCitation]]:
        allowed_by_id = {cit.citation_id: cit for cit in allowed_citations}
        answer_text = parsed.answer.strip()

        if not answer_text:
            return (
                AnswerValidationResult(
                    valid=False,
                    failure_code="EMPTY_MODEL_ANSWER",
                    issues=["Generated answer text must not be empty."],
                ),
                [],
            )

        if len(answer_text) > self.settings.LLM_MAX_RESPONSE_CHARS:
            return (
                AnswerValidationResult(
                    valid=False,
                    failure_code="OVERSIZED_MODEL_ANSWER",
                    issues=[
                        f"Generated answer length ({len(answer_text)}) exceeds maximum "
                        f"({self.settings.LLM_MAX_RESPONSE_CHARS})."
                    ],
                ),
                [],
            )

        safety = check_generated_text_safety(answer_text)
        if not safety.safe:
            return (
                AnswerValidationResult(
                    valid=False,
                    failure_code=safety.failure_code,
                    issues=safety.issues,
                ),
                [],
            )

        if parsed.status in ("insufficient_context", "refused"):
            # Insufficient/refusal responses must not invent source references inline.
            bad_inline = [f"S{m}" for m in _INLINE_CITATION_RE.findall(answer_text) if f"S{m}" not in allowed_by_id]
            if bad_inline:
                return (
                    AnswerValidationResult(
                        valid=False,
                        failure_code="FABRICATED_CITATION_IN_ABSTENTION",
                        issues=[f"Response referenced fabricated citation(s): {', '.join(bad_inline)}."],
                    ),
                    [],
                )
            return (
                AnswerValidationResult(
                    valid=True,
                    normalized_status=parsed.status,
                    normalized_answer=answer_text,
                    validated_citation_ids=[],
                ),
                [],
            )

        # status == "answered": strict citation verification required
        if not parsed.citation_ids:
            return (
                AnswerValidationResult(
                    valid=False,
                    failure_code="MISSING_CITATIONS",
                    issues=["Answered curriculum response must cite at least one supplied source ID."],
                ),
                [],
            )

        invalid_ids = [cid for cid in parsed.citation_ids if cid not in allowed_by_id]
        if invalid_ids:
            return (
                AnswerValidationResult(
                    valid=False,
                    failure_code="INVALID_CITATION_ID",
                    issues=[
                        f"Response cited unknown or dropped source ID(s): {', '.join(invalid_ids)}."
                    ],
                ),
                [],
            )

        inline_ids = [f"S{m}" for m in _INLINE_CITATION_RE.findall(answer_text)]
        invalid_inline = [cid for cid in inline_ids if cid not in allowed_by_id]
        if invalid_inline:
            return (
                AnswerValidationResult(
                    valid=False,
                    failure_code="FABRICATED_INLINE_CITATION",
                    issues=[
                        f"Answer text contained fabricated inline citation(s): {', '.join(invalid_inline)}."
                    ],
                ),
                [],
            )

        resolved_citations = [allowed_by_id[cid] for cid in parsed.citation_ids]
        return (
            AnswerValidationResult(
                valid=True,
                normalized_status="answered",
                normalized_answer=answer_text,
                validated_citation_ids=list(parsed.citation_ids),
            ),
            resolved_citations,
        )
