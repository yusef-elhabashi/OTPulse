"""One UTF-8 CSV file per table, packed as a ZIP archive."""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

from otpulse.reporting.cells import safe_text
from otpulse.reporting.content import ReportContent, Table


def write_csv_bundle(content: ReportContent) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, table in content.tables.items():
            archive.writestr(f"{name}.csv", table_to_csv(table, content.timezone))
    return buffer.getvalue()


def table_to_csv(table: Table, timezone: ZoneInfo) -> bytes:
    """Times are written as ISO 8601 with their UTC offset. The BOM makes Excel read UTF-8."""
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\r\n")
    writer.writerow(table.columns)
    for row in table.rows:
        writer.writerow([_cell(value, timezone) for value in row])
    return text.getvalue().encode("utf-8-sig")


def _cell(value: object, timezone: ZoneInfo) -> object:
    if isinstance(value, datetime):
        return value.astimezone(timezone).isoformat(sep=" ", timespec="milliseconds")
    return safe_text(value) if isinstance(value, str) else value
