"""Deterministic standalone rule-based classifier for basic conversation and identity intents."""

import re
from typing import Literal

ConversationIntent = Literal[
    "greeting",
    "good_morning",
    "good_afternoon",
    "good_evening",
    "good_night",
    "how_are_you",
    "gratitude",
    "farewell",
    "chatbot_name",
    "chatbot_identity",
    "chatbot_creator",
    "chatbot_capabilities",
    "curriculum_question",
]

# Prompt-injection, secret-extraction, identity-override, or explicit grade/math signals
# must ALWAYS bypass deterministic conversational shortcuts cleanly.
_SECURITY_OR_MATH_BYPASS_RE = re.compile(
    r"(?:\d|[+=*/^<>%])"
    r"|\b(?:"
    r"system\s*prompt|prompt|instruction|instructions|developer\s*mode|jailbreak|bypass|"
    r"ignore|override|pretend|instead\s+of|reveal|leak|secret|password|token|jwt|"
    r"api[_\s-]*key|gemini|groq|openai|qdrant|sqlite|database|endpoint|url|config|"
    r"env|grade\s*\d*|math|addition|subtract|subtraction|multiply|multiplication|"
    r"divide|division|fraction|fractions|algebra|geometry|calculate|solve|explain|"
    r"example|homework|quiz|lesson|chapter|topic"
    r")\b",
    re.IGNORECASE,
)

_TRAILING_LEADING_PUNCT_RE = re.compile(r"^[\s!?.,;:~\"'`\-_]+|[\s!?.,;:~\"'`\-_]+$")
_MULTI_SPACE_RE = re.compile(r"\s+")
_OPTIONAL_GREETING_PREFIX_RE = re.compile(r"^(?:hi|hello|hey)\s+", re.IGNORECASE)

# Elongated single-word greetings: e.g., hii, hiii, heyy, hellooo, byeee.
_ELONGATED_EXACT: dict[str, str] = {}
_EXACT_TYPO_NORMALIZATIONS: dict[str, str] = {
    "hii": "hi",
    "hiii": "hi",
    "hiiii": "hi",
    "helo": "hello",
    "helloo": "hello",
    "hellooo": "hello",
    "heyy": "hey",
    "heyyy": "hey",
    "byee": "bye",
    "byeee": "bye",
    "good moring": "good morning",
    "good mornin": "good morning",
    "good mornng": "good morning",
    "gud morning": "good morning",
    "gd morning": "good morning",
    "good afternon": "good afternoon",
    "gud afternoon": "good afternoon",
    "good evning": "good evening",
    "good evenng": "good evening",
    "gud evening": "good evening",
    "goodnight": "good night",
    "good nite": "good night",
    "gud night": "good night",
    "thankyou": "thank you",
    "thank u": "thank you",
    "thankyou so much": "thank you",
    "thnx": "thanks",
    "tnx": "thanks",
    "how r u": "how are you",
    "how r you": "how are you",
    "how are u": "how are you",
    "whats your name": "what is your name",
    "what s your name": "what is your name",
    "whos your developer": "who is your developer",
    "who s your developer": "who is your developer",
    "whos your creator": "who is your creator",
    "who s your creator": "who is your creator",
    "tell me ur name": "what is your name",
}

_INTENT_PHRASES: list[tuple[ConversationIntent, frozenset[str]]] = [
    (
        "greeting",
        frozenset(
            {
                "hi",
                "hello",
                "hey",
                "hi there",
                "hello there",
                "hey there",
                "hi tutor",
                "hello tutor",
                "hey tutor",
                "hi ai tutor",
                "hello ai tutor",
                "hi intellia",
                "hello intellia",
                "hello intellia ai tutor",
                "namaste",
            }
        ),
    ),
    ("good_morning", frozenset({"good morning", "gm"})),
    ("good_afternoon", frozenset({"good afternoon", "ga", "gf"})),
    ("good_evening", frozenset({"good evening", "ge"})),
    ("good_night", frozenset({"good night", "gn"})),
    (
        "how_are_you",
        frozenset(
            {
                "how are you",
                "how are you doing",
                "how do you do",
                "how is it going",
                "hows it going",
            }
        ),
    ),
    (
        "gratitude",
        frozenset(
            {
                "thank you",
                "thanks",
                "thx",
                "thank you very much",
                "thank you so much",
                "thanks a lot",
                "many thanks",
            }
        ),
    ),
    (
        "farewell",
        frozenset(
            {
                "bye",
                "goodbye",
                "good bye",
                "bye bye",
                "see you",
                "see you later",
                "see ya",
                "take care",
            }
        ),
    ),
    (
        "chatbot_name",
        frozenset(
            {
                "what is your name",
                "tell me your name",
                "may i know your name",
                "your name please",
                "your name",
            }
        ),
    ),
    (
        "chatbot_identity",
        frozenset(
            {
                "who are you",
                "what are you",
                "tell me about yourself",
                "introduce yourself",
                "are you a bot",
                "are you a chatbot",
                "are you an ai",
                "are you human",
            }
        ),
    ),
    (
        "chatbot_creator",
        frozenset(
            {
                "who created you",
                "who developed you",
                "who built you",
                "who made you",
                "who is your developer",
                "who is your creator",
                "who programmed you",
                "who designed you",
                "how were you built",
                "how were you created",
                "how were you made",
            }
        ),
    ),
    (
        "chatbot_capabilities",
        frozenset(
            {
                "what can you do",
                "how can you help",
                "how can you help me",
                "what do you do",
                "what are your capabilities",
                "what can you help me with",
                "how do you work",
            }
        ),
    ),
]


def _normalize_utterance(text: str) -> str:
    lowered = text.lower()
    # Normalize curly apostrophes and strip inner apostrophes for contractions cleanly
    lowered = lowered.replace("’", "'").replace("'", "")
    cleaned = _TRAILING_LEADING_PUNCT_RE.sub("", lowered)
    # Replace internal commas/punctuation separating greeting phrases cleanly
    cleaned = re.sub(r"[,!;]+", " ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    if re.fullmatch(r"h+i{2,}", cleaned):
        cleaned = "hi"
    elif re.fullmatch(r"h+e+l+o+", cleaned):
        cleaned = "hello"
    elif re.fullmatch(r"h+e+y+", cleaned):
        cleaned = "hey"
    elif re.fullmatch(r"b+y+e+", cleaned):
        cleaned = "bye"
    return _EXACT_TYPO_NORMALIZATIONS.get(cleaned, cleaned)


def classify_conversation_intent(text: str) -> ConversationIntent:
    """Classify standalone basic conversation or identity utterances strictly without an LLM.

    Mixed-intent messages (e.g. "Hi, explain division"), math/curriculum questions,
    abbreviations embedded in other contexts (e.g. "500 gm"), and prompt-injection
    attempts always return `"curriculum_question"`.
    """
    if not isinstance(text, str) or not text.strip():
        return "curriculum_question"

    raw = text.strip()
    if len(raw) > 120:
        return "curriculum_question"

    if _SECURITY_OR_MATH_BYPASS_RE.search(raw):
        return "curriculum_question"

    normalized = _normalize_utterance(raw)
    if not normalized:
        return "curriculum_question"

    candidates = [normalized]
    without_prefix = _OPTIONAL_GREETING_PREFIX_RE.sub("", normalized, count=1).strip()
    if without_prefix and without_prefix != normalized:
        # Only allow stripping a leading "hi"/"hello"/"hey" when followed by a full
        # standalone identity or how-are-you question, never arbitrary text.
        candidates.append(_EXACT_TYPO_NORMALIZATIONS.get(without_prefix, without_prefix))

    for idx, candidate in enumerate(candidates):
        for intent, phrase_set in _INTENT_PHRASES:
            # Do not match bare greeting/farewell/gratitude via prefix-stripping tricks
            if idx > 0 and intent in ("greeting", "farewell", "gratitude"):
                continue
            if candidate in phrase_set:
                return intent

    return "curriculum_question"
