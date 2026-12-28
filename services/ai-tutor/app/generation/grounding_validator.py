"""Practical deterministic grounding checks: citation alignment, metadata refs, math accuracy, and topic overlap."""

import ast
from fractions import Fraction
import re
from typing import Literal

from app.math.sympy_verifier import verify_question_with_sympy
from app.schemas.generation import AnswerValidationResult, GroundingCheckResult
from app.schemas.retrieval import RetrievedChunkRecord

_PURE_ARITH_RE = re.compile(r"^[0-9+\-*/^().\s]+$")
_MIXED_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.])(\d+)\s+(\d+/\d+)(?![A-Za-z0-9_.])")
_PERCENT_RE = re.compile(r"(?<![A-Za-z0-9_.])(\d+(?:\.\d+)?)%")
_OVERSIZED_LITERAL_RE = re.compile(r"\d{16,}")
_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_CLAUSE_SPLIT_RE = re.compile(r",\s+|(?<!\d),|,(?!\d{3}(?!\d))|[;\n\r]|:\s+|(?<!\d)\.(?!\d)")
_NUMBERED_LIST_PREFIX_RE = re.compile(r"^\s*\d+[.)]\s+")
_GUIDED_HINT_PROMPT_RE = re.compile(
    r"(?:what\s+(?:number|value|answer|result|do\s+you\s+get|is\s+the\s+(?:sum|difference|product|quotient|remainder|total|answer|result))|"
    r"can\s+you\s+(?:find|calculate|solve|finish|work\s+out|try)|"
    r"your\s+turn|try\s+(?:solving|calculating|finishing|adding|subtracting|multiplying|dividing)|"
    r"give\s+it\s+a\s+try)[^.!]*\?(?:\s*\[S\d+\]\.?)*\s*$",
    re.IGNORECASE,
)
_FINAL_ANSWER_CLAIM_RE = re.compile(
    r"\b(?:direct\s+answer|final\s+answer|therefore|thus|so\s+the\s+(?:answer|result|total|mean|interest)\s+is)\b"
    r"|\b(?:is|equals|=)\s*-?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*%|\s*/\s*\d+)?(?:\s*\[S\d+\])?\s*[.!]",
    re.IGNORECASE,
)
_PROSE_LEAD_RE = re.compile(
    r"^(?:.*?\b(?:[A-Za-z]{2,}(?<!sqrt)(?<!sin)(?<!cos)(?<!tan)|is|so|or|to|of|by|in|if|at)\b[\s:,]*)+",
    re.IGNORECASE,
)
_PROSE_TAIL_RE = re.compile(r"(?:\[S\d+\]|\s+(?:and|or|which|since|because|so|in|step|from|for)\b).*$", re.IGNORECASE)
_PAGE_CLAIM_RE = re.compile(r"\bpages?\s+(\d{1,5})\b", re.IGNORECASE)
_CHAPTER_CLAIM_RE = re.compile(r"\bchapter\s+(\d{1,4})\b", re.IGNORECASE)
_LESSON_CLAIM_RE = re.compile(r"\blesson\s+(\d{1,4})\b", re.IGNORECASE)
_ABSTENTION_PHRASE_RE = re.compile(
    r"\b(?:i do not have enough information|not covered in the provided curriculum|cannot answer from the provided excerpts)\b",
    re.IGNORECASE,
)
_STOPWORDS = frozenset(
    {
        "about", "after", "again", "also", "because", "before", "between", "could", "does",
        "from", "have", "here", "into", "just", "more", "only", "other", "same", "should",
        "some", "such", "than", "that", "their", "them", "then", "there", "these", "they",
        "this", "those", "through", "very", "what", "when", "where", "which", "while", "with",
        "would", "your", "answer", "based", "question", "student", "explained", "explain",
    }
)

EvalStatus = Literal["ok", "zero_division", "unsupported"]

_MAX_EXPR_CHARS = 256
_MAX_AST_DEPTH = 20
_MAX_AST_NODES = 96
_MAX_NUMERATOR = 10**18
_MAX_DENOMINATOR = 10**12


def _normalize_arith_notation(expr: str) -> str:
    """Normalize Unicode math operators, mixed numbers, and percentages into safe ASCII math."""
    normalized = (
        expr.strip()
        .replace("\u00d7", "*")
        .replace("\u00b7", "*")
        .replace("\u22c5", "*")
        .replace("\u00f7", "/")
        .replace("\u2212", "-")
        .replace("\u00b2", "^2")
        .replace("\u00b3", "^3")
    )
    normalized = _THOUSANDS_COMMA_RE.sub("", normalized)
    normalized = _MIXED_NUMBER_RE.sub(r"(\1+\2)", normalized)
    normalized = _PERCENT_RE.sub(r"(\1/100)", normalized)
    return normalized


def _safe_eval_arith_with_status(expr: str) -> tuple[Fraction | None, EvalStatus]:
    """
    Safely evaluate bounded pure numeric expressions using AST and exact Fractions.

    Distinguishes unsupported/non-numeric/oversized notation ('unsupported') from explicit
    division by zero ('zero_division') and valid evaluated Fractions ('ok').
    """
    stripped = expr.strip()
    if not stripped or len(stripped) > _MAX_EXPR_CHARS:
        return None, "unsupported"
    if _OVERSIZED_LITERAL_RE.search(stripped):
        return None, "unsupported"

    cleaned = _normalize_arith_notation(stripped)
    if not cleaned or not _PURE_ARITH_RE.match(cleaned):
        return None, "unsupported"
    cleaned = cleaned.replace("^", "**")

    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError:
        return None, "unsupported"

    node_count = [0]

    def _check_bounds(val: Fraction) -> Fraction:
        if abs(val.numerator) > _MAX_NUMERATOR or val.denominator > _MAX_DENOMINATOR:
            raise ValueError("Numeric result exceeds deterministic bounds")
        return val

    def _eval_node(node: ast.AST, depth: int = 0) -> Fraction:
        if depth > _MAX_AST_DEPTH:
            raise ValueError("Expression nesting exceeds deterministic depth limit")
        node_count[0] += 1
        if node_count[0] > _MAX_AST_NODES:
            raise ValueError("Expression AST size exceeds deterministic node limit")

        if isinstance(node, ast.Expression):
            return _eval_node(node.body, depth + 1)
        if isinstance(node, ast.Constant) and not isinstance(node.value, bool) and isinstance(node.value, (int, float)):
            return _check_bounds(Fraction(str(node.value)))
        if isinstance(node, ast.UnaryOp):
            operand = _eval_node(node.operand, depth + 1)
            if isinstance(node.op, ast.UAdd):
                return +operand
            if isinstance(node.op, ast.USub):
                return -operand
            raise ValueError("Unsupported unary operator")
        if isinstance(node, ast.BinOp):
            left = _eval_node(node.left, depth + 1)
            right = _eval_node(node.right, depth + 1)
            if isinstance(node.op, ast.Add):
                return _check_bounds(left + right)
            if isinstance(node.op, ast.Sub):
                return _check_bounds(left - right)
            if isinstance(node.op, ast.Mult):
                return _check_bounds(left * right)
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise ZeroDivisionError("Division by zero")
                return _check_bounds(left / right)
            if isinstance(node.op, ast.Pow):
                if right.denominator != 1 or abs(right.numerator) > 20:
                    raise ValueError("Exponent out of deterministic bounds")
                if right.numerator < 0 and left == 0:
                    raise ZeroDivisionError("Zero raised to negative power")
                if abs(right.numerator) > 2 and abs(left) > 10_000:
                    raise ValueError("Base out of deterministic bounds for exponent")
                return _check_bounds(left ** right.numerator)
            raise ValueError("Unsupported binary operator")
        raise ValueError("Unsupported AST node")

    try:
        return _eval_node(tree), "ok"
    except ZeroDivisionError:
        return None, "zero_division"
    except Exception:
        return None, "unsupported"


def _safe_eval_arith(expr: str) -> Fraction | None:
    """Backward-compatible wrapper returning Fraction on success or None otherwise."""
    val, status = _safe_eval_arith_with_status(expr)
    return val if status == "ok" else None


def _trim_equation_lhs(segment: str) -> str:
    """Strip leading prose words or list numbers without splitting algebraic prefixes like '2x' or 'a^2'."""
    cleaned = _NUMBERED_LIST_PREFIX_RE.sub("", segment.strip()).strip()
    if cleaned.startswith("**"):
        cleaned = cleaned[2:].strip()
    match = _PROSE_LEAD_RE.match(cleaned)
    if match:
        candidate = cleaned[match.end() :].strip()
        if candidate:
            return candidate
    return cleaned


def _trim_equation_rhs(segment: str) -> str:
    """Strip trailing citations or prose conjunctions cleanly."""
    cleaned = _PROSE_TAIL_RE.sub("", segment).strip()
    if cleaned.endswith("**"):
        cleaned = cleaned[:-2].strip()
    return cleaned.rstrip(".,;:!?]) ") if not cleaned.endswith(")") else cleaned.rstrip(".,;:!? ")


def _contains_math_operation(expr: str) -> bool:
    return any(
        op in expr
        for op in ("+", "-", "*", "/", "^", "%", "\u00d7", "\u00f7", "\u2212", "\u00b2", "\u00b3")
    )


def _check_arithmetic_consistency(answer: str) -> tuple[bool, list[str]]:
    """
    Detect numeric contradictions and division-by-zero claims in arithmetic equations.

    Algebraic expressions (containing variable letters like '2x + 5 = 15') or unsupported
    notation are treated as unsupported rather than misclassified as contradictions.
    """
    issues: list[str] = []
    for clause in _CLAUSE_SPLIT_RE.split(answer):
        if "=" not in clause:
            continue
        raw_parts = clause.split("=")
        if len(raw_parts) < 2:
            continue
        sides: list[str] = []
        for idx, part in enumerate(raw_parts):
            side = part.strip()
            if idx == 0:
                side = _trim_equation_lhs(side)
            if idx == len(raw_parts) - 1:
                side = _trim_equation_rhs(side)
            sides.append(side)

        for idx in range(len(sides) - 1):
            lhs_raw, rhs_raw = sides[idx], sides[idx + 1]
            if not lhs_raw or not rhs_raw:
                continue
            if not (_contains_math_operation(lhs_raw) or _contains_math_operation(rhs_raw)):
                continue

            lhs_val, lhs_status = _safe_eval_arith_with_status(lhs_raw)
            rhs_val, rhs_status = _safe_eval_arith_with_status(rhs_raw)
            if lhs_status == "zero_division" or rhs_status == "zero_division":
                issues.append(
                    f"Invalid division by zero in mathematical expression: '{lhs_raw} = {rhs_raw}'."
                )
                continue
            if lhs_val is None or rhs_val is None:
                # Unsupported/algebraic notation (e.g. '2x + 5 = 15'): skip safely.
                continue
            if abs(lhs_val - rhs_val) > Fraction(1, 10000):
                issues.append(
                    f"Arithmetic contradiction detected in explanation: '{lhs_raw} = {rhs_raw}'."
                )
    return len(issues) == 0, issues


def _extract_content_tokens(text: str) -> set[str]:
    tokens = set()
    normalized = _THOUSANDS_COMMA_RE.sub("", text).lower()
    for raw in re.findall(r"[A-Za-z0-9/]+", normalized):
        if re.fullmatch(r"s\d+", raw):
            continue
        if len(raw) >= 3 and raw not in _STOPWORDS:
            tokens.add(raw)
    return tokens


def _tokens_share_overlap(ans_tokens: set[str], ref_tokens: set[str]) -> bool:
    if ans_tokens & ref_tokens:
        return True
    ans_stems = {t[:4] for t in ans_tokens if len(t) >= 4 and t.isalpha()}
    ref_stems = {t[:4] for t in ref_tokens if len(t) >= 4 and t.isalpha()}
    return bool(ans_stems & ref_stems)


class GroundingValidator:
    """
    Perform deterministic citation, metadata-reference, arithmetic, and topic-overlap checks.

    Important: Deterministic validation confirms citation IDs, source page/chapter/lesson
    references, pure numeric equalities, and gross lexical relevance. It does NOT perform
    complete NLI semantic entailment verification of arbitrary prose explanations without human
    or secondary semantic verification.
    """

    def validate(
        self,
        *,
        question: str,
        validation: AnswerValidationResult,
        active_chunks: list[RetrievedChunkRecord],
    ) -> GroundingCheckResult:
        if not validation.valid:
            return GroundingCheckResult(
                grounded=False,
                citation_alignment_ok=False,
                math_consistency_ok=False,
                addresses_question_ok=False,
                unsupported_reference_ok=False,
                metadata_reference_ok=False,
                topic_overlap_ok=False,
                failure_code=validation.failure_code or "ANSWER_VALIDATION_FAILED",
                issues=list(validation.issues),
            )

        if validation.normalized_status in ("insufficient_context", "refused"):
            return GroundingCheckResult(
                grounded=True,
                citation_alignment_ok=True,
                math_consistency_ok=True,
                addresses_question_ok=True,
                unsupported_reference_ok=True,
                metadata_reference_ok=True,
                topic_overlap_ok=True,
            )

        chunk_by_id = {c.citation_id: c for c in active_chunks}

        # 1. Citation alignment against active post-budget chunks
        missing = [cid for cid in validation.validated_citation_ids if cid not in chunk_by_id]
        if missing:
            return GroundingCheckResult(
                grounded=False,
                citation_alignment_ok=False,
                math_consistency_ok=True,
                addresses_question_ok=True,
                unsupported_reference_ok=True,
                failure_code="UNALIGNED_CITATION_AFTER_BUDGET",
                issues=[f"Cited source ID(s) not present in budgeted context: {', '.join(missing)}."],
            )
        cited_chunks = [chunk_by_id[cid] for cid in validation.validated_citation_ids]

        # 2. Check explicit page claims vs cited source pages
        allowed_pages = {c.page_number for c in cited_chunks}
        for page_str in _PAGE_CLAIM_RE.findall(validation.normalized_answer):
            if int(page_str) not in allowed_pages:
                return GroundingCheckResult(
                    grounded=False,
                    citation_alignment_ok=True,
                    math_consistency_ok=True,
                    addresses_question_ok=True,
                    unsupported_reference_ok=False,
                    metadata_reference_ok=False,
                    failure_code="FABRICATED_PAGE_REFERENCE",
                    issues=[
                        f"Answer cited page {page_str}, which is not in retrieved source pages {sorted(allowed_pages)}."
                    ],
                )

        # 3. Check explicit Chapter / Lesson number claims vs cited source metadata
        chapter_corpus = " ".join(f"{c.chapter} {c.document_title} {c.text}" for c in cited_chunks)
        for ch_str in _CHAPTER_CLAIM_RE.findall(validation.normalized_answer):
            if not re.search(rf"\bchapter\s+{re.escape(ch_str)}\b", chapter_corpus, re.IGNORECASE):
                return GroundingCheckResult(
                    grounded=False,
                    citation_alignment_ok=True,
                    math_consistency_ok=True,
                    addresses_question_ok=True,
                    unsupported_reference_ok=False,
                    metadata_reference_ok=False,
                    failure_code="FABRICATED_CHAPTER_REFERENCE",
                    issues=[f"Answer referenced Chapter {ch_str}, which is absent from cited sources."],
                )

        lesson_corpus = " ".join(f"{c.lesson} {c.document_title} {c.text}" for c in cited_chunks)
        for les_str in _LESSON_CLAIM_RE.findall(validation.normalized_answer):
            if not re.search(rf"\blesson\s+{re.escape(les_str)}\b", lesson_corpus, re.IGNORECASE):
                return GroundingCheckResult(
                    grounded=False,
                    citation_alignment_ok=True,
                    math_consistency_ok=True,
                    addresses_question_ok=True,
                    unsupported_reference_ok=False,
                    metadata_reference_ok=False,
                    failure_code="FABRICATED_LESSON_REFERENCE",
                    issues=[f"Answer referenced Lesson {les_str}, which is absent from cited sources."],
                )

        # 4. Deterministic arithmetic consistency check
        math_ok, math_issues = _check_arithmetic_consistency(validation.normalized_answer)
        if not math_ok:
            return GroundingCheckResult(
                grounded=False,
                citation_alignment_ok=True,
                math_consistency_ok=False,
                addresses_question_ok=True,
                unsupported_reference_ok=True,
                failure_code="MATHEMATICAL_CONTRADICTION",
                issues=math_issues,
            )

        # 4b. SymPy independent question-answer verification for deterministic calculations
        sympy_res = None if " or " in question.lower() else verify_question_with_sympy(question)
        if (
            sympy_res is not None
            and sympy_res.verified
            and sympy_res.kind in ("percentage", "simple_interest", "proportion", "statistics_mean", "equation_solve")
            and sympy_res.exact_answer
        ):
            expected_val = sympy_res.exact_answer.split("=")[-1].strip()
            if expected_val and re.fullmatch(r"-?\d+(?:/\d+)?", expected_val):
                ans_no_commas = _THOUSANDS_COMMA_RE.sub("", validation.normalized_answer)
                candidates = [expected_val]
                if "/" in expected_val:
                    frac_val = Fraction(expected_val)
                    if frac_val.denominator != 0:
                        dec_val = float(frac_val)
                        dec_str = f"{dec_val:g}"
                        if dec_str not in candidates:
                            candidates.append(dec_str)
                matched_expected = any(
                    re.search(rf"(?<![\d.]){re.escape(cand)}(?!\d|\.\d)", ans_no_commas)
                    for cand in candidates
                )
                is_guided_scaffold = (
                    not matched_expected
                    and _GUIDED_HINT_PROMPT_RE.search(validation.normalized_answer) is not None
                    and _FINAL_ANSWER_CLAIM_RE.search(validation.normalized_answer) is None
                )
                if not matched_expected and not is_guided_scaffold:
                    return GroundingCheckResult(
                        grounded=False,
                        citation_alignment_ok=True,
                        math_consistency_ok=False,
                        addresses_question_ok=True,
                        unsupported_reference_ok=True,
                        failure_code="MATHEMATICAL_CONTRADICTION",
                        issues=[
                            f"Answer does not match SymPy-verified result ({sympy_res.exact_answer})."
                        ],
                    )

        # 5. Contradictory abstention phrasing inside an "answered" response
        if _ABSTENTION_PHRASE_RE.search(validation.normalized_answer):
            return GroundingCheckResult(
                grounded=False,
                citation_alignment_ok=True,
                math_consistency_ok=True,
                addresses_question_ok=False,
                unsupported_reference_ok=True,
                failure_code="CONTRADICTORY_ANSWER_STATUS",
                issues=["Response reported status='answered' while stating context was insufficient."],
            )

        # 6. Gross off-topic / completely unrelated answer guard (preserves multilingual equivalents via stems/numbers)
        ans_tokens = _extract_content_tokens(validation.normalized_answer)
        ref_tokens = _extract_content_tokens(
            question
            + " "
            + " ".join(
                f"{c.document_title} {c.chapter} {c.lesson} {c.topic} {c.text}"
                for c in cited_chunks
            )
        )
        if len(ans_tokens) >= 5 and len(ref_tokens) >= 3 and not _tokens_share_overlap(ans_tokens, ref_tokens):
            return GroundingCheckResult(
                grounded=False,
                citation_alignment_ok=True,
                math_consistency_ok=True,
                addresses_question_ok=False,
                unsupported_reference_ok=False,
                topic_overlap_ok=False,
                failure_code="UNRELATED_GROUNDING_MISMATCH",
                issues=["Generated answer shares no topical vocabulary or numeric terms with cited sources."],
            )

        return GroundingCheckResult(
            grounded=True,
            citation_alignment_ok=True,
            math_consistency_ok=True,
            addresses_question_ok=True,
            unsupported_reference_ok=True,
            metadata_reference_ok=True,
            topic_overlap_ok=True,
            warnings=[
                "Deterministic citation, metadata-reference, arithmetic, and lexical-relevance checks passed; full semantic entailment is not guaranteed without human or semantic verification."
            ],
        )
