"""Tiny reportlab toolkit shared by all revision-PDF generators.

Only the built-in Helvetica/Courier fonts are used, so text stays ASCII/cp1252
(no arrows or maths symbols — they render as black boxes).
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether, PageBreak, Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle,
)

INK = colors.HexColor("#1f2937")
MUTED = colors.HexColor("#6b7280")
ACCENT = colors.HexColor("#1d4ed8")
RULE_C = colors.HexColor("#dbeafe")   # rule / deterministic component
LLM_C = colors.HexColor("#fde68a")    # LLM component
DATA_C = colors.HexColor("#dcfce7")   # data / storage
EXT_C = colors.HexColor("#f3f4f6")    # external service
CODE_BG = colors.HexColor("#f6f8fa")

_ss = getSampleStyleSheet()
S = {
    "title": ParagraphStyle("t", parent=_ss["Title"], fontSize=22, leading=27, textColor=INK, spaceAfter=4),
    "subtitle": ParagraphStyle("st", parent=_ss["Normal"], fontSize=11, textColor=MUTED, alignment=TA_CENTER, spaceAfter=14),
    "h1": ParagraphStyle("h1", parent=_ss["Heading1"], fontSize=16, leading=20, textColor=ACCENT, spaceBefore=10, spaceAfter=6),
    "h2": ParagraphStyle("h2", parent=_ss["Heading2"], fontSize=12.5, leading=16, textColor=INK, spaceBefore=8, spaceAfter=4),
    "body": ParagraphStyle("b", parent=_ss["BodyText"], fontSize=10, leading=14, textColor=INK, spaceAfter=5),
    "bullet": ParagraphStyle("bl", parent=_ss["BodyText"], fontSize=10, leading=14, textColor=INK, leftIndent=14, bulletIndent=4, spaceAfter=2),
    "cell": ParagraphStyle("c", parent=_ss["BodyText"], fontSize=8.6, leading=11, textColor=INK),
    "cellb": ParagraphStyle("cb", parent=_ss["BodyText"], fontSize=8.6, leading=11, textColor=INK, fontName="Helvetica-Bold"),
    "code": ParagraphStyle("code", fontName="Courier", fontSize=7.8, leading=9.6, textColor=INK),
    "caption": ParagraphStyle("cap", parent=_ss["Italic"], fontSize=8.5, textColor=MUTED, alignment=TA_CENTER, spaceAfter=8),
    "q": ParagraphStyle("q", parent=_ss["BodyText"], fontSize=10, leading=14, textColor=ACCENT, fontName="Helvetica-Bold", spaceBefore=6, spaceAfter=1),
}


def P(text: str, style: str = "body") -> Paragraph:
    """Paragraph with reportlab mini-markup allowed (<b>, <i>, <font>). Caller escapes raw data."""
    return Paragraph(text, S[style])


def esc(text: str) -> str:
    return escape(str(text))


def bullets(items: list[str]) -> list:
    return [Paragraph(t, S["bullet"], bulletText="•") for t in items]


CODE_WIDTH_CHARS = 98  # Courier 7.8pt in a 170 mm box


def _wrap_code(src: str) -> str:
    """Hard-wrap long lines (Preformatted never wraps), keeping indentation + a continuation marker."""
    import textwrap

    out = []
    for line in src.strip("\n").splitlines():
        if len(line) <= CODE_WIDTH_CHARS:
            out.append(line)
            continue
        indent = " " * (len(line) - len(line.lstrip()) + 4)
        out.extend(textwrap.wrap(line, CODE_WIDTH_CHARS, subsequent_indent=indent + "» ",
                                 break_long_words=True, drop_whitespace=False))
    return "\n".join(out)


def code(src: str, caption: str | None = None) -> list:
    block = Table([[Preformatted(_wrap_code(src), S["code"])]], colWidths=[170 * mm])
    block.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CODE_BG), ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#d0d7de")),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    out = [block]
    if caption:
        out.append(P(caption, "caption"))
    else:
        out.append(Spacer(1, 6))
    return out


def table(rows: list[list[str]], widths_mm: list[float], header: bool = True) -> Table:
    data = [[Paragraph(c, S["cellb" if (header and i == 0) else "cell"]) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=[w * mm for w in widths_mm], repeatRows=1 if header else 0)
    style = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2ff")))
    t.setStyle(TableStyle(style))
    return t


# ---------------------------------------------------------------- diagrams
def _arrow(d: Drawing, x1, y1, x2, y2, color=MUTED, label: str | None = None):
    d.add(Line(x1, y1, x2, y2, strokeColor=color, strokeWidth=1))
    import math
    ang = math.atan2(y2 - y1, x2 - x1)
    s = 5
    d.add(Polygon([x2, y2, x2 - s * math.cos(ang - 0.4), y2 - s * math.sin(ang - 0.4),
                   x2 - s * math.cos(ang + 0.4), y2 - s * math.sin(ang + 0.4)], fillColor=color, strokeColor=color))
    if label:
        if abs(x2 - x1) > abs(y2 - y1):  # horizontal: start just after the TAIL, away from the arrowhead
            text_w = len(label) * 6.5 * 0.5
            lx = x1 + 3 if x2 > x1 else x1 - 3 - text_w
            ly = (y1 + y2) / 2 + 2
        else:  # vertical: beside the midpoint
            lx, ly = (x1 + x2) / 2 + 3, (y1 + y2) / 2
        d.add(String(lx, ly, label, fontName="Helvetica", fontSize=6.5, fillColor=MUTED))


def _box(d: Drawing, x, y, w, h, text: str, fill):
    d.add(Rect(x, y, w, h, rx=4, ry=4, fillColor=fill, strokeColor=colors.HexColor("#9ca3af"), strokeWidth=0.6))
    lines = text.split("\n")
    top = y + h / 2 + (len(lines) - 1) * 4.5
    for i, line in enumerate(lines):
        d.add(String(x + w / 2, top - i * 9 - 3, line, fontName="Helvetica-Bold" if i == 0 else "Helvetica",
                     fontSize=7.6 if i == 0 else 6.8, fillColor=INK, textAnchor="middle"))


def diagram(width_mm: float, height_mm: float, boxes: dict, edges: list) -> Drawing:
    """boxes: name -> (x_mm, y_mm, w_mm, h_mm, text, fill). edges: (src, dst, label|None, side)
    side: 'h' joins right edge -> left edge; 'v' joins bottom -> top; 'vu' bottom->top upward."""
    d = Drawing(width_mm * mm, height_mm * mm)
    for x, y, w, h, text, fill in boxes.values():
        _box(d, x * mm, y * mm, w * mm, h * mm, text, fill)
    for src, dst, label, side in edges:
        sx, sy, sw, sh = (v * mm for v in boxes[src][:4])
        tx, ty, tw, th = (v * mm for v in boxes[dst][:4])
        if side == "h":
            if tx > sx:
                _arrow(d, sx + sw, sy + sh / 2, tx, ty + th / 2, label=label)
            else:
                _arrow(d, sx, sy + sh / 2, tx + tw, ty + th / 2, label=label)
        elif side == "v":
            _arrow(d, sx + sw / 2, sy, tx + tw / 2, ty + th, label=label)
        else:  # 'vu'
            _arrow(d, sx + sw / 2, sy + sh, tx + tw / 2, ty, label=label)
    return d


def legend() -> Table:
    cells = [["Deterministic code", RULE_C], ["LLM", LLM_C], ["Data / storage", DATA_C], ["External service", EXT_C]]
    t = Table([[Paragraph(n, S["cell"]) for n, _ in cells]], colWidths=[40 * mm] * 4)
    t.setStyle(TableStyle([("BACKGROUND", (i, 0), (i, 0), c) for i, (_, c) in enumerate(cells)] +
                          [("BOX", (0, 0), (-1, -1), 0.4, colors.grey), ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.grey)]))
    return t


def qa(pairs: list[tuple[str, str]]) -> list:
    out = []
    for i, (q, a) in enumerate(pairs, 1):
        out.append(KeepTogether([P(f"Q{i}. {q}", "q"), P(a)]))
    return out


def build(path, title: str, subtitle: str, story: list) -> None:
    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(20 * mm, 10 * mm, title)
        canvas.drawRightString(190 * mm, 10 * mm, f"page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=16 * mm, bottomMargin=18 * mm, title=title, author="Rules vs LLMs take-home")
    doc.build([P(title, "title"), P(subtitle, "subtitle"), *story], onFirstPage=footer, onLaterPages=footer)


__all__ = ["P", "esc", "bullets", "code", "table", "diagram", "legend", "qa", "build", "PageBreak", "Spacer",
           "RULE_C", "LLM_C", "DATA_C", "EXT_C", "S"]
