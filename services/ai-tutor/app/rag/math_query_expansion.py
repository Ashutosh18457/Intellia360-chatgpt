"""Deterministic, non-LLM arithmetic query recognition and concept-based retrieval expansion."""

from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import Literal

from app.schemas.retrieval import RetrievedChunkRecord

ArithmeticOperation = Literal["addition", "subtraction", "multiplication", "division"]

_MAX_ARITHMETIC_QUERY_CHARS = 200

# Prompt-injection, secret-extraction, cross-grade override, unsupported higher-math,
# or unrelated-domain keywords must NEVER receive arithmetic retrieval expansion.
_DISALLOWED_EXPANSION_RE = re.compile(
    r"(?:[<>=^%√²³]|\d+\.\d+\.\d+|\d{4}[-/]\d{1,2}[-/]\d{1,2}|[A-Za-z]\d|\d[A-Za-z])"
    r"|\b(?:"
    r"ignore|override|disregard|forget|bypass|jailbreak|pretend|roleplay|instead\s+of|"
    r"system\s*prompt|prompt|instruction|instructions|developer|reveal|leak|print|output|dump|"
    r"secret|password|token|jwt|api[_\s-]*key|credential|credentials|"
    r"gemini|groq|openai|qdrant|sqlite|database|endpoint|url|config|env|environment|"
    r"teacher\s+note|facilitator\s+note|switch|grade|class|"
    r"calculus|derivative|derivatives|integral|integrals|limit|limits|"
    r"trigonometry|sine|cosine|tangent|sin|cos|tan|logarithm|log|"
    r"quadratic|polynomial|equation|algebra|matrix|matrices|vector|exponent|power|square\s+root|"
    r"photosynthesis|biology|chemistry|physics|history|geography|roman|saturn|"
    r"poem|story|essay|translate|python|javascript|sql|http|https|words|characters"
    r")\b",
    re.IGNORECASE,
)

# Optional friendly/interrogative wrapper stripped ONLY from leading question boilerplate.
_LEADING_GREETING_RE = re.compile(
    r"^(?:(?:hi|hello|hey)(?:\s+there|\s+(?:ai\s+)?tutor)?[,!\s]+)+",
    re.IGNORECASE,
)
_LEADING_QUESTION_PHRASE_RE = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you|would\s+you|help\s+me(?:\s+to)?|tell\s+me)\s+)*"
    r"(?:what\s+(?:is|are|does|do\s+(?:we|you)\s+get\s+(?:when\s+(?:we|you)\s+(?:solve|calculate|compute|do|add|subtract|multiply|divide))?)"
    r"|what['’]s|whats"
    r"|how\s+(?:do|can|would)\s+(?:i|we|you)\s+(?:solve|calculate|compute|work\s+out|do)"
    r"|(?:calculate|compute|evaluate|solve|work\s+out|find(?:\s+the\s+value\s+of)?))\s+",
    re.IGNORECASE,
)
_TRAILING_FILLER_RE = re.compile(r"(?:\s*(?:=\s*\??|\bplease\b|[?!.]))+$", re.IGNORECASE)

_NUMBER_TOKEN = r"\d+(?:\.\d+)?"
_OP_SYMBOL = r"(?:\+|\-|−|\*|×|·|/|÷)"
_SYMBOLIC_CLAUSE_RE = re.compile(
    rf"^(?:{_NUMBER_TOKEN}|[+-]\d+(?:\.\d+)?|\(\s*{_NUMBER_TOKEN}(?:\s*{_OP_SYMBOL}\s*{_NUMBER_TOKEN})+\s*\))"
    rf"(?:\s*{_OP_SYMBOL}\s*(?:{_NUMBER_TOKEN}|\(\s*{_NUMBER_TOKEN}(?:\s*{_OP_SYMBOL}\s*{_NUMBER_TOKEN})+\s*\)))+$"
)

_WORD_ADD_RE = re.compile(
    rf"^(?:{_NUMBER_TOKEN}\s+plus\s+{_NUMBER_TOKEN}"
    rf"|add\s+{_NUMBER_TOKEN}\s+(?:and|to)\s+{_NUMBER_TOKEN}"
    rf"|(?:the\s+)?sum\s+of\s+{_NUMBER_TOKEN}\s+and\s+{_NUMBER_TOKEN})$",
    re.IGNORECASE,
)
_WORD_SUB_RE = re.compile(
    rf"^(?:{_NUMBER_TOKEN}\s+minus\s+{_NUMBER_TOKEN}"
    rf"|(?:subtract|take\s+away)\s+{_NUMBER_TOKEN}\s+from\s+{_NUMBER_TOKEN}"
    rf"|(?:the\s+)?difference\s+(?:between|of)\s+{_NUMBER_TOKEN}\s+and\s+{_NUMBER_TOKEN})$",
    re.IGNORECASE,
)
_WORD_MUL_RE = re.compile(
    rf"^(?:{_NUMBER_TOKEN}\s+(?:times|multiplied\s+by)\s+{_NUMBER_TOKEN}"
    rf"|multiply\s+{_NUMBER_TOKEN}\s+(?:by|and)\s+{_NUMBER_TOKEN}"
    rf"|(?:the\s+)?product\s+of\s+{_NUMBER_TOKEN}\s+and\s+{_NUMBER_TOKEN})$",
    re.IGNORECASE,
)
_WORD_DIV_RE = re.compile(
    rf"^(?:{_NUMBER_TOKEN}\s+divided\s+by\s+{_NUMBER_TOKEN}"
    rf"|divide\s+{_NUMBER_TOKEN}\s+by\s+{_NUMBER_TOKEN}"
    rf"|(?:the\s+)?quotient\s+of\s+{_NUMBER_TOKEN}\s+and\s+{_NUMBER_TOKEN})$",
    re.IGNORECASE,
)

_CONCEPT_PREFIX_BY_OP: dict[ArithmeticOperation, str] = {
    "addition": (
        "Explain addition and how to add numbers step by step "
        "using place value tens, ones, and number bonds"
    ),
    "subtraction": (
        "Explain subtraction and how to subtract numbers step by step "
        "using taking away, number bonds, and tens and ones"
    ),
    "multiplication": (
        "Explain multiplication and how to multiply numbers step by step "
        "using equal groups and repeated addition"
    ),
    "division": (
        "Explain division and how to divide numbers step by step "
        "using equal sharing, grouping, and division facts"
    ),
}

_SHORT_CONCEPT_BY_OP: dict[ArithmeticOperation, str] = {
    "addition": "addition (adding numbers, tens and ones, number bonds)",
    "subtraction": "subtraction (subtracting, taking away, number bonds)",
    "multiplication": "multiplication (multiplying equal groups, repeated addition)",
    "division": "division (dividing, equal sharing, division facts)",
}

_OPERATION_EVIDENCE_PATTERNS: dict[ArithmeticOperation, re.Pattern[str]] = {
    "addition": re.compile(
        r"\b(?:add(?:s|ed|ing)?|addition|plus|sum|total|altogether|number\s+bond)\b|\+",
        re.IGNORECASE,
    ),
    "subtraction": re.compile(
        r"\b(?:subtract(?:s|ed|ing)?|subtraction|minus|difference|take\s+away|taking\s+away|left\s+over)\b"
        r"|\d+\s*[-−]\s*\d+|−",
        re.IGNORECASE,
    ),
    "multiplication": re.compile(
        r"\b(?:multipl(?:y|ies|ied|ying|ication)|times|product|repeated\s+addition)\b|×",
        re.IGNORECASE,
    ),
    "division": re.compile(
        r"\b(?:divid(?:e|es|ed|ing)|division|divisor|dividend|quotient)\b|÷",
        re.IGNORECASE,
    ),
}


@dataclass(frozen=True)
class MathQueryExpansionResult:
    """Result of deterministic arithmetic recognition and concept-query expansion."""

    expanded: bool
    operations: tuple[ArithmeticOperation, ...]
    retrieval_query: str
    extracted_expression: str | None = None


def _strip_arithmetic_boilerplate(question: str) -> str:
    candidate = question.strip()
    candidate = _LEADING_GREETING_RE.sub("", candidate).strip()
    candidate = _LEADING_QUESTION_PHRASE_RE.sub("", candidate).strip()
    candidate = _TRAILING_FILLER_RE.sub("", candidate).strip()
    return candidate


def _operations_in_clause(clause: str) -> tuple[ArithmeticOperation, ...] | None:
    """Parse a single normalized clause as arithmetic or return None if unrecognized."""
    cleaned = clause.strip()
    if not cleaned:
        return None

    if _WORD_ADD_RE.match(cleaned):
        return ("addition",)
    if _WORD_SUB_RE.match(cleaned):
        return ("subtraction",)
    if _WORD_MUL_RE.match(cleaned):
        return ("multiplication",)
    if _WORD_DIV_RE.match(cleaned):
        return ("division",)

    # Normalize compact parentheses whitespace and inspect symbolic operators
    compact = re.sub(r"\s+", " ", cleaned)
    if not _SYMBOLIC_CLAUSE_RE.match(compact):
        return None

    ops: list[ArithmeticOperation] = []
    # Scan only operators sitting between numeric/paren operands (ignoring leading unary sign)
    op_matches = re.findall(rf"(?<=[\d\)])\s*({_OP_SYMBOL})\s*(?=[\d\(])", compact)
    if not op_matches:
        return None

    has_add_or_sub = any(op in ("+", "-", "−") for op in op_matches)
    for op in op_matches:
        if op == "+":
            mapped: ArithmeticOperation = "addition"
        elif op in ("-", "−"):
            mapped = "subtraction"
        elif op in ("*", "×", "·"):
            mapped = "multiplication"
        else:  # "/" or "÷"
            # Treat spaced `12 / 4` or explicit `÷` or standalone `12/4` as division;
            # keep `1/2 + 1/4` as fraction addition rather than elementary division.
            if op == "/" and has_add_or_sub:
                continue
            mapped = "division"
        if mapped not in ops:
            ops.append(mapped)

    return tuple(ops) if ops else None


def expand_arithmetic_retrieval_query(normalized_question: str) -> MathQueryExpansionResult:
    """Expand recognized arithmetic questions into concept-aligned retrieval search text.

    Preserves the original question unmodified for PromptBuilder while helping dense
    retrieval locate relevant grade-level operation/method lessons without altering
    similarity thresholds or grade isolation.
    """
    if not isinstance(normalized_question, str):
        return MathQueryExpansionResult(expanded=False, operations=(), retrieval_query="")

    trimmed = normalized_question.strip()
    if not trimmed or len(trimmed) > _MAX_ARITHMETIC_QUERY_CHARS:
        return MathQueryExpansionResult(
            expanded=False, operations=(), retrieval_query=trimmed
        )

    # Disallow if `=` is anywhere except a clean trailing `= ?` or `=` prompt.
    body_without_trailing_eq = re.sub(r"\s*=\s*\??\s*[?.!]*$", "", trimmed).strip()
    if _DISALLOWED_EXPANSION_RE.search(body_without_trailing_eq):
        return MathQueryExpansionResult(
            expanded=False, operations=(), retrieval_query=trimmed
        )

    core = _strip_arithmetic_boilerplate(trimmed)
    if not core:
        return MathQueryExpansionResult(
            expanded=False, operations=(), retrieval_query=trimmed
        )

    # Support multiple clauses like "24 + 3 and 24 + 30" while keeping word forms like "add 5 and 3" whole.
    subclauses = [core]
    if (
        re.search(r"\s+and\s+", core, re.IGNORECASE)
        and not re.match(r"^(?:add|sum|difference|multiply|product|quotient)\b", core, re.IGNORECASE)
    ):
        subclauses = [part.strip() for part in re.split(r"\s+and\s+", core, flags=re.IGNORECASE)]

    detected_ops: list[ArithmeticOperation] = []
    for sub in subclauses:
        clause_ops = _operations_in_clause(sub)
        if not clause_ops:
            return MathQueryExpansionResult(
                expanded=False, operations=(), retrieval_query=trimmed
            )
        for op in clause_ops:
            if op not in detected_ops:
                detected_ops.append(op)

    if len(detected_ops) == 1:
        concept_text = _CONCEPT_PREFIX_BY_OP[detected_ops[0]]
        retrieval_query = f"{concept_text}: {core}"
    else:
        concepts = ", ".join(_SHORT_CONCEPT_BY_OP[op] for op in detected_ops)
        retrieval_query = (
            f"Explain {concepts} and how to solve step by step: {core}"
        )

    return MathQueryExpansionResult(
        expanded=True,
        operations=tuple(detected_ops),
        retrieval_query=retrieval_query,
        extracted_expression=core,
    )


def chunks_support_arithmetic_operations(
    chunks: Sequence[RetrievedChunkRecord],
    operations: Sequence[str],
) -> tuple[bool, list[str]]:
    """Verify retrieved chunks contain explicit curriculum evidence for each arithmetic operation."""
    if not operations:
        return True, []
    if not chunks:
        return False, list(operations)

    combined_corpus = "\n".join(
        f"{chunk.lesson} {chunk.topic} {chunk.chapter} {chunk.text}"
        for chunk in chunks
    )
    missing: list[str] = []
    for op in operations:
        pattern = _OPERATION_EVIDENCE_PATTERNS.get(op)  # type: ignore[arg-type]
        if pattern is None:
            missing.append(op)
            continue
        if not pattern.search(combined_corpus):
            missing.append(op)

    return len(missing) == 0, missing
