"""Printable PDF report."""

from __future__ import annotations

import io
import os
from collections.abc import Sequence
from datetime import datetime
from functools import lru_cache, partial
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Flowable,
    Frame,
    KeepTogether,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from otpulse.analytics.kpis import Kpi
from otpulse.detection.findings import format_span
from otpulse.domain.enums import CorrelationMethod, Priority
from otpulse.reporting.content import INSUFFICIENT, ReportContent

INK, SECONDARY, RULE = HexColor("#14212C"), HexColor("#566573"), HexColor("#D5DCE2")
NAVY, TEAL, PANEL = HexColor("#12283A"), HexColor("#0F7F7B"), HexColor("#F3F6F8")
PRIORITY_COLORS = {
    Priority.CRITICAL: HexColor("#C62F36"),
    Priority.HIGH: HexColor("#C77700"),
    Priority.MEDIUM: HexColor("#2F6FD0"),
    Priority.LOW: HexColor("#8795A1"),
}
MARGIN = 16 * mm
WIDTH = A4[0] - 2 * MARGIN
MAX_LISTED = 20
"""Detections and correlations printed in full; Excel and CSV always contain all of them."""

_FONT_FILES = (
    ("segoeui.ttf", "segoeuib.ttf"),
    ("arial.ttf", "arialbd.ttf"),
    ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
)
_HEADLINE_KPIS = (
    "total_events", "critical_events", "active_now", "average_rate", "peak_10min", "flood_count",
    "chattering_alarms", "standing_alarms", "duration_median", "ack_median",
)  # fmt: skip


@lru_cache(maxsize=1)
def _fonts() -> tuple[str, str]:
    """Register an installed Unicode font so that names in any Latin, Greek or Cyrillic script
    and symbols print; fall back to Helvetica."""
    folders = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
               Path("/usr/share/fonts/truetype/dejavu")]  # fmt: skip
    for folder in folders:
        for regular, bold in _FONT_FILES:
            if (folder / regular).is_file() and (folder / bold).is_file():
                try:
                    pdfmetrics.registerFont(TTFont("Report", str(folder / regular)))
                    pdfmetrics.registerFont(TTFont("Report-Bold", str(folder / bold)))
                except TTFError:
                    continue
                return "Report", "Report-Bold"
    return "Helvetica", "Helvetica-Bold"


class _Styles:
    def __init__(self) -> None:
        regular, bold = _fonts()
        self.regular, self.bold = regular, bold
        base = ParagraphStyle("base", fontName=regular, fontSize=9, leading=12.5, textColor=INK)
        self.body = base
        self.cell = ParagraphStyle("cell", base, fontSize=7.8, leading=10)
        self.cell_right = ParagraphStyle("cell_right", self.cell, alignment=TA_RIGHT)
        self.head = ParagraphStyle(
            "head", self.cell, fontName=bold, textColor=SECONDARY, fontSize=7.4
        )
        self.head_right = ParagraphStyle("head_right", self.head, alignment=TA_RIGHT)
        self.h1 = ParagraphStyle("h1", base, fontName=bold, fontSize=20, leading=25)
        self.h2 = ParagraphStyle(
            "h2", base, fontName=bold, fontSize=12.5, leading=16, spaceBefore=14, spaceAfter=5
        )
        self.note = ParagraphStyle("note", base, fontSize=8, leading=11, textColor=SECONDARY)
        self.value = ParagraphStyle("value", base, fontName=bold, fontSize=15, leading=18)
        self.absent = ParagraphStyle(
            "absent", base, fontName=bold, fontSize=9.5, leading=18, textColor=SECONDARY
        )


def write_pdf(content: ReportContent) -> bytes:
    styles = _Styles()
    buffer = io.BytesIO()
    document = BaseDocTemplate(
        buffer, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=24 * mm,
        bottomMargin=18 * mm, title=content.title, author=content.author or "OTPulse",
        creator="OTPulse",
    )  # fmt: skip
    frame = Frame(MARGIN, 18 * mm, WIDTH, A4[1] - 42 * mm, 0, 0, 0, 0)
    document.addPageTemplates(
        PageTemplate("page", [frame], onPage=partial(_decorate, content=content, styles=styles))
    )
    story: list[Flowable] = [
        *_opening(content, styles),
        *_key_figures(content, styles),
        *_activity(content, styles),
        *_priorities(content, styles),
        *_equipment(content, styles),
        *_detections(content, styles),
        *_correlations(content, styles),
        *_comparison(content, styles),
        *_source(content, styles),
        *_limitations(content, styles),
    ]
    document.build(story)
    return buffer.getvalue()


def _decorate(
    canvas: Canvas, document: BaseDocTemplate, *, content: ReportContent, styles: _Styles
) -> None:
    canvas.saveState()
    canvas.setFillColor(NAVY)
    canvas.rect(0, A4[1] - 14 * mm, A4[0], 14 * mm, stroke=0, fill=1)
    canvas.setFillColor(white)
    canvas.setFont(styles.bold, 10.5)
    canvas.drawString(MARGIN, A4[1] - 9 * mm, "OTPulse")
    canvas.setFont(styles.regular, 8)
    label = "SIMULATED DATA" if content.is_simulated else content.snapshot.origin.label
    canvas.drawRightString(A4[0] - MARGIN, A4[1] - 9 * mm, label)
    canvas.setFillColor(SECONDARY)
    canvas.setFont(styles.regular, 7.5)
    canvas.drawString(MARGIN, 10 * mm, _fit(content.snapshot.name, 70))
    canvas.drawRightString(A4[0] - MARGIN, 10 * mm, f"Page {document.page}")
    canvas.restoreState()


def _fit(text: str, length: int) -> str:
    return text if len(text) <= length else f"{text[: length - 1]}…"


def _text(value: object) -> str:
    """Escape text from alarm logs: Paragraph would otherwise read it as markup."""
    return escape(str(value))


def format_kpi(kpi: Kpi) -> str:
    """A KPI value with its unit, as printed in tiles."""
    if kpi.value is None:
        return INSUFFICIENT
    if kpi.unit == "s":
        return format_span(kpi.value)
    if kpi.unit == "%":
        return f"{kpi.value:.1f}%"
    if float(kpi.value).is_integer() and kpi.unit in ("alarms", "floods"):
        return f"{kpi.value:,.0f}"
    return f"{kpi.value:,.2f}"


def _table(
    styles: _Styles,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    widths: Sequence[float],
    right: Sequence[int] = (),
) -> Table:
    """A ruled table. ``widths`` are shares of the page width; ``right`` lists number columns."""
    total = sum(widths)
    body = [
        [
            Paragraph(_text(name), styles.head_right if index in right else styles.head)
            for index, name in enumerate(columns)
        ]
    ]
    body += [
        [
            Paragraph(_text(value), styles.cell_right if index in right else styles.cell)
            for index, value in enumerate(row)
        ]
        for row in rows
    ]
    table = Table(body, colWidths=[WIDTH * width / total for width in widths], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("LINEBELOW", (0, 0), (-1, 0), 0.8, SECONDARY),
                ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


# --- sections -----------------------------------------------------------------------------


def _opening(content: ReportContent, styles: _Styles) -> list[Flowable]:
    period = f"{content.local(content.period.start)} to {content.local(content.period.end)}"
    origin = content.snapshot.origin.label
    lines = [
        f"<b>Period</b>  {period} ({content.timezone.key})",
        f"<b>Data source</b>  {_text(content.snapshot.name)} ({origin})",
        f"<b>Generated</b>  {content.local(content.generated_at)}"
        + (f" by {_text(content.author)}" if content.author else ""),
    ]
    return [
        Paragraph(_text(content.title), styles.h1),
        *(Paragraph(line, styles.body) for line in lines),
    ]


def _key_figures(content: ReportContent, styles: _Styles) -> list[Flowable]:
    cells = []
    for key in _HEADLINE_KPIS:
        kpi = content.kpis[key]
        unit = f" ({kpi.unit})" if "/" in kpi.unit and kpi.value is not None else ""
        cells.append(
            [
                Paragraph(_text(kpi.label + unit), styles.note),
                Paragraph(format_kpi(kpi), styles.absent if kpi.value is None else styles.value),
            ]
        )
    grid = Table([cells[:5], cells[5:]], colWidths=[WIDTH / 5] * 5)
    grid.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), PANEL),
                ("INNERGRID", (0, 0), (-1, -1), 3, white),
                ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return [Paragraph("Key figures", styles.h2), grid]


def _activity(content: ReportContent, styles: _Styles) -> list[Flowable]:
    trend = content.trend
    values = [float(value) for value in trend["per_hour"]]
    starts = [moment.to_pydatetime() for moment in trend["start"]]
    caption = (
        f"Alarms per hour, by {content.bucket.label.lower()}. The flood threshold of "
        f"{content.snapshot.detection_params.flood.start_count} alarms in "
        f"{content.snapshot.detection_params.flood.window_minutes:g} minutes equals "
        f"{content.flood_rate_per_hour:g} per hour."
    )
    chart = _columns(values, starts, content.flood_rate_per_hour, styles)
    return [
        KeepTogether(
            [Paragraph("Alarm activity", styles.h2), chart, Paragraph(caption, styles.note)]
        )
    ]


def _columns(
    values: list[float], starts: list[datetime], threshold: float, styles: _Styles
) -> Drawing:
    height, left, bottom, top = 150, 34, 18, 10
    drawing = Drawing(WIDTH, height)
    plot_width, plot_height = WIDTH - left - 4, height - bottom - top
    peak = max([*values, 1.0])
    show_threshold = threshold <= peak * 3
    limit = _nice_ceiling(max(peak, threshold if show_threshold else 0))
    for step in range(5):
        y = bottom + plot_height * step / 4
        drawing.add(Line(left, y, left + plot_width, y, strokeColor=RULE, strokeWidth=0.5))
        drawing.add(_label(left - 5, y - 2.5, f"{limit * step / 4:g}", styles, "end"))
    slot = plot_width / len(values)
    bar = min(24.0, max(slot - 1.2, slot * 0.6))
    for index, value in enumerate(values):
        if value > 0:
            x = left + slot * index + (slot - bar) / 2
            size = plot_height * value / limit
            drawing.add(Rect(x, bottom, bar, size, fillColor=TEAL, strokeColor=None))
    if show_threshold:
        y = bottom + plot_height * threshold / limit
        line = Line(left, y, left + plot_width, y, strokeColor=SECONDARY, strokeWidth=1.1)
        line.strokeDashArray = [5, 3]
        drawing.add(line)
        name = f"Flood threshold {threshold:g}/h"
        drawing.add(_label(left + plot_width, y + 3, name, styles, "end"))
    for index in sorted({0, len(values) // 4, len(values) // 2, 3 * len(values) // 4}):
        anchor = "start" if index == 0 else "middle"
        x = left + slot * (index + (0 if index == 0 else 0.5))
        drawing.add(_label(x, 5, f"{starts[index]:%d %b %H:%M}", styles, anchor))
    return drawing


def _label(x: float, y: float, text: str, styles: _Styles, anchor: str) -> String:
    return String(
        x, y, text, fontName=styles.regular, fontSize=7, fillColor=SECONDARY, textAnchor=anchor
    )


def _nice_ceiling(value: float) -> float:
    """The smallest round number at or above ``value`` that divides well into quarters."""
    magnitude = 1.0
    while magnitude * 10 < value:
        magnitude *= 10
    for factor in (1, 2, 4, 6, 8, 10, 12, 16, 20):
        if factor * magnitude >= value:
            return factor * magnitude
    return value


def _priorities(content: ReportContent, styles: _Styles) -> list[Flowable]:
    table = content.tables["priorities"]
    total = sum(row[1] for row in table.rows) or 1
    drawing = Drawing(WIDTH, 16)
    x = 0.0
    for priority, row in zip(Priority, table.rows, strict=True):
        width = WIDTH * row[1] / total
        if width > 0:
            color: Color = PRIORITY_COLORS[priority]
            drawing.add(
                Rect(x, 2, max(width - 1.5, 0.8), 11, fillColor=color, strokeColor=None, rx=1.5)
            )
            x += width
    rows = [[name, f"{count:,}", f"{share:.1f}%"] for name, count, share in table.rows]
    listing = _table(styles, table.columns, rows, (2, 1, 1), right=(1, 2))
    marks = [
        ("LINEBEFORE", (0, index), (0, index), 4, PRIORITY_COLORS[priority])
        for index, priority in enumerate(Priority, start=1)
    ]
    listing.setStyle(TableStyle([*marks, ("LEFTPADDING", (0, 1), (0, -1), 8)]))
    return [KeepTogether([Paragraph("Priority distribution", styles.h2), drawing, listing])]


def _equipment(content: ReportContent, styles: _Styles) -> list[Flowable]:
    rows = [
        [row[0], row[1], row[2], f"{row[3]:.0f}", f"{row[4]:,}", f"{row[6]:,}", row[10], row[11],
         row[12]]
        for row in content.tables["equipment"].rows[:12]
    ]  # fmt: skip
    listing = _table(
        styles,
        ["Equipment", "Type", "Area", "Score", "Alarms", "Critical", "Chattering", "Standing",
         "Repeated"],
        rows,
        (2.2, 2, 2.2, 0.9, 1.1, 1.1, 1.3, 1.2, 1.2),
        right=(3, 4, 5, 6, 7, 8),
    )  # fmt: skip
    note = (
        "The problem score (0 to 100) ranks equipment within this period: 40 points for alarm "
        "count, 30 for priority load and 30 for chattering, standing and repeated detections, "
        "each relative to the highest value. It does not measure condition or risk."
    )
    return [Paragraph("Equipment analysis", styles.h2), listing, Spacer(1, 4),
            Paragraph(note, styles.note)]  # fmt: skip


def _cited_events(content: ReportContent) -> dict[str, list[str]]:
    cited: dict[str, list[str]] = {}
    for reference, event, *_ in content.tables["evidence"].rows:
        cited.setdefault(reference, []).append(event)
    return cited


def _evidence_text(events: list[str]) -> str:
    shown = ", ".join(events[:6])
    return f"{shown} and {len(events) - 6} more" if len(events) > 6 else shown


def _detections(content: ReportContent, styles: _Styles) -> list[Flowable]:
    rows = content.tables["detections"].rows
    story: list[Flowable] = [Paragraph("Detections", styles.h2)]
    if not rows:
        return [*story, Paragraph("No pattern met its threshold in this period.", styles.body)]
    cited = _cited_events(content)
    order = {item.label: item.rank for item in Priority}
    ranked = sorted(rows, key=lambda row: (order[row[2]], -row[7]))[:MAX_LISTED]
    story.append(
        _table(
            styles,
            ["ID", "Type", "Severity", "Start", "What was found", "Evidence"],
            [
                [*row[:3], content.local(row[4]), row[8], _evidence_text(cited[row[0]])]
                for row in ranked
            ],
            (1, 1.4, 1, 1.5, 4.6, 2),
        )
    )
    story.append(_listing_note(len(ranked), len(rows), "detections", styles))
    return story


def _correlations(content: ReportContent, styles: _Styles) -> list[Flowable]:
    rows = content.tables["correlations"].rows
    story: list[Flowable] = [Paragraph("Correlations", styles.h2)]
    if not rows:
        return [*story, Paragraph("No related events were found in this period.", styles.body)]
    cited = _cited_events(content)
    first = (CorrelationMethod.CAUSAL_CANDIDATE.label, CorrelationMethod.SEQUENCE.label)
    ranked = sorted(rows, key=lambda row: (row[1] not in first, -row[5]))[:MAX_LISTED]
    story.append(
        _table(
            styles,
            ["ID", "Method", "Strength", "Start", "Why the events are associated", "Evidence"],
            [
                [row[0], row[1], f"{row[5]:.2f}", content.local(row[3]), row[10],
                 _evidence_text(cited[row[0]])]
                for row in ranked
            ],
            (1, 1.5, 0.9, 1.5, 4.6, 2),
            right=(2,),
        )
    )  # fmt: skip
    story.append(_listing_note(len(ranked), len(rows), "correlations", styles))
    return story


def _listing_note(shown: int, total: int, kind: str, styles: _Styles) -> Paragraph:
    text = (
        f"{shown} of {total} {kind} are listed. The Excel and CSV reports contain all of them."
        if shown < total
        else f"All {total} {kind} are listed."
    )
    return Paragraph(text, styles.note)


def _comparison(content: ReportContent, styles: _Styles) -> list[Flowable]:
    table = content.tables["comparison"]
    rows = [[_number(value) for value in row] for row in table.rows]
    listing = _table(styles, table.columns, rows, (2.4, 1.5, 1.5, 1.5, 1), right=(1, 2, 3))
    return [KeepTogether([Paragraph("Historical comparison", styles.h2), listing])]


def _number(value: object) -> str:
    return f"{value:,.2f}".removesuffix(".00") if isinstance(value, float) else str(value)


def _source(content: ReportContent, styles: _Styles) -> list[Flowable]:
    table = content.tables["about"]
    return [
        Paragraph("Data source and settings", styles.h2),
        _table(styles, table.columns, table.rows, (1, 3)),
    ]


def _limitations(content: ReportContent, styles: _Styles) -> list[Flowable]:
    notes = [Paragraph(f"• {_text(row[0])}", styles.body) for row in
             content.tables["limitations"].rows]  # fmt: skip
    return [KeepTogether([Paragraph("Limitations", styles.h2), *notes])]
