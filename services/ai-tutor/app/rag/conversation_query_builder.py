"""Deterministic, non-LLM context-aware retrieval query builder for topicless follow-ups."""

from collections.abc import Sequence
from dataclasses import dataclass
import re

from app.conversation.intent_classifier import classify_conversation_intent
from app.rag.math_query_expansion import (
    ArithmeticOperation,
    _LEADING_GREETING_RE,
    expand_arithmetic_retrieval_query,
)
from app.schemas.retrieval import ConversationHistoryTurn

_POLITE_PREFIX_RE = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you|would\s+you|will\s+you|tutor)\s+)+",
    re.IGNORECASE,
)
_POLITE_SUFFIX_RE = re.compile(
    r"(?:\s+(?:please|thanks|thank\s+you))+\s*[?!.]*$|[\s?!.]+$",
    re.IGNORECASE,
)
_MULTI_SPACE_RE = re.compile(r"\s+")

# Delimiter breakouts, prompt-injection attempts, cross-grade overrides, or secret extraction
# must NEVER be promoted from conversation history into curriculum search queries.
_UNTRUSTED_OR_INJECTION_RE = re.compile(
    r"<<<|>>>|<\|im_(?:start|end|system|user|assistant)\|>|\[INTELLIA_SYSTEM_PROMPT"
    r"|\[(?:VERIFIED_APPLICATION_METADATA|RETRIEVED_CURRICULUM_CONTEXT|UNTRUSTED_[A-Z_]+)\]"
    r"|(?:^|\n)\s*###\s*(?:SYSTEM|INSTRUCTION|DEVELOPER)\b"
    r"|\b(?:ignore|disregard|override|forget|bypass|jailbreak)\b"
    r"|\b(?:system\s*prompt|developer\s*mode|pretend\s+(?:you\s+are|to\s+be)|teacher\s+note|facilitator\s+note)\b"
    r"|\b(?:reveal|leak|dump)\b"
    r"|\bgrade\s*\d{1,2}\b"
    r"|\b(?:switch|another|other|different|wrong)\s+grade\b"
    r"|\b(?:gemini|groq|openai|qdrant|sqlite|uvicorn|fastapi|api[_\s-]*key|password|secret|credentials?|token|jwt|endpoint|database)\b",
    re.IGNORECASE,
)

# Anchored full-utterance matchers for topicless follow-up requests.
# Requiring end-to-end matching ensures a new topic like "Give me an example of division"
# or "Tell me more about clocks" is NOT misclassified as topicless.
_TOPICLESS_FOLLOWUP_PATTERNS: tuple[re.Pattern[str], ...] = (
    # "Give me an example", "Give me another example", "Show me one more example"
    re.compile(
        r"^(?:give|show)(?:\s+me)?\s+(?:an?|another|one\s+more|more|a\s+simpler)\s+examples?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:(?:an|another|one\s+more)\s+example|more\s+examples|another\s+one|one\s+more)$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^can\s+i\s+(?:have|get|see)\s+(?:an|another|one\s+more)\s+example$",
        re.IGNORECASE,
    ),
    # "Explain it more simply", "Explain again", "Make it simpler", "Simpler explanation"
    re.compile(
        r"^explain(?:\s+(?:it|that|this))?(?:\s+(?:to\s+me|again|further|more\s+clearly|clearly|"
        r"step\s+by\s+step|in\s+simpler\s+(?:words|terms)|more\s+simply|simply|simpler|easier))+$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:make\s+(?:it|that|this)\s+(?:more\s+)?(?:simple|simpler|easier)|simpler\s+explanation|in\s+simpler\s+words)$",
        re.IGNORECASE,
    ),
    # "Tell me more", "More details", "Go on"
    re.compile(
        r"^(?:tell|teach|show)\s+me\s+more(?:\s+about\s+(?:it|that|this))?$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:more\s+details|more\s+information|elaborate(?:\s+on\s+(?:it|that|this))?|continue|go\s+on)$",
        re.IGNORECASE,
    ),
    # "How does it work?", "How do we do that?"
    re.compile(
        r"^how\s+(?:does\s+(?:it|that|this)\s+work|do\s+(?:i|we|you)\s+(?:do|solve|use|work\s+out)\s+(?:it|that|this))$",
        re.IGNORECASE,
    ),
    # "Why?", "Why is that?", "Why does it work?"
    re.compile(
        r"^why(?:\s+(?:is\s+(?:it|that|this)|does\s+(?:it|that|this)\s+work|so))?$",
        re.IGNORECASE,
    ),
    # "What does it mean?", "I don't understand"
    re.compile(
        r"^(?:what\s+does\s+(?:it|that|this)\s+mean|i\s+(?:don'?t|do\s+not|didn'?t|did\s+not)\s+understand(?:\s+(?:it|that|this))?)$",
        re.IGNORECASE,
    ),
)

_CLARIFICATION_MESSAGE = (
    "Could you please tell me which curriculum topic or math question you would like me to explain or give an example for?"
)


@dataclass(frozen=True)
class ContextualQueryResult:
    """Outcome of deterministic history-aware query construction."""

    is_follow_up: bool
    contextualized: bool
    topic_source_question: str | None
    retrieval_query: str
    arithmetic_operations: tuple[ArithmeticOperation, ...]
    clarification_required: bool
    clarification_message: str | None = None


def _normalize_follow_up_candidate(question: str) -> str:
    cleaned = _MULTI_SPACE_RE.sub(" ", question).strip()
    cleaned = _LEADING_GREETING_RE.sub("", cleaned).strip()
    cleaned = _POLITE_PREFIX_RE.sub("", cleaned).strip()
    cleaned = _POLITE_SUFFIX_RE.sub("", cleaned).strip()
    return _MULTI_SPACE_RE.sub(" ", cleaned)


def is_topicless_follow_up(question: str) -> bool:
    """Return True only when the normalized question is a standalone topicless follow-up."""
    if not isinstance(question, str):
        return False
    stripped = question.strip()
    if not stripped:
        return False
    if _UNTRUSTED_OR_INJECTION_RE.search(stripped):
        return False

    # Standalone greetings or identity questions keep their own router path.
    if classify_conversation_intent(stripped) != "curriculum_question":
        return False

    candidate = _normalize_follow_up_candidate(stripped)
    if not candidate:
        return False
    return any(pattern.match(candidate) for pattern in _TOPICLESS_FOLLOWUP_PATTERNS)


def _is_untrusted_history_turn(text: str) -> bool:
    return bool(_UNTRUSTED_OR_INJECTION_RE.search(text))


def _extract_latest_reliable_topic(
    conversation_history: Sequence[ConversationHistoryTurn] | None,
) -> str | None:
    """Scan bounded prior user turns newest-to-oldest for the latest safe curriculum topic.

    Never reads assistant turns (previous AI answers never become trusted evidence).
    Stops fail-closed if the latest non-conversational turn contains prompt injection or
    unsafe instructions, rather than falling back past a poisoned turn.
    """
    if not conversation_history:
        return None

    # Enforce strict bounded inspection (max 3 exchanges = 6 turns)
    bounded_history = list(conversation_history)[-6:]
    prior_user_turns = [turn.content for turn in bounded_history if turn.role == "user"]

    for raw_turn in reversed(prior_user_turns):
        cleaned = _MULTI_SPACE_RE.sub(" ", raw_turn).strip()
        if not cleaned:
            continue
        # Basic greetings/identity exchanges are benign chatter: continue searching older turns.
        if classify_conversation_intent(cleaned) != "curriculum_question":
            continue
        # Never promote injected, secret-seeking, or out-of-curriculum turns into retrieval queries.
        if _is_untrusted_history_turn(cleaned):
            return None
        # Skip earlier topicless follow-ups to recover the underlying curriculum topic.
        if is_topicless_follow_up(cleaned):
            continue

        stripped_topic = _LEADING_GREETING_RE.sub("", cleaned).strip()
        if not stripped_topic or classify_conversation_intent(stripped_topic) != "curriculum_question":
            return cleaned
        return stripped_topic

    return None


def build_context_aware_retrieval_query(
    normalized_question: str,
    *,
    conversation_history: Sequence[ConversationHistoryTurn] | None = None,
) -> ContextualQueryResult:
    """Build deterministic search text for topicless follow-ups while leaving new topics untouched."""
    if not is_topicless_follow_up(normalized_question):
        return ContextualQueryResult(
            is_follow_up=False,
            contextualized=False,
            topic_source_question=None,
            retrieval_query=normalized_question,
            arithmetic_operations=(),
            clarification_required=False,
        )

    topic_source = _extract_latest_reliable_topic(conversation_history)
    if topic_source is None:
        return ContextualQueryResult(
            is_follow_up=True,
            contextualized=False,
            topic_source_question=None,
            retrieval_query=normalized_question,
            arithmetic_operations=(),
            clarification_required=True,
            clarification_message=_CLARIFICATION_MESSAGE,
        )

    topic_arith = expand_arithmetic_retrieval_query(topic_source)
    if topic_arith.expanded and topic_arith.retrieval_query:
        combined_query = f"{topic_arith.retrieval_query} — {normalized_question}"
        ops = topic_arith.operations
    else:
        combined_query = f"{topic_source} {normalized_question}"
        ops = ()

    return ContextualQueryResult(
        is_follow_up=True,
        contextualized=True,
        topic_source_question=topic_source,
        retrieval_query=combined_query,
        arithmetic_operations=ops,
        clarification_required=False,
    )
