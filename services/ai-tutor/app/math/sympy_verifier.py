"""SymPy-backed mathematical verification and symbolic problem solver for Grade 8."""

from dataclasses import dataclass, field
import re
from typing import Any

import sympy as sp
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_multiplication_application,
    parse_expr,
    standard_transformations,
)

_TRANSFORMS = standard_transformations + (
    implicit_multiplication_application,
    convert_xor,
)

_EQUATION_RE = re.compile(
    r"(?:^|[\s:;,(])([A-Za-z0-9_().+\-*/^\u00d7\u00f7\u2212\u00b2\u00b3\s]{1,80}?)"
    r"\s*=\s*"
    r"([A-Za-z0-9_().+\-*/^\u00d7\u00f7\u2212\u00b2\u00b3\s]{1,80}?)(?=[?.,;!\s]|$)"
)
_PERCENT_OF_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*%\s*(?:of|ka|ki|ke)\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_SIMPLE_INTEREST_RE = re.compile(
    r"(?:simple\s+interest|si)\b.*?(?:p|principal)\s*=?\s*(\d+(?:\.\d+)?)"
    r".*?(?:r|rate)\s*=?\s*(\d+(?:\.\d+)?)\s*%?"
    r".*?(?:t|time)\s*=?\s*(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_PROPORTION_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)\s*(?:::|=)\s*(\d+(?:\.\d+)?|x)\s*:\s*(\d+(?:\.\d+)?|x)",
    re.IGNORECASE,
)
_MEAN_RE = re.compile(
    r"\b(?:mean|average)\s+(?:of\s+)?([0-9,\s]+)",
    re.IGNORECASE,
)
_FACTOR_EXPAND_RE = re.compile(
    r"\b(factor(?:ize|ise)?|expand|simplify)\s+([A-Za-z0-9_().+\-*/^\u00b2\u00b3\s]{2,80})",
    re.IGNORECASE,
)
_ALLOWED_SYMPY_CHARS = re.compile(r"^[A-Za-z0-9_().+\-*/^\s]+$")


@dataclass
class SymPyVerificationResult:
    """Verified mathematical facts computed deterministically via SymPy."""

    verified: bool
    kind: str
    summary: str
    steps: list[str] = field(default_factory=list)
    exact_answer: str | None = None


def _normalize_math(text: str) -> str:
    return (
        text.strip()
        .replace("\u00d7", "*")
        .replace("\u00b7", "*")
        .replace("\u22c5", "*")
        .replace("\u00f7", "/")
        .replace("\u2212", "-")
        .replace("\u00b2", "^2")
        .replace("\u00b3", "^3")
    )


def _safe_parse_sympy(expr_text: str) -> sp.Expr | None:
    cleaned = _normalize_math(expr_text)
    if not cleaned or len(cleaned) > 120 or not _ALLOWED_SYMPY_CHARS.match(cleaned):
        return None
    # Reject unknown multi-letter function/variable names except safe math symbols.
    words = re.findall(r"[A-Za-z]+", cleaned)
    safe_funcs = {"sqrt", "pi", "abs"}
    for w in words:
        if len(w) > 1 and w.lower() not in safe_funcs:
            return None
    try:
        local_dict: dict[str, Any] = {
            "sqrt": sp.sqrt,
            "pi": sp.pi,
            "Abs": sp.Abs,
            "abs": sp.Abs,
        }
        return parse_expr(cleaned, local_dict=local_dict, transformations=_TRANSFORMS)
    except Exception:
        return None


def verify_equation_claim(lhs_text: str, rhs_text: str) -> tuple[bool, str | None]:
    """
    Check whether `lhs_text = rhs_text` is symbolically/numerically consistent via SymPy.

    Returns `(is_consistent, detail)`. If either side cannot be parsed safely, returns `(True, None)`
    so natural-language prose is not falsely rejected.
    """
    lhs = _safe_parse_sympy(lhs_text)
    rhs = _safe_parse_sympy(rhs_text)
    if lhs is None or rhs is None:
        return True, None
    try:
        diff = sp.simplify(lhs - rhs)
        if diff == 0:
            return True, None
        # If free symbols exist (e.g. '2x + 5 = 15' when stating an equation to solve),
        # treat as an equation statement rather than an arithmetic contradiction.
        if lhs.free_symbols or rhs.free_symbols:
            return True, None
        return False, f"SymPy verification mismatch: '{lhs_text.strip()} = {rhs_text.strip()}' (difference: {diff})."
    except Exception:
        return True, None


def verify_question_with_sympy(question: str) -> SymPyVerificationResult | None:
    """
    Attempt deterministic SymPy verification/solution for common Grade 8 math questions.

    Used to supply verified mathematical ground truth to the prompt and tests.
    """
    q = question.strip()
    if not q:
        return None

    # 1. Percentage: "X% of Y"
    pct_match = _PERCENT_OF_RE.search(q)
    if pct_match:
        pct = sp.Rational(pct_match.group(1))
        base = sp.Rational(pct_match.group(2))
        val = sp.simplify((pct / 100) * base)
        val_str = str(val) if val.is_Integer else f"{val} ({float(val):.4g})"
        return SymPyVerificationResult(
            verified=True,
            kind="percentage",
            summary=f"{pct}% of {base} = {val_str}",
            steps=[
                f"Convert {pct}% to fraction: {pct}/100",
                f"Multiply by {base}: ({pct}/100) × {base} = {val_str}",
            ],
            exact_answer=str(val),
        )

    # 2. Simple Interest
    si_match = _SIMPLE_INTEREST_RE.search(q)
    if si_match:
        p = sp.Rational(si_match.group(1))
        r = sp.Rational(si_match.group(2))
        t = sp.Rational(si_match.group(3))
        si = sp.simplify((p * r * t) / 100)
        total = sp.simplify(p + si)
        return SymPyVerificationResult(
            verified=True,
            kind="simple_interest",
            summary=f"SI = (P × R × T) / 100 = ({p} × {r} × {t}) / 100 = {si}; Amount = {total}",
            steps=[
                f"Formula: SI = (P × R × T) / 100",
                f"Substitute P={p}, R={r}%, T={t} years: SI = {si}",
                f"Total Amount = P + SI = {p} + {si} = {total}",
            ],
            exact_answer=str(si),
        )

    # 3. Ratio & Proportion (a : b = c : x)
    prop_match = _PROPORTION_RE.search(q)
    if prop_match:
        parts = [prop_match.group(i) for i in range(1, 5)]
        if parts.count("x") == 1 or parts.count("X") == 1:
            x_sym = sp.Symbol("x")
            vals = [x_sym if p.lower() == "x" else sp.Rational(p) for p in parts]
            eq = sp.Eq(vals[0] / vals[1], vals[2] / vals[3])
            sol = sp.solve(eq, x_sym)
            if sol:
                return SymPyVerificationResult(
                    verified=True,
                    kind="proportion",
                    summary=f"Cross-multiplying {parts[0]}:{parts[1]} = {parts[2]}:{parts[3]} gives x = {sol[0]}",
                    steps=[
                        f"Write as fraction equality: {vals[0]}/{vals[1]} = {vals[2]}/{vals[3]}",
                        f"Cross-multiply and solve: x = {sol[0]}",
                    ],
                    exact_answer=str(sol[0]),
                )

    # 4. Mean of numbers
    mean_match = _MEAN_RE.search(q)
    if mean_match:
        nums = [sp.Rational(n) for n in re.findall(r"-?\d+(?:\.\d+)?", mean_match.group(1))]
        if len(nums) >= 2:
            total = sum(nums)
            mean_val = sp.simplify(total / len(nums))
            return SymPyVerificationResult(
                verified=True,
                kind="statistics_mean",
                summary=f"Mean = ({' + '.join(str(n) for n in nums)}) / {len(nums)} = {total} / {len(nums)} = {mean_val}",
                steps=[
                    f"Sum of observations = {total}",
                    f"Number of observations = {len(nums)}",
                    f"Mean = {total} / {len(nums)} = {mean_val}",
                ],
                exact_answer=str(mean_val),
            )

    # 5. Factorize / Expand / Simplify algebraic expression
    fe_match = _FACTOR_EXPAND_RE.search(q)
    if fe_match:
        op = fe_match.group(1).lower()
        expr_raw = fe_match.group(2).strip().rstrip("?.!")
        expr = _safe_parse_sympy(expr_raw)
        if expr is not None:
            if op.startswith("factor"):
                res = sp.factor(expr)
            elif op == "expand":
                res = sp.expand(expr)
            else:
                res = sp.simplify(expr)
            return SymPyVerificationResult(
                verified=True,
                kind="algebra_manipulation",
                summary=f"{op.title()}({expr}) = {res}",
                steps=[f"Expression: {expr}", f"Result: {res}"],
                exact_answer=str(res),
            )

    # 6. Linear / Algebraic Equation: "Solve 2x + 5 = 15"
    eq_match = _EQUATION_RE.search(q)
    if eq_match:
        lhs_raw = re.sub(r"^(?:.*?\b[A-Za-z]{2,}\b\s+)+", "", eq_match.group(1).strip())
        rhs_raw = re.sub(r"\s+\b[A-Za-z]{2,}\b.*$", "", eq_match.group(2).strip())
        lhs = _safe_parse_sympy(lhs_raw)
        rhs = _safe_parse_sympy(rhs_raw)
        if lhs is not None and rhs is not None:
            syms = sorted((lhs.free_symbols | rhs.free_symbols), key=lambda s: s.name)
            if len(syms) == 1:
                var = syms[0]
                sols = sp.solve(sp.Eq(lhs, rhs), var)
                if sols:
                    sol_str = ", ".join(f"{var} = {s}" for s in sols)
                    return SymPyVerificationResult(
                        verified=True,
                        kind="equation_solve",
                        summary=f"Solving {lhs} = {rhs} gives {sol_str}",
                        steps=[
                            f"Start with equation: {lhs} = {rhs}",
                            f"Isolate {var}: {sol_str}",
                        ],
                        exact_answer=sol_str,
                    )
            elif not syms:
                val = sp.simplify(lhs - rhs)
                return SymPyVerificationResult(
                    verified=(val == 0),
                    kind="numeric_equation",
                    summary=f"{lhs} = {rhs} is {'true' if val == 0 else f'false (diff {val})'}",
                    exact_answer=str(sp.simplify(lhs)),
                )

    return None
