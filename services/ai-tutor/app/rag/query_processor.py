"""Conservative student query normalization and validation without LLM rewriting."""

from collections.abc import Sequence
import re
import unicodedata

from tokenizers import Tokenizer

from app.config import Settings, get_settings
from app.ingestion.chunker import load_hf_tokenizer
from app.rag.conversation_query_builder import build_context_aware_retrieval_query
from app.rag.math_query_expansion import expand_arithmetic_retrieval_query
from app.schemas.retrieval import ConversationHistoryTurn, ProcessedQuery

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")
_HORIZONTAL_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n+")


class QueryValidationError(Exception):
    """Raised when a student query fails conservative normalization or bounds checks."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def normalize_question(raw_question: str) -> str:
    """
    Conservatively normalize whitespace while preserving math symbols and Unicode notation.

    Uses NFC normalization (not NFKC) so superscripts (², ³), vulgar fractions (½, ¾),
    minus signs, decimals, equations, multilingual scripts, and punctuation remain intact.
    """
    if not isinstance(raw_question, str):
        raise QueryValidationError(
            code="INVALID_QUESTION_TYPE",
            message="Question must be a string.",
        )

    if "\x00" in raw_question:
        raise QueryValidationError(
            code="INVALID_QUESTION_CHARACTERS",
            message="Question must not contain null bytes.",
        )

    text = unicodedata.normalize("NFC", raw_question)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_CHARS_RE.sub("", text)
    text = _MULTI_NEWLINE_RE.sub(" ", text)
    text = _HORIZONTAL_SPACE_RE.sub(" ", text)
    normalized = text.strip()

    if not normalized:
        raise QueryValidationError(
            code="EMPTY_QUESTION",
            message="Question must not be empty.",
        )
    return normalized


class QueryProcessor:
    """Validates and normalizes student questions before query embedding."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        tokenizer: Tokenizer | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._tokenizer = tokenizer

    def _get_tokenizer(self) -> Tokenizer:
        if self._tokenizer is None:
            self._tokenizer = load_hf_tokenizer(
                self.settings.TOKENIZER_MODEL,
                revision=self.settings.TOKENIZER_REVISION,
            )
            self._tokenizer.no_padding()
            self._tokenizer.no_truncation()
        return self._tokenizer

    def estimate_tokens(self, text: str) -> int:
        """Estimate token count using the pinned local HF tokenizer (non-LLM)."""
        tokenizer = self._get_tokenizer()
        return len(tokenizer.encode(text, add_special_tokens=True).ids)

    def process(
        self,
        raw_question: str,
        *,
        conversation_history: Sequence[ConversationHistoryTurn] | None = None,
    ) -> ProcessedQuery:
        """Validate character limits, normalize text conservatively, and build retrieval query."""
        normalized = normalize_question(raw_question)
        char_count = len(normalized)
        if char_count > self.settings.RETRIEVAL_MAX_QUERY_CHARS:
            raise QueryValidationError(
                code="QUERY_TOO_LONG",
                message=(
                    f"Question length ({char_count} characters) exceeds maximum allowed "
                    f"({self.settings.RETRIEVAL_MAX_QUERY_CHARS})."
                ),
            )

        estimated_tokens = self.estimate_tokens(normalized)
        if estimated_tokens > self.settings.RETRIEVAL_MAX_QUERY_TOKENS:
            raise QueryValidationError(
                code="QUERY_TOKEN_LIMIT_EXCEEDED",
                message=(
                    f"Question length ({estimated_tokens} estimated tokens) exceeds maximum allowed "
                    f"({self.settings.RETRIEVAL_MAX_QUERY_TOKENS})."
                ),
            )

        expansion = expand_arithmetic_retrieval_query(normalized)
        retrieval_query = expansion.retrieval_query or normalized
        arithmetic_ops = list(expansion.operations)
        contextualized = False
        context_topic: str | None = None
        clarification_required = False
        clarification_message: str | None = None

        if expansion.expanded:
            if (
                len(retrieval_query) > self.settings.RETRIEVAL_MAX_QUERY_CHARS
                or self.estimate_tokens(retrieval_query) > self.settings.RETRIEVAL_MAX_QUERY_TOKENS
            ):
                retrieval_query = normalized
                arithmetic_ops = []
        else:
            ctx = build_context_aware_retrieval_query(
                normalized,
                conversation_history=conversation_history,
            )
            if ctx.clarification_required:
                clarification_required = True
                clarification_message = ctx.clarification_message
            elif ctx.contextualized and ctx.retrieval_query:
                if (
                    len(ctx.retrieval_query) <= self.settings.RETRIEVAL_MAX_QUERY_CHARS
                    and self.estimate_tokens(ctx.retrieval_query) <= self.settings.RETRIEVAL_MAX_QUERY_TOKENS
                ):
                    retrieval_query = ctx.retrieval_query
                    arithmetic_ops = list(ctx.arithmetic_operations)
                    contextualized = True
                    context_topic = ctx.topic_source_question

        return ProcessedQuery(
            raw_question=raw_question,
            normalized_question=normalized,
            retrieval_query=retrieval_query,
            arithmetic_operations=arithmetic_ops,
            contextualized=contextualized,
            context_topic=context_topic,
            clarification_required=clarification_required,
            clarification_message=clarification_message,
            char_count=char_count,
            word_count=len(normalized.split()),
            estimated_token_count=max(1, estimated_tokens),
            warnings=[],
        )
