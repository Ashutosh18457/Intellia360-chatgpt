"""Deterministic SVG Mathematical Diagram Rendering Engine (replaces ASCII diagrams)."""

from dataclasses import dataclass
from fractions import Fraction
import html
import math
import re


@dataclass(frozen=True)
class DiagramSpec:
    """Validated SVG diagram attached to a mathematical tutor response."""

    kind: str
    title: str
    svg: str
    caption: str | None = None


_FRACTION_RE = re.compile(r"(?<!\d)(\d{1,2})\s*/\s*(\d{1,2})(?!\d)")
_PERCENT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
_RATIO_RE = re.compile(r"(?<!\d)(\d{1,2})\s*:\s*(\d{1,2})(?!\d)")
_POINT_RE = re.compile(r"\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)")
_LINEAR_EQ_RE = re.compile(
    r"y\s*=\s*(-?\d*(?:\.\d+)?)?\s*x(?:\s*([+-])\s*(\d+(?:\.\d+)?))?",
    re.IGNORECASE,
)
_DIM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:cm|m|mm|units?)?", re.IGNORECASE)


def _svg_wrap(width: int, height: int, body: str, aria_label: str) -> str:
    safe_label = html.escape(aria_label, quote=True)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="100%" role="img" aria-label="{safe_label}" '
        f'style="max-width:{width}px;height:auto;display:block;margin:0 auto;'
        f'font-family:system-ui,-apple-system,sans-serif;">'
        f'<rect x="1" y="1" width="{width-2}" height="{height-2}" rx="12" '
        f'fill="#f8fafc" stroke="#e2e8f0" stroke-width="1.5"/>'
        f"{body}</svg>"
    )


def _render_cuboid(question: str) -> DiagramSpec:
    nums = [float(m.group(1)) for m in _DIM_RE.finditer(question) if float(m.group(1)) > 0]
    l_val = nums[0] if len(nums) >= 1 else 5
    w_val = nums[1] if len(nums) >= 2 else 3
    h_val = nums[2] if len(nums) >= 3 else 4
    fmt = lambda v: str(int(v)) if v.is_integer() else f"{v:g}"

    body = f"""
    <polygon points="75,90 205,90 205,165 75,165" fill="#dbeafe" stroke="#2563eb" stroke-width="2"/>
    <polygon points="75,90 120,55 250,55 205,90" fill="#bfdbfe" stroke="#2563eb" stroke-width="2"/>
    <polygon points="205,90 250,55 250,130 205,165" fill="#93c5fd" stroke="#2563eb" stroke-width="2"/>
    <line x1="75" y1="165" x2="120" y2="130" stroke="#64748b" stroke-width="1.5" stroke-dasharray="4,4"/>
    <line x1="120" y1="55" x2="120" y2="130" stroke="#64748b" stroke-width="1.5" stroke-dasharray="4,4"/>
    <line x1="120" y1="130" x2="250" y2="130" stroke="#64748b" stroke-width="1.5" stroke-dasharray="4,4"/>
    <text x="140" y="185" text-anchor="middle" font-size="13" font-weight="700" fill="#1e293b">l = {fmt(l_val)}</text>
    <text x="242" y="154" text-anchor="start" font-size="13" font-weight="700" fill="#1e293b">w = {fmt(w_val)}</text>
    <text x="262" y="96" text-anchor="start" font-size="13" font-weight="700" fill="#1e293b">h = {fmt(h_val)}</text>
    """
    return DiagramSpec(
        kind="cuboid",
        title="Cuboid (3D Solid)",
        svg=_svg_wrap(330, 205, body, "Cuboid with labeled length, width, and height"),
        caption=f"Volume = l × w × h | Surface Area = 2(lw + wh + hl)",
    )


def _render_cylinder() -> DiagramSpec:
    body = """
    <ellipse cx="160" cy="58" rx="62" ry="20" fill="#bfdbfe" stroke="#2563eb" stroke-width="2"/>
    <path d="M98,58 L98,158 A62,20 0 0,0 222,158 L222,58" fill="#dbeafe" fill-opacity="0.7" stroke="#2563eb" stroke-width="2"/>
    <ellipse cx="160" cy="158" rx="62" ry="20" fill="none" stroke="#2563eb" stroke-width="2" stroke-dasharray="4,4"/>
    <line x1="160" y1="58" x2="222" y2="58" stroke="#dc2626" stroke-width="2"/>
    <circle cx="160" cy="58" r="3" fill="#dc2626"/>
    <text x="191" y="51" text-anchor="middle" font-size="13" font-weight="700" fill="#dc2626">r</text>
    <line x1="240" y1="58" x2="240" y2="158" stroke="#0f766e" stroke-width="2"/>
    <text x="252" y="112" font-size="13" font-weight="700" fill="#0f766e">h</text>
    """
    return DiagramSpec(
        kind="cylinder",
        title="Right Circular Cylinder",
        svg=_svg_wrap(320, 200, body, "Cylinder with radius r and height h"),
        caption="Volume = πr²h | Curved Surface Area = 2πrh",
    )


def _render_triangle(question: str) -> DiagramSpec:
    q = question.lower()
    if "right" in q or "pythagoras" in q or "hypotenuse" in q or "90" in q:
        body = """
        <polygon points="75,165 75,45 245,165" fill="#ede9fe" stroke="#6d28d9" stroke-width="2.2"/>
        <rect x="75" y="147" width="18" height="18" fill="none" stroke="#6d28d9" stroke-width="1.8"/>
        <text x="60" y="110" text-anchor="end" font-size="13" font-weight="700" fill="#1e293b">a (height)</text>
        <text x="160" y="185" text-anchor="middle" font-size="13" font-weight="700" fill="#1e293b">b (base)</text>
        <text x="172" y="96" text-anchor="start" font-size="13" font-weight="700" fill="#dc2626">c (hypotenuse)</text>
        <text x="98" y="156" font-size="12" font-weight="700" fill="#6d28d9">90°</text>
        """
        return DiagramSpec(
            kind="right_triangle",
            title="Right-Angled Triangle",
            svg=_svg_wrap(320, 205, body, "Right-angled triangle showing legs and hypotenuse"),
            caption="Pythagoras Theorem: a² + b² = c²",
        )
    body = """
    <polygon points="160,35 65,165 255,165" fill="#ede9fe" stroke="#6d28d9" stroke-width="2.2"/>
    <line x1="160" y1="35" x2="160" y2="165" stroke="#0f766e" stroke-width="1.8" stroke-dasharray="5,4"/>
    <rect x="160" y="151" width="14" height="14" fill="none" stroke="#0f766e" stroke-width="1.5"/>
    <text x="168" y="108" font-size="13" font-weight="700" fill="#0f766e">h</text>
    <text x="160" y="185" text-anchor="middle" font-size="13" font-weight="700" fill="#1e293b">base (b)</text>
    <text x="160" y="25" text-anchor="middle" font-size="12" font-weight="700" fill="#6d28d9">A</text>
    <text x="53" y="170" text-anchor="end" font-size="12" font-weight="700" fill="#6d28d9">B</text>
    <text x="267" y="170" text-anchor="start" font-size="12" font-weight="700" fill="#6d28d9">C</text>
    """
    return DiagramSpec(
        kind="triangle",
        title="Triangle Properties & Area",
        svg=_svg_wrap(320, 205, body, "Triangle ABC with base b and height h"),
        caption="∠A + ∠B + ∠C = 180° | Area = ½ × base × height",
    )


def _render_quadrilateral(kind: str) -> DiagramSpec:
    if kind == "trapezium":
        body = """
        <polygon points="100,50 220,50 265,160 55,160" fill="#fef3c7" stroke="#d97706" stroke-width="2.2"/>
        <line x1="100" y1="50" x2="100" y2="160" stroke="#0f766e" stroke-width="1.8" stroke-dasharray="5,4"/>
        <text x="160" y="42" text-anchor="middle" font-size="13" font-weight="700" fill="#1e293b">a (parallel side)</text>
        <text x="160" y="180" text-anchor="middle" font-size="13" font-weight="700" fill="#1e293b">b (parallel side)</text>
        <text x="108" y="110" font-size="13" font-weight="700" fill="#0f766e">h</text>
        """
        return DiagramSpec(
            kind="trapezium",
            title="Trapezium",
            svg=_svg_wrap(320, 200, body, "Trapezium with parallel sides a, b and height h"),
            caption="Area = ½ × (a + b) × h",
        )
    if kind == "parallelogram":
        body = """
        <polygon points="95,55 255,55 225,160 65,160" fill="#dcfce7" stroke="#16a34a" stroke-width="2.2"/>
        <line x1="95" y1="55" x2="95" y2="160" stroke="#0f766e" stroke-width="1.8" stroke-dasharray="5,4"/>
        <text x="145" y="180" text-anchor="middle" font-size="13" font-weight="700" fill="#1e293b">base (b)</text>
        <text x="103" y="112" font-size="13" font-weight="700" fill="#0f766e">h</text>
        """
        return DiagramSpec(
            kind="parallelogram",
            title="Parallelogram",
            svg=_svg_wrap(320, 200, body, "Parallelogram with base b and height h"),
            caption="Opposite sides parallel & equal | Area = b × h",
        )
    if kind == "rhombus":
        body = """
        <polygon points="160,35 255,105 160,175 65,105" fill="#fce7f3" stroke="#db2777" stroke-width="2.2"/>
        <line x1="160" y1="35" x2="160" y2="175" stroke="#475569" stroke-width="1.5" stroke-dasharray="4,4"/>
        <line x1="65" y1="105" x2="255" y2="105" stroke="#475569" stroke-width="1.5" stroke-dasharray="4,4"/>
        <text x="208" y="98" font-size="12" font-weight="700" fill="#1e293b">d₁</text>
        <text x="167" y="72" font-size="12" font-weight="700" fill="#1e293b">d₂</text>
        """
        return DiagramSpec(
            kind="rhombus",
            title="Rhombus",
            svg=_svg_wrap(320, 205, body, "Rhombus with perpendicular diagonals d1 and d2"),
            caption="All 4 sides equal | Area = ½ × d₁ × d₂",
        )
    # Default: rectangle / square
    is_square = kind == "square"
    w = 130 if is_square else 180
    x0 = (320 - w) // 2
    body = f"""
    <rect x="{x0}" y="45" width="{w}" height="120" fill="#dbeafe" stroke="#2563eb" stroke-width="2.2"/>
    <rect x="{x0}" y="150" width="15" height="15" fill="none" stroke="#2563eb" stroke-width="1.5"/>
    <text x="160" y="185" text-anchor="middle" font-size="13" font-weight="700" fill="#1e293b">{'side (s)' if is_square else 'length (l)'}</text>
    <text x="{x0 + w + 12}" y="110" font-size="13" font-weight="700" fill="#1e293b">{'side (s)' if is_square else 'breadth (b)'}</text>
    """
    return DiagramSpec(
        kind=kind,
        title="Square" if is_square else "Rectangle",
        svg=_svg_wrap(320, 205, body, f"{kind.title()} with right angles"),
        caption="Area = s² | Perimeter = 4s" if is_square else "Area = l × b | Perimeter = 2(l + b)",
    )


def _render_symmetry(question: str) -> DiagramSpec:
    q = question.lower()
    if "triangle" in q:
        body = """
        <polygon points="160,35 70,175 250,175" fill="#ede9fe" stroke="#6d28d9" stroke-width="2"/>
        <line x1="160" y1="22" x2="160" y2="188" stroke="#dc2626" stroke-width="1.8" stroke-dasharray="6,4"/>
        <line x1="60" y1="182" x2="215" y2="85" stroke="#dc2626" stroke-width="1.8" stroke-dasharray="6,4"/>
        <line x1="260" y1="182" x2="105" y2="85" stroke="#dc2626" stroke-width="1.8" stroke-dasharray="6,4"/>
        """
        return DiagramSpec(
            kind="symmetry_triangle",
            title="Lines of Symmetry — Equilateral Triangle (3)",
            svg=_svg_wrap(320, 205, body, "Equilateral triangle with 3 dashed lines of symmetry"),
            caption="An equilateral triangle has 3 lines of symmetry.",
        )
    if "rectangle" in q:
        body = """
        <rect x="65" y="55" width="190" height="100" fill="#dbeafe" stroke="#2563eb" stroke-width="2"/>
        <line x1="160" y1="35" x2="160" y2="175" stroke="#dc2626" stroke-width="2" stroke-dasharray="6,4"/>
        <line x1="45" y1="105" x2="275" y2="105" stroke="#dc2626" stroke-width="2" stroke-dasharray="6,4"/>
        """
        return DiagramSpec(
            kind="symmetry_rectangle",
            title="Lines of Symmetry — Rectangle (2)",
            svg=_svg_wrap(320, 205, body, "Rectangle with 2 dashed lines of symmetry"),
            caption="A rectangle has 2 lines of symmetry (diagonals are NOT symmetry lines).",
        )
    # Default: square (4 lines of symmetry)
    body = """
    <rect x="95" y="40" width="130" height="130" fill="#dbeafe" stroke="#2563eb" stroke-width="2"/>
    <line x1="160" y1="22" x2="160" y2="188" stroke="#dc2626" stroke-width="1.8" stroke-dasharray="6,4"/>
    <line x1="75" y1="105" x2="245" y2="105" stroke="#dc2626" stroke-width="1.8" stroke-dasharray="6,4"/>
    <line x1="80" y1="25" x2="240" y2="185" stroke="#dc2626" stroke-width="1.8" stroke-dasharray="6,4"/>
    <line x1="240" y1="25" x2="80" y2="185" stroke="#dc2626" stroke-width="1.8" stroke-dasharray="6,4"/>
    """
    return DiagramSpec(
        kind="symmetry_square",
        title="Lines of Symmetry — Square (4)",
        svg=_svg_wrap(320, 205, body, "Square with 4 dashed lines of symmetry"),
        caption="A square has 4 lines of symmetry (2 midlines + 2 diagonals).",
    )


def _render_angles(question: str) -> DiagramSpec:
    q = question.lower()
    if "around a point" in q or "360" in q:
        body = """
        <circle cx="160" cy="105" r="3.5" fill="#1e293b"/>
        <line x1="160" y1="105" x2="255" y2="105" stroke="#2563eb" stroke-width="2.2"/>
        <line x1="160" y1="105" x2="115" y2="30" stroke="#2563eb" stroke-width="2.2"/>
        <line x1="160" y1="105" x2="90" y2="165" stroke="#2563eb" stroke-width="2.2"/>
        <circle cx="160" cy="105" r="28" fill="none" stroke="#dc2626" stroke-width="2" stroke-dasharray="4,2"/>
        <text x="195" y="88" font-size="12" font-weight="700" fill="#dc2626">a</text>
        <text x="115" y="95" font-size="12" font-weight="700" fill="#dc2626">b</text>
        <text x="172" y="142" font-size="12" font-weight="700" fill="#dc2626">c</text>
        """
        return DiagramSpec(
            kind="angles_around_point",
            title="Angles Around a Point",
            svg=_svg_wrap(320, 200, body, "Angles around a point summing to 360 degrees"),
            caption="a + b + c = 360°",
        )
    if "parallel" in q or "transversal" in q:
        body = """
        <line x1="40" y1="70" x2="280" y2="70" stroke="#2563eb" stroke-width="2.2"/>
        <line x1="40" y1="140" x2="280" y2="140" stroke="#2563eb" stroke-width="2.2"/>
        <line x1="105" y1="25" x2="215" y2="180" stroke="#dc2626" stroke-width="2.2"/>
        <path d="M158,70 A18,18 0 0,0 147,55" fill="none" stroke="#16a34a" stroke-width="2"/>
        <path d="M208,140 A18,18 0 0,0 197,125" fill="none" stroke="#16a34a" stroke-width="2"/>
        <text x="165" y="58" font-size="12" font-weight="700" fill="#16a34a">∠1</text>
        <text x="215" y="128" font-size="12" font-weight="700" fill="#16a34a">∠2</text>
        """
        return DiagramSpec(
            kind="parallel_transversal",
            title="Parallel Lines & Transversal",
            svg=_svg_wrap(320, 200, body, "Two parallel lines cut by a transversal"),
            caption="Corresponding angles are equal (∠1 = ∠2).",
        )
    body = """
    <line x1="45" y1="140" x2="275" y2="140" stroke="#2563eb" stroke-width="2.4"/>
    <line x1="160" y1="140" x2="215" y2="55" stroke="#2563eb" stroke-width="2.4"/>
    <circle cx="160" cy="140" r="3.5" fill="#1e293b"/>
    <path d="M132,140 A28,28 0 0,1 188,140" fill="none" stroke="#dc2626" stroke-width="2"/>
    <text x="128" y="112" font-size="13" font-weight="700" fill="#dc2626">a</text>
    <text x="196" y="115" font-size="13" font-weight="700" fill="#dc2626">b</text>
    """
    return DiagramSpec(
        kind="straight_line_angles",
        title="Angles on a Straight Line (Linear Pair)",
        svg=_svg_wrap(320, 185, body, "Adjacent angles on a straight line summing to 180 degrees"),
        caption="Linear Pair: a + b = 180°",
    )


def _render_fraction_or_ratio(question: str) -> DiagramSpec:
    frac_matches = _FRACTION_RE.findall(question)
    if frac_matches:
        bars: list[str] = []
        y = 32
        for idx, (n_str, d_str) in enumerate(frac_matches[:2]):
            num, den = int(n_str), max(1, int(d_str))
            den = min(den, 12)
            num = min(num, den)
            bar_w = 220
            seg_w = bar_w / den
            rects = []
            for s in range(den):
                fill = "#6366f1" if s < num else "#e2e8f0"
                rects.append(
                    f'<rect x="{30 + s * seg_w:.1f}" y="{y}" width="{seg_w:.1f}" height="34" '
                    f'fill="{fill}" stroke="#ffffff" stroke-width="1.5"/>'
                )
            bars.append("".join(rects))
            bars.append(
                f'<text x="262" y="{y + 22}" font-size="14" font-weight="700" fill="#1e293b">{n_str}/{d_str}</text>'
            )
            y += 56
        return DiagramSpec(
            kind="fraction_bar",
            title="Fraction Visual Model",
            svg=_svg_wrap(320, 42 + len(frac_matches[:2]) * 56, "\n".join(bars), "Fraction bar visual model"),
            caption="Shaded parts out of equal total parts",
        )

    pct_match = _PERCENT_RE.search(question)
    if pct_match:
        pct = max(0.0, min(100.0, float(pct_match.group(1))))
        fill_w = 240 * (pct / 100.0)
        body = f"""
        <rect x="40" y="55" width="240" height="36" rx="6" fill="#e2e8f0" stroke="#94a3b8" stroke-width="1.5"/>
        <rect x="40" y="55" width="{fill_w:.1f}" height="36" rx="6" fill="#10b981"/>
        <text x="160" y="116" text-anchor="middle" font-size="14" font-weight="700" fill="#1e293b">{pct:g}% = {pct:g}/100</text>
        """
        return DiagramSpec(
            kind="percentage_bar",
            title="Percentage Bar Model",
            svg=_svg_wrap(320, 145, body, f"Percentage bar showing {pct:g} percent"),
        )

    ratio_match = _RATIO_RE.search(question)
    a, b = (int(ratio_match.group(1)), int(ratio_match.group(2))) if ratio_match else (3, 2)
    total = max(1, min(a + b, 14))
    a_show = min(a, total)
    seg_w = 240 / total
    segs = []
    for i in range(total):
        fill = "#2563eb" if i < a_show else "#f59e0b"
        segs.append(
            f'<rect x="{40 + i * seg_w:.1f}" y="52" width="{seg_w:.1f}" height="34" '
            f'fill="{fill}" stroke="#ffffff" stroke-width="1.5"/>'
        )
    segs.append(
        f'<text x="160" y="112" text-anchor="middle" font-size="13" font-weight="700" fill="#1e293b">Ratio {a} : {b} (Total = {a + b} parts)</text>'
    )
    return DiagramSpec(
        kind="ratio_bar",
        title="Ratio Bar Model",
        svg=_svg_wrap(320, 138, "\n".join(segs), f"Ratio bar model {a} to {b}"),
    )


def _render_coordinate_plane(question: str) -> DiagramSpec:
    # 300x260 grid centered at (150, 130), scale 20px per unit (-5..5)
    cx, cy, scale = 150, 130, 20
    lines = []
    for i in range(-5, 6):
        px = cx + i * scale
        py = cy - i * scale
        lines.append(f'<line x1="{px}" y1="30" x2="{px}" y2="230" stroke="#e2e8f0" stroke-width="1"/>')
        lines.append(f'<line x1="50" y1="{py}" x2="250" y2="{py}" stroke="#e2e8f0" stroke-width="1"/>')
        if i != 0:
            lines.append(f'<text x="{px}" y="{cy + 13}" text-anchor="middle" font-size="10" fill="#64748b">{i}</text>')
            lines.append(f'<text x="{cx - 10}" y="{py + 3}" text-anchor="end" font-size="10" fill="#64748b">{i}</text>')

    axes = f"""
    <line x1="40" y1="{cy}" x2="262" y2="{cy}" stroke="#334155" stroke-width="1.8"/>
    <line x1="{cx}" y1="22" x2="{cx}" y2="240" stroke="#334155" stroke-width="1.8"/>
    <text x="266" y="{cy + 4}" font-size="12" font-weight="700" fill="#334155">x</text>
    <text x="{cx + 6}" y="26" font-size="12" font-weight="700" fill="#334155">y</text>
    <text x="{cx - 9}" y="{cy + 13}" font-size="10" font-weight="700" fill="#334155">O</text>
    """

    plots = []
    eq_match = _LINEAR_EQ_RE.search(question)
    if eq_match:
        m_raw = eq_match.group(1)
        m = 1.0 if m_raw in (None, "") else (-1.0 if m_raw == "-" else float(m_raw))
        sign = eq_match.group(2)
        c = float(eq_match.group(3)) * (-1 if sign == "-" else 1) if eq_match.group(3) else 0.0
        x1, x2 = -5.0, 5.0
        y1, y2 = m * x1 + c, m * x2 + c
        plots.append(
            f'<line x1="{cx + x1 * scale:.1f}" y1="{cy - y1 * scale:.1f}" '
            f'x2="{cx + x2 * scale:.1f}" y2="{cy - y2 * scale:.1f}" '
            f'stroke="#6366f1" stroke-width="2.2"/>'
        )

    points = _POINT_RE.findall(question)
    for x_s, y_s in points[:6]:
        xv, yv = float(x_s), float(y_s)
        if -5 <= xv <= 5 and -5 <= yv <= 5:
            px, py = cx + xv * scale, cy - yv * scale
            plots.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="#dc2626"/>')
            plots.append(
                f'<text x="{px + 6:.1f}" y="{py - 6:.1f}" font-size="11" font-weight="700" fill="#dc2626">({xv:g},{yv:g})</text>'
            )

    return DiagramSpec(
        kind="coordinate_plane",
        title="Cartesian Coordinate Plane",
        svg=_svg_wrap(300, 260, "\n".join(lines) + axes + "\n".join(plots), "Cartesian coordinate plane with x and y axes"),
        caption="Horizontal x-axis (abscissa), vertical y-axis (ordinate), Origin O(0,0).",
    )


def _render_bar_or_pie(question: str) -> DiagramSpec:
    q = question.lower()
    if "pie" in q:
        # 50% / 30% / 20% illustrative pie chart
        body = """
        <circle cx="115" cy="100" r="65" fill="#e2e8f0"/>
        <path d="M115,100 L115,35 A65,65 0 0,1 115,165 Z" fill="#6366f1"/>
        <path d="M115,100 L115,165 A65,65 0 0,1 53,80 Z" fill="#10b981"/>
        <path d="M115,100 L53,80 A65,65 0 0,1 115,35 Z" fill="#f59e0b"/>
        <rect x="205" y="62" width="12" height="12" fill="#6366f1"/><text x="223" y="73" font-size="12" fill="#1e293b">50% (180°)</text>
        <rect x="205" y="92" width="12" height="12" fill="#10b981"/><text x="223" y="103" font-size="12" fill="#1e293b">30% (108°)</text>
        <rect x="205" y="122" width="12" height="12" fill="#f59e0b"/><text x="223" y="133" font-size="12" fill="#1e293b">20% (72°)</text>
        """
        return DiagramSpec(
            kind="pie_chart",
            title="Pie Chart (Circle Graph)",
            svg=_svg_wrap(320, 195, body, "Pie chart showing central angles summing to 360 degrees"),
            caption="Central Angle = (Part / Total) × 360°",
        )

    body = """
    <line x1="55" y1="30" x2="55" y2="160" stroke="#334155" stroke-width="1.8"/>
    <line x1="55" y1="160" x2="285" y2="160" stroke="#334155" stroke-width="1.8"/>
    <rect x="78" y="90" width="34" height="70" fill="#6366f1" rx="3"/>
    <rect x="135" y="55" width="34" height="105" fill="#10b981" rx="3"/>
    <rect x="192" y="110" width="34" height="50" fill="#f59e0b" rx="3"/>
    <rect x="245" y="75" width="30" height="85" fill="#ec4899" rx="3"/>
    <text x="95" y="176" text-anchor="middle" font-size="11" fill="#475569">A</text>
    <text x="152" y="176" text-anchor="middle" font-size="11" fill="#475569">B</text>
    <text x="209" y="176" text-anchor="middle" font-size="11" fill="#475569">C</text>
    <text x="260" y="176" text-anchor="middle" font-size="11" fill="#475569">D</text>
    """
    return DiagramSpec(
        kind="bar_graph",
        title="Bar Graph",
        svg=_svg_wrap(320, 195, body, "Bar graph comparing frequencies across categories"),
        caption="Bar height represents frequency / value.",
    )


def _render_number_line(question: str) -> DiagramSpec:
    nums = [float(m) for m in re.findall(r"-?\d+(?:\.\d+)?", question)][:4]
    lo = min(-4, int(min(nums)) - 1) if nums else -4
    hi = max(4, int(max(nums)) + 1) if nums else 4
    span = max(1, hi - lo)
    x0, x1 = 35, 285
    ticks = [
        f'<line x1="25" y1="70" x2="295" y2="70" stroke="#334155" stroke-width="2"/>',
        f'<polygon points="295,70 287,65 287,75" fill="#334155"/>',
        f'<polygon points="25,70 33,65 33,75" fill="#334155"/>',
    ]
    step = max(1, span // 8)
    for v in range(lo, hi + 1, step):
        px = x0 + ((v - lo) / span) * (x1 - x0)
        ticks.append(f'<line x1="{px:.1f}" y1="63" x2="{px:.1f}" y2="77" stroke="#334155" stroke-width="1.5"/>')
        ticks.append(f'<text x="{px:.1f}" y="95" text-anchor="middle" font-size="11" fill="#475569">{v}</text>')
    for v in nums:
        px = x0 + ((v - lo) / span) * (x1 - x0)
        ticks.append(f'<circle cx="{px:.1f}" cy="70" r="5" fill="#dc2626"/>')
    return DiagramSpec(
        kind="number_line",
        title="Number Line",
        svg=_svg_wrap(320, 120, "\n".join(ticks), "Number line with plotted values"),
    )


def render_diagram_for_question(question: str, answer: str = "") -> DiagramSpec | None:
    """
    Deterministically select and render an accurate SVG mathematical diagram
    when the question/topic benefits from visual representation.
    """
    combined = f"{question} {answer}".lower()

    if any(k in combined for k in ("symmetry", "symmetrical", "sammiti", "सममिति")):
        return _render_symmetry(combined)

    if any(k in combined for k in ("coordinate", "cartesian", "abscissa", "ordinate", "quadrant", "graph of")) or (
        _POINT_RE.search(question) is not None
    ) or (_LINEAR_EQ_RE.search(question) is not None):
        return _render_coordinate_plane(question)

    if any(k in combined for k in ("cuboid", "cube", "rectangular prism")):
        return _render_cuboid(question)

    if "cylinder" in combined:
        return _render_cylinder()

    if "trapezium" in combined or "trapezoid" in combined:
        return _render_quadrilateral("trapezium")

    if "parallelogram" in combined:
        return _render_quadrilateral("parallelogram")

    if "rhombus" in combined:
        return _render_quadrilateral("rhombus")

    if any(k in combined for k in ("triangle", "pythagoras", "hypotenuse", "tribhuj", "त्रिभुज")):
        return _render_triangle(combined)

    if any(k in combined for k in ("rectangle", "square", "aayat", "varg", "आयत", "वर्ग")) and any(
        k in combined for k in ("area", "perimeter", "diagonal", "side", "length", "breadth", "khetrafal", "क्षेत्रफल")
    ):
        return _render_quadrilateral("square" if "square" in combined or "varg" in combined or "वर्ग" in combined else "rectangle")

    if any(k in combined for k in ("angle", "transversal", "parallel lines", "linear pair", "kon", "कोण")):
        return _render_angles(combined)

    if any(k in combined for k in ("pie chart", "bar graph", "histogram", "frequency")):
        return _render_bar_or_pie(combined)

    if any(k in combined for k in ("number line", "sankhya rekha", "संख्या रेखा")):
        return _render_number_line(question)

    if (
        any(k in combined for k in ("fraction", "bhinn", "भिन्न", "ratio", "anupat", "अनुपात", "percentage", "pratishat", "प्रतिशत"))
        and (_FRACTION_RE.search(question) or _PERCENT_RE.search(question) or _RATIO_RE.search(question))
    ) or (_FRACTION_RE.search(question) or _PERCENT_RE.search(question) or _RATIO_RE.search(question)):
        return _render_fraction_or_ratio(question)

    return None
