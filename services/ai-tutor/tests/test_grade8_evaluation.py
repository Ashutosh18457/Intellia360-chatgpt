"""100+ Grade 8 NCERT evaluation tests covering SymPy verification, SVG diagrams, bilingual prompts, and curriculum alignment."""

import re
import pytest

from app.diagrams.svg_engine import render_diagram_for_question
from app.generation.prompt_builder import PromptBuilder
from app.math.sympy_verifier import verify_equation_claim, verify_question_with_sympy
from app.schemas.generation import GenerationRequest
from app.schemas.retrieval import RetrievalResponse, RetrievedChunkRecord


# 100+ Grade 8 evaluation questions across all 10 required categories (10 each = 100, plus Hindi/mistake tests = 108)
GRADE_8_EVAL_CASES: list[tuple[str, str, bool, str | None]] = [
    # (category, question, expect_svg, expected_sympy_answer_substring_or_None)
    # --- 1. ALGEBRA (10) ---
    ("Algebra", "Solve 2x + 5 = 15", False, "x = 5"),
    ("Algebra", "Solve 3x - 7 = 11", False, "x = 6"),
    ("Algebra", "Solve 5x + 2 = 22", False, "x = 4"),
    ("Algebra", "Solve 4x - 8 = 12", False, "x = 5"),
    ("Algebra", "Expand (x + 3)^2", False, "x**2 + 6*x + 9"),
    ("Algebra", "Expand (a - 4)^2", False, "a**2 - 8*a + 16"),
    ("Algebra", "Factorize x^2 - 9", False, "(x - 3)*(x + 3)"),
    ("Algebra", "Factorize x^2 + 6x + 9", False, "(x + 3)**2"),
    ("Algebra", "Simplify 3x + 5x - 2x", False, "6*x"),
    ("Algebra", "Solve 7y - 9 = 19", False, "y = 4"),
    # --- 2. GEOMETRY (10) ---
    ("Geometry", "What is the sum of angles in a triangle?", True, None),
    ("Geometry", "Find the hypotenuse of a right triangle with sides 3 cm and 4 cm", True, None),
    ("Geometry", "What is the sum of angles on a straight line?", True, None),
    ("Geometry", "What is the sum of angles around a point?", True, None),
    ("Geometry", "Explain corresponding angles when parallel lines are cut by a transversal", True, None),
    ("Geometry", "What are the properties of a parallelogram?", True, None),
    ("Geometry", "What is a trapezium?", True, None),
    ("Geometry", "What is a rhombus and how are its diagonals related?", True, None),
    ("Geometry", "Plot the points (2, 3) and (-1, 4) on a Cartesian coordinate plane", True, None),
    ("Geometry", "Draw the graph of y = 2x + 1 on the coordinate plane", True, None),
    # --- 3. SYMMETRY (10) ---
    ("Symmetry", "How many lines of symmetry does a square have?", True, None),
    ("Symmetry", "How many lines of symmetry does a rectangle have?", True, None),
    ("Symmetry", "How many lines of symmetry does an equilateral triangle have?", True, None),
    ("Symmetry", "Why are diagonals not lines of symmetry in a rectangle?", True, None),
    ("Symmetry", "Explain line symmetry in a square", True, None),
    ("Symmetry", "What is the order of rotational symmetry of a square?", True, None),
    ("Symmetry", "What is the order of rotational symmetry of an equilateral triangle?", True, None),
    ("Symmetry", "Compare lines of symmetry of a square and a rectangle", True, None),
    ("Symmetry", "Does a scalene triangle have any line of symmetry?", True, None),
    ("Symmetry", "How does symmetry help in regular polygons?", True, None),
    # --- 4. FRACTIONS (10) ---
    ("Fractions", "Show equivalent fractions 1/2 and 2/4 with a visual diagram", True, None),
    ("Fractions", "Represent 3/4 on a fraction bar", True, None),
    ("Fractions", "Represent 2/5 on a fraction bar", True, None),
    ("Fractions", "Plot 1/2 and -1/2 on a number line", True, None),
    ("Fractions", "Why is 1/2 + 1/3 not equal to 2/5?", True, None),
    ("Fractions", "What is the multiplicative inverse of 3/7?", True, None),
    ("Fractions", "Compare 3/4 and 5/8 using fractions", True, None),
    ("Fractions", "How do we add two fractions with different denominators like 1/4 and 1/6?", True, None),
    ("Fractions", "Represent 5/6 as a shaded fraction bar", True, None),
    ("Fractions", "Plot -3, 0, and 2 on a number line", True, None),
    # --- 5. PERCENTAGE (10) ---
    ("Percentage", "What is 25% of 200?", True, "50"),
    ("Percentage", "What is 15% of 400?", True, "60"),
    ("Percentage", "What is 10% of 550?", True, "55"),
    ("Percentage", "What is 75% of 80?", True, "60"),
    ("Percentage", "What is 40% of 250?", True, "100"),
    ("Percentage", "Calculate simple interest for P=1000, R=5%, T=2 years", False, "100"),
    ("Percentage", "Calculate simple interest for P=2000, R=8%, T=3 years", False, "480"),
    ("Percentage", "Calculate simple interest for P=5000, R=10%, T=2 years", False, "1000"),
    ("Percentage", "What is 50% of 180?", True, "90"),
    ("Percentage", "What is 12% of 500?", True, "60"),
    # --- 6. RATIO AND PROPORTION (10) ---
    ("Ratio and Proportion", "Solve the proportion 2:3 = 6:x", True, "9"),
    ("Ratio and Proportion", "Solve the proportion 4:5 = 12:x", True, "15"),
    ("Ratio and Proportion", "Solve the proportion 3:7 = x:21", True, "9"),
    ("Ratio and Proportion", "Solve the proportion 5:8 = 15:x", True, "24"),
    ("Ratio and Proportion", "Solve the proportion 1:4 = x:20", True, "5"),
    ("Ratio and Proportion", "Explain the ratio 3:2 with a visual bar", True, None),
    ("Ratio and Proportion", "Explain the ratio 4:1 with a visual bar", True, None),
    ("Ratio and Proportion", "Solve the proportion 6:9 = 2:x", True, "3"),
    ("Ratio and Proportion", "Solve the proportion 7:2 = 21:x", True, "6"),
    ("Ratio and Proportion", "What is direct proportion vs inverse proportion?", False, None),
    # --- 7. MENSURATION (10) ---
    ("Mensuration", "Find the volume of a cuboid of length 5 cm, width 3 cm, height 4 cm", True, None),
    ("Mensuration", "Find the total surface area of a cube of side 6 cm", True, None),
    ("Mensuration", "What is the volume of a cylinder with radius r and height h?", True, None),
    ("Mensuration", "Find the area of a trapezium with parallel sides 10 cm and 6 cm and height 4 cm", True, None),
    ("Mensuration", "Find the area of a rhombus with diagonals 8 cm and 6 cm", True, None),
    ("Mensuration", "Find the area of a parallelogram with base 12 cm and height 5 cm", True, None),
    ("Mensuration", "Find the area of a rectangle of length 9 cm and breadth 4 cm", True, None),
    ("Mensuration", "Find the area of a square of side 7 cm", True, None),
    ("Mensuration", "Find the area of a triangle with base 10 cm and height 6 cm", True, None),
    ("Mensuration", "Find the volume of a cuboid 8 cm × 5 cm × 2 cm", True, None),
    # --- 8. STATISTICS (10) ---
    ("Statistics", "Find the mean of 10, 20, 30, 40", False, "25"),
    ("Statistics", "Find the mean of 5, 10, 15, 20, 25", False, "15"),
    ("Statistics", "Find the mean of 12, 14, 16, 18", False, "15"),
    ("Statistics", "Find the mean of 4, 8, 12, 16, 20", False, "12"),
    ("Statistics", "Find the mean of 100, 200, 300", False, "200"),
    ("Statistics", "How do we read a bar graph?", True, None),
    ("Statistics", "How do we calculate central angles in a pie chart?", True, None),
    ("Statistics", "What is the difference between a bar graph and a histogram?", True, None),
    ("Statistics", "Find the mean of 7, 9, 11, 13", False, "10"),
    ("Statistics", "Find the mean of 2, 4, 6, 8, 10", False, "6"),
    # --- 9. PROBABILITY (10) ---
    ("Probability", "What is the probability of getting a head when tossing a fair coin?", False, None),
    ("Probability", "What is the probability of getting an even number on a fair die?", False, None),
    ("Probability", "What is the probability of drawing a red ball from 3 red and 2 blue balls?", False, None),
    ("Probability", "Can probability of an event ever be greater than 1?", False, None),
    ("Probability", "What is the probability of an impossible event?", False, None),
    ("Probability", "What is the probability of a sure event?", False, None),
    ("Probability", "Find the probability of getting a number greater than 4 on a 6-sided die", False, None),
    ("Probability", "What is meant by equally likely outcomes in probability?", False, None),
    ("Probability", "In a deck of 52 cards, what is the probability of drawing an ace?", False, None),
    ("Probability", "If a spinner has 4 equal sectors A, B, C, D, what is P(A)?", False, None),
    # --- 10. LOGICAL REASONING (10) ---
    ("Logical Reasoning", "Find the next number in the pattern 2, 4, 8, 16, ...", False, None),
    ("Logical Reasoning", "Find the next number in the pattern 1, 4, 9, 16, 25, ...", False, None),
    ("Logical Reasoning", "Find the missing number in 5, 10, 15, ?, 25", False, None),
    ("Logical Reasoning", "If x + 3 = 10, what is 2x + 1?", False, None),
    ("Logical Reasoning", "Plot coordinates (1, 2), (2, 4), (3, 6) to see the pattern", True, None),
    ("Logical Reasoning", "Which quadrant does the point (-3, 4) lie in?", True, None),
    ("Logical Reasoning", "Which quadrant does the point (4, -2) lie in?", True, None),
    ("Logical Reasoning", "If a car travels at constant speed, is distance in direct proportion to time?", False, None),
    ("Logical Reasoning", "If more workers build a wall, is time in inverse proportion to workers?", False, None),
    ("Logical Reasoning", "What is the sum of the first 5 odd numbers 1 + 3 + 5 + 7 + 9?", False, None),
    # --- 11. HINDI / BILINGUAL & MISTAKE DETECTION (8) ---
    ("Hindi", "त्रिभुज के तीनों कोणों का योग कितना होता है?", True, None),
    ("Hindi", "वर्ग (square) में कितनी सममिति रेखाएं (lines of symmetry) होती हैं?", True, None),
    ("Hindi", "20% of 150 कितना होता है?", True, "30"),
    ("Hindi", "समीकरण 2x + 4 = 14 को हल करें", False, "x = 5"),
    ("Hindi", "आयत (rectangle) का क्षेत्रफल और परिमाप समझाइए", True, None),
    ("Mistake", "Why is (a + b)^2 not equal to a^2 + b^2?", False, None),
    ("Mistake", "Why is Profit% calculated on CP and not SP?", False, None),
    ("Mistake", "Plot (-2, -3) on the coordinate plane", True, None),
]


def test_at_least_100_evaluation_cases_present():
    assert len(GRADE_8_EVAL_CASES) >= 100
    categories = {c[0] for c in GRADE_8_EVAL_CASES}
    for required in (
        "Algebra",
        "Geometry",
        "Symmetry",
        "Fractions",
        "Percentage",
        "Ratio and Proportion",
        "Mensuration",
        "Statistics",
        "Probability",
        "Logical Reasoning",
    ):
        assert required in categories


@pytest.mark.parametrize("category,question,expect_svg,expected_sympy", GRADE_8_EVAL_CASES)
def test_grade8_evaluation_case(category, question, expect_svg, expected_sympy):
    if expected_sympy is not None:
        sympy_res = verify_question_with_sympy(question)
        assert sympy_res is not None and sympy_res.verified, f"SymPy failed for [{category}] {question}"
        assert expected_sympy in (sympy_res.exact_answer or ""), (
            f"Expected '{expected_sympy}' in '{sympy_res.exact_answer}' for {question}"
        )

    diagram = render_diagram_for_question(question)
    if expect_svg:
        assert diagram is not None, f"Expected SVG diagram for [{category}] {question}"
        assert diagram.svg.startswith("<svg ") and diagram.svg.endswith("</svg>")
        assert "<script" not in diagram.svg.lower()
        assert "viewBox=" in diagram.svg
    else:
        # Even when not required, if returned it must be valid safe SVG
        if diagram is not None:
            assert diagram.svg.startswith("<svg ") and "</svg>" in diagram.svg


def test_sympy_equation_claim_verification():
    ok, err = verify_equation_claim("2*5 + 5", "15")
    assert ok and err is None
    bad, err_bad = verify_equation_claim("2*5 + 5", "20")
    assert not bad and err_bad is not None


def test_prompt_eliminates_ascii_diagrams_and_injects_sympy():
    builder = PromptBuilder()
    assert "NEVER draw ASCII" in builder.system_instruction
    assert "Hindi" in builder.system_instruction

    req = GenerationRequest(
        question="Solve 2x + 5 = 15",
        verified_selected_grade=8,
        subject="math",
    )
    chunk = RetrievedChunkRecord(
        citation_id="S1",
        document_id="grade8-ncert-math",
        document_title="Grade 8 NCERT Mathematics Reference",
        grade=8,
        subject="math",
        chapter="Linear Equations",
        lesson="Linear Equations",
        topic="Linear Equations",
        page_number=2,
        chunk_id="c1",
        chunk_index=0,
        content_hash="abc",
        token_count=40,
        text="A linear equation has the form ax + b = c.",
        similarity_score=0.9,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimension=768,
        document_version=1,
    )
    retrieval = RetrievalResponse(
        request_id="req-1",
        status="success",
        verified_grade=8,
        normalized_question="Solve 2x + 5 = 15",
        similarity_threshold=0.65,
        chunks=[chunk],
    )
    built = builder.build(
        request=req,
        retrieval=retrieval,
        chunks=[chunk],
        context_text="[S1] A linear equation has the form ax + b = c.",
    )
    assert "[SYMPY_VERIFIED_MATH]" in built.user_message
    assert "x = 5" in built.user_message
    assert "verified_student_grade: Grade 8" in built.user_message
