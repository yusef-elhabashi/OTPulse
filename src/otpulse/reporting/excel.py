"""Excel workbook with one sheet per table."""

from __future__ import annotations

import io
from datetime import datetime

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from otpulse.reporting.cells import safe_text
from otpulse.reporting.content import ReportContent, Table

SHEETS = (
    "about", "kpis", "priorities", "comparison", "trend", "equipment", "detections",
    "correlations", "evidence", "alarms", "limitations",
)  # fmt: skip
MAX_ROWS = 1_048_575
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", start_color="12283A")
_WIDE = {"Explanation", "Note", "Value", "Title", "Description", "Subject", "Contribution"}


def write_excel(content: ReportContent) -> bytes:
    book = Workbook(write_only=True)
    book.properties.title = content.title
    book.properties.creator = "OTPulse"
    for name in SHEETS:
        _write_sheet(book, content.tables[name], content)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _write_sheet(book: Workbook, table: Table, content: ReportContent) -> None:
    sheet = book.create_sheet(table.title)
    sheet.freeze_panes = "A2"
    for index, column in enumerate(table.columns, start=1):
        width = 60 if column in _WIDE else max(14, len(column) + 3)
        sheet.column_dimensions[get_column_letter(index)].width = width
    header = []
    for column in table.columns:
        cell = WriteOnlyCell(sheet, value=column)
        cell.font, cell.fill = _HEADER_FONT, _HEADER_FILL
        cell.alignment = Alignment(vertical="center")
        header.append(cell)
    sheet.append(header)
    for row in table.rows[:MAX_ROWS]:
        sheet.append([_cell(sheet, value, content) for value in row])
    last = get_column_letter(len(table.columns))
    sheet.auto_filter.ref = f"A1:{last}{min(len(table.rows), MAX_ROWS) + 1}"


def _cell(sheet: object, value: object, content: ReportContent) -> object:
    if isinstance(value, datetime):  # Excel has no timezones: write local time
        cell = WriteOnlyCell(sheet, value.astimezone(content.timezone).replace(tzinfo=None))
        cell.number_format = "yyyy-mm-dd hh:mm:ss"
        return cell
    return safe_text(value) if isinstance(value, str) else value
