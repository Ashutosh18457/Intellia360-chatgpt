"""Local deterministic mathematical content validation for curriculum preparation."""

from fractions import Fraction
import re

from app.generation.grounding_validator import (
    _CLAUSE_SPLIT_RE,
    _contains_math_operation,
    _safe_eval_arith_with_status,
    _trim_equation_lhs,
    _trim_equation_rhs,
)
from app.schemas.curriculum_prep import MathValidationItem, MathValidationSummary
from app.schemas.knowledge import GradeId

# Patterns that specifically identify OCR-corrupted or structurally incomplete math in curriculum PDFs.
_MISSING_OPERAND_RE = re.compile(
    r"(?:\b\d+\s*[+\-×÷*/]\s*=|(?:^|\s)[+\-]\s*(?:gal|L|cm|m|kg|g|oz|lb|yd|ft|in)\.?\s*=|\b\d+\s*=\s*$)",
    re.IGNORECASE,
)
_CORRUPTED_TABLE_PAIR_RE = re.compile(r"\b(\d+)\s*[xX×]\s*(\d+)\s+(\d+)\b")
_SCRAMBLED_STACK_RE = re.compile(r"\bSTACK\s*\+\s*\d+.*?AAA\b", re.IGNORECASE)
_INCOMPLETE_TRAILING_EQ_RE = re.compile(r"(?:[+\-*/×÷]|=)\s*\d+\s*=\s*$")
_CONCAT_PLUS_FOUR_RE = re.compile(r"\b24242\s*=\s*\d+|\b2\+24\+94\s*\+")
_SIMPLE_COMPARE_RE = re.compile(r"(?<![A-Za-z0-9_.])(\d+(?:\.\d+)?)\s*([><])\s*(\d+(?:\.\d+)?)(?![A-Za-z0-9_]|\.\d)")


def _strip_same_currency(lhs: str, rhs: str) -> tuple[str, str, bool]:
    """Strip '$' or '¢' only when it does not mix incompatible currency units like $1 = 100¢."""
    has_dollar = "$" in lhs or "$" in rhs
    has_cent = "¢" in lhs or "¢" in rhs
    if has_dollar and has_cent:
        return lhs, rhs, False  # Unit conversion like $1 = 100¢ handled as unsupported/unit rule
    cleaned_l = lhs.replace("$", "").replace("¢", "").strip()
    cleaned_r = rhs.replace("$", "").replace("¢", "").strip()
    return cleaned_l, cleaned_r, True


def _strip_matching_units(lhs: str, rhs: str) -> tuple[str, str]:
    """Normalize identical unit suffixes on both sides (e.g. '12 cm - 3 cm = 9 cm')."""
    unit_pat = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:gal\.?|L|cm|m|kg|g|oz\.?|lb\.?|yd\.?|ft\.?|in\.?)\b", re.IGNORECASE)
    if unit_pat.search(lhs) and unit_pat.search(rhs):
        return unit_pat.sub(r"\1", lhs), unit_pat.sub(r"\1", rhs)
    return lhs, rhs


def validate_mathematical_content(
    *,
    text: str,
    grade: GradeId,
    lesson_number: int,
    lesson_title: str,
    page_number: int,
    start_index: int = 1,
) -> list[MathValidationItem]:
    """
    Validate equations, comparisons, and corrupted OCR math patterns locally via safe bounded AST.

    Distinguishes:
    - valid: evaluated arithmetic/comparison holds cleanly.
    - invalid: arithmetic equality fails or corrupted multiplication pair fails.
    - missing_operand: dangling operator / missing number before '='.
    - ambiguous: scrambled vertical stack, chained '=' mismatch, or concatenated OCR digits.
    - unsupported: algebraic formulas, mixed-unit identities ($1 = 100¢), or prose labels.
    """
    items: list[MathValidationItem] = []
    idx_counter = start_index

    def _add(
        expr: str,
        status,
        category,
        ctx: str,
        details: str,
    ) -> None:
        nonlocal idx_counter
        items.append(
            MathValidationItem(
                item_id=f"{grade}-L{lesson_number:02d}-p{page_number}-m{idx_counter}",
                grade=grade,
                lesson_number=lesson_number,
                lesson_title=lesson_title,
                page_number=page_number,
                expression=expr[:200],
                status=status,
                category=category,
                surrounding_context=ctx[:240],
                details=details,
            )
        )
        idx_counter += 1

    # 1. Line-level structural OCR checks (scrambled stacks, corrupted tables, missing operands)
    for raw_ln in text.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        if _SCRAMBLED_STACK_RE.search(ln):
            _add(ln, "ambiguous", "scrambled_vertical_arithmetic", ln, "Scrambled vertical stack OCR fragment.")
            continue
        if _CONCAT_PLUS_FOUR_RE.search(ln):
            _add(ln, "ambiguous", "malformed_equation", ln, "Likely OCR '+' misread as '4' (e.g. 24242=6).")
            continue

        # Check corrupted adjacent multiplication table entries like '5x5 15 6x5 50'
        pair_matches = _CORRUPTED_TABLE_PAIR_RE.findall(ln)
        if len(pair_matches) >= 2:
            for a_s, b_s, c_s in pair_matches:
                a_i, b_i, c_i = int(a_s), int(b_s), int(c_s)
                if a_i * b_i != c_i:
                    _add(
                        f"{a_s}x{b_s} {c_s}",
                        "invalid",
                        "corrupted_multiplication_table",
                        ln,
                        f"Table entry shows {a_i} x {b_i} next to {c_i} (expected {a_i * b_i}).",
                    )

    # 2. Clause-level equality checks
    for clause in _CLAUSE_SPLIT_RE.split(text):
        c_str = clause.strip()
        if not c_str:
            continue

        # Missing operand / dangling equals check (ignore pure leading '= Prose' label lines)
        if not c_str.lstrip().startswith("=") and (_MISSING_OPERAND_RE.search(c_str) or _INCOMPLETE_TRAILING_EQ_RE.search(c_str)):
            if "÷" in c_str or "+" in c_str or "-" in c_str or re.search(r"\b(?:gal|L|cm|m|kg|g|oz)\b", c_str, re.I):
                cat = (
                    "incomplete_measurement"
                    if re.search(r"\b(?:gal|L|cm|m|kg|g|oz|lb)\b", c_str, re.I)
                    else "missing_operand"
                )
                _add(c_str, "missing_operand", cat, c_str, "Incomplete equation or missing operand around '='.")
                continue

        # Check numeric comparisons like '25 > 19' even when in the same clause as an equality
        for cmp_m in _SIMPLE_COMPARE_RE.finditer(c_str):
            left_num = Fraction(cmp_m.group(1))
            op = cmp_m.group(2)
            right_num = Fraction(cmp_m.group(3))
            ok = (left_num > right_num) if op == ">" else (left_num < right_num)
            _add(
                cmp_m.group(0),
                "valid" if ok else "invalid",
                "comparison_expression",
                c_str,
                "Comparison holds." if ok else f"Numeric comparison '{cmp_m.group(0)}' does not hold.",
            )

        if "=" not in c_str:
            continue

        raw_parts = c_str.split("=")
        # Skip single leading/trailing visual diagram separators like '= Descending Order' or '5 Ones ='
        if any(not p.strip() for p in raw_parts):
            if any(op in c_str for op in ("+", "-", "*", "/", "÷", "×")):
                _add(c_str, "missing_operand", "missing_operand", c_str, "Expression has an empty side around '='.")
            continue
        # Detect OCR chained double-equals corruption like 36=4=9
        if len(raw_parts) == 3 and all(p.strip().isdigit() for p in raw_parts):
            a_i, b_i, c_i = int(raw_parts[0].strip()), int(raw_parts[1].strip()), int(raw_parts[2].strip())
            if not (a_i == b_i == c_i):
                _add(
                    c_str,
                    "invalid",
                    "suspicious_operator",
                    c_str,
                    f"Chained equality of unequal integers '{c_str}' (likely '÷' misread as '=').",
                )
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
                _add(f"{lhs_raw} = {rhs_raw}".strip(), "missing_operand", "missing_operand", c_str, "Empty side around '='.")
                continue
            if not (_contains_math_operation(lhs_raw) or _contains_math_operation(rhs_raw)):
                continue

            # Convert 'x'/'X' between digits (e.g. '3 x 4', '4x5') safely for evaluation check
            l_norm = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", " * ", lhs_raw)
            r_norm = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", " * ", rhs_raw)
            l_norm, r_norm, same_curr = _strip_same_currency(l_norm, r_norm)
            if not same_curr:
                _add(f"{lhs_raw} = {rhs_raw}", "unsupported", "algebraic_or_unit", c_str, "Cross-unit equivalence ($ vs ¢) preserved as curriculum notation.")
                continue
            l_norm, r_norm = _strip_matching_units(l_norm, r_norm)

            lhs_val, lhs_status = _safe_eval_arith_with_status(l_norm)
            rhs_val, rhs_status = _safe_eval_arith_with_status(r_norm)

            if lhs_status == "zero_division" or rhs_status == "zero_division":
                _add(f"{lhs_raw} = {rhs_raw}", "invalid", "arithmetic_equality", c_str, "Division by zero detected.")
            elif lhs_val is None or rhs_val is None:
                _add(
                    f"{lhs_raw} = {rhs_raw}",
                    "unsupported",
                    "algebraic_or_unit",
                    c_str,
                    "Contains symbolic variables, labels, or unsupported notation.",
                )
            elif abs(lhs_val - rhs_val) <= Fraction(1, 10000):
                _add(f"{lhs_raw} = {rhs_raw}", "valid", "arithmetic_equality", c_str, "Deterministic exact arithmetic match.")
            else:
                suspicious = "+" in lhs_raw and (
                    "divi" in lesson_title.lower()
                    or "shar" in lesson_title.lower()
                    or "multiplication" in lesson_title.lower()
                )
                _add(
                    f"{lhs_raw} = {rhs_raw}",
                    "invalid",
                    "suspicious_operator" if suspicious else "arithmetic_equality",
                    c_str,
                    f"LHS ({lhs_val}) != RHS ({rhs_val}).",
                )

    return items


def summarize_math_items(items: list[MathValidationItem]) -> MathValidationSummary:
    """Aggregate mathematical validation statuses deterministically."""
    return MathValidationSummary(
        total_checked=len(items),
        valid_count=sum(1 for it in items if it.status == "valid"),
        invalid_count=sum(1 for it in items if it.status == "invalid"),
        unsupported_count=sum(1 for it in items if it.status == "unsupported"),
        ambiguous_count=sum(1 for it in items if it.status == "ambiguous"),
        missing_operand_count=sum(1 for it in items if it.status == "missing_operand"),
    )
