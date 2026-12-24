"""Deterministic response handler bridging classified intents to predefined messages."""

from dataclasses import dataclass

from app.conversation.intent_classifier import (
    ConversationIntent,
    classify_conversation_intent,
)
from app.conversation.responses import CONVERSATIONAL_RESPONSES


@dataclass(frozen=True)
class ConversationMatch:
    """Result of basic conversational intent classification."""

    intent: ConversationIntent
    is_conversational: bool
    response_text: str | None = None


def handle_basic_conversation(question: str) -> ConversationMatch:
    """Return a predefined safe response for standalone conversational/identity intents.

    Returns `is_conversational=False` for curriculum questions, mixed intents,
    or suspicious queries so they proceed cleanly through the RAG pipeline.
    """
    intent = classify_conversation_intent(question)
    if intent == "curriculum_question":
        return ConversationMatch(intent=intent, is_conversational=False, response_text=None)

    response = CONVERSATIONAL_RESPONSES.get(intent)
    if response is None:
        return ConversationMatch(
            intent="curriculum_question", is_conversational=False, response_text=None
        )
    return ConversationMatch(intent=intent, is_conversational=True, response_text=response)
