"""Read CSV, XLSX and JSON files into plain text tables.

Uploaded files are untrusted. The type is taken from an allow-list and checked against the
content, size limits apply before parsing, nothing is written to disk, and cell content is
only ever treated as text: formulas, macros and links are never evaluated.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import PurePath
from typing import Any

from openpyxl import load_workbook

from otpulse.errors import IngestionError, UnsafeFileError

DEFAULT_MAX_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_ROWS = 500_000
MAX_COLUMNS = 200
_MAX_EXPANSION = 20
"""A workbook may unpack to at most this many times the upload limit."""
_RECORD_KEYS = ("events", "alarms", "records", "data", "items")


@dataclass(frozen=True, slots=True)
class SourceRow:
    """One data row. ``number`` is its position in the file as a person would count it."""

    number: int
    values: dict[str, str]
    problem: str | None = None


@dataclass(frozen=True, slots=True)
class SourceTable:
    file_name: str
    file_format: str
    sha256: str
    columns: list[str]
    rows: list[SourceRow]
    notes: list[str] = field(default_factory=list)


def read_table(
    data: bytes,
    file_name: str,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> SourceTable:
    """Parse an uploaded file. Raises :class:`IngestionError` when it cannot be used."""
    name = PurePath(file_name.replace("\\", "/")).name[:255]
    suffix = PurePath(name).suffix.lower()
    if suffix not in (".csv", ".xlsx", ".json"):
        raise UnsafeFileError(f"{name} was not read: only CSV, XLSX and JSON files are accepted.")
    if not data:
        raise IngestionError(f"{name} is empty.")
    if len(data) > max_bytes:
        raise UnsafeFileError(f"{name} is larger than the {max_bytes / 1_048_576:.0f} MB limit.")

    notes: list[str] = []
    if suffix == ".csv":
        columns, rows = _read_csv(data, name, notes, max_rows)
    elif suffix == ".xlsx":
        columns, rows = _read_xlsx(data, name, notes, max_rows, max_bytes)
    else:
        columns, rows = _read_json(data, name, max_rows)
    if not rows:
        raise IngestionError(f"{name} has no data rows.")
    if len(columns) > MAX_COLUMNS:
        raise UnsafeFileError(f"{name} has {len(columns)} columns; the limit is {MAX_COLUMNS}.")
    return SourceTable(name, suffix[1:], hashlib.sha256(data).hexdigest(), columns, rows, notes)


def _read_csv(
    data: bytes, name: str, notes: list[str], max_rows: int
) -> tuple[list[str], list[SourceRow]]:
    text = _decode(data, name, notes)
    if "\x00" in text:
        raise UnsafeFileError(f"{name} contains binary data and is not a CSV file.")
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = max(",;\t|", key=first_line.count)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        return _tabulate(enumerate_lines(reader), name, max_rows)
    except csv.Error as error:
        raise IngestionError(f"{name} is not a readable CSV file: {error}.") from error


def enumerate_lines(reader: Any) -> Iterator[tuple[int, list[str]]]:
    """Pair each CSV record with the file line it starts on."""
    line = 1
    for values in reader:
        yield line, values
        line = reader.line_num + 1


def _decode(data: bytes, name: str, notes: list[str]) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ["utf-16"]
    else:
        encodings = ["utf-8-sig", "cp1252"]
    for encoding in encodings:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding == "cp1252":
            notes.append("The file is not UTF-8. It was read as Windows-1252.")
        return text
    raise IngestionError(f"The text encoding of {name} was not recognised. Save it as UTF-8.")


def _read_xlsx(
    data: bytes, name: str, notes: list[str], max_rows: int, max_bytes: int
) -> tuple[list[str], list[SourceRow]]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            expanded = sum(item.file_size for item in archive.infolist())
    except zipfile.BadZipFile as error:
        raise UnsafeFileError(f"{name} is not a valid XLSX workbook.") from error
    if expanded > max_bytes * _MAX_EXPANSION:
        raise UnsafeFileError(
            f"{name} expands to {expanded / 1_048_576:.0f} MB, which is not plausible for an "
            "alarm log."
        )
    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        sheet = book.worksheets[0]
        if len(book.worksheets) > 1:
            notes.append(f'Only the first sheet, "{sheet.title}", was read.')
        lines = (
            (number, [_cell_text(cell) for cell in cells])
            for number, cells in enumerate(sheet.iter_rows(values_only=True), start=1)
        )
        table = _tabulate(lines, name, max_rows)
        book.close()
    except IngestionError:
        raise
    except Exception as error:  # openpyxl raises many types on malformed workbooks
        raise IngestionError(f"{name} is not a valid XLSX workbook.") from error
    return table


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _tabulate(
    lines: Iterator[tuple[int, Sequence[str]]], name: str, max_rows: int
) -> tuple[list[str], list[SourceRow]]:
    """Use the first non-blank line as the header; keep misshapen rows, marked as such."""
    columns: list[str] = []
    rows: list[SourceRow] = []
    for number, cells in lines:
        values = [cell.strip() for cell in cells]
        if not any(values):
            continue
        if not columns:
            while values and not values[-1]:
                values.pop()
            columns = _unique_names(values)
            continue
        problem = None
        if any(values[len(columns) :]):
            problem = f"The row has {len(values)} fields but the header has {len(columns)}."
        padded = values + [""] * (len(columns) - len(values))
        rows.append(SourceRow(number, dict(zip(columns, padded, strict=False)), problem))
        if len(rows) > max_rows:
            raise UnsafeFileError(f"{name} has more than {max_rows:,} rows. Split it and retry.")
    return columns, rows


def _unique_names(names: Sequence[str]) -> list[str]:
    result: list[str] = []
    for position, name in enumerate(names, start=1):
        base = name or f"Column {position}"
        candidate, copy = base, 2
        while candidate in result:
            candidate, copy = f"{base} ({copy})", copy + 1
        result.append(candidate)
    return result


def _read_json(data: bytes, name: str, max_rows: int) -> tuple[list[str], list[SourceRow]]:
    try:
        text = data.decode("utf-8-sig")
        content = _load_json(text)
    except (ValueError, RecursionError) as error:
        raise IngestionError(f"{name} is not valid JSON.") from error
    if isinstance(content, dict):
        content = next(
            (content[key] for key in _RECORD_KEYS if isinstance(content.get(key), list)), [content]
        )
    if not isinstance(content, list):
        raise IngestionError(f"{name} must contain a list of records.")
    if len(content) > max_rows:
        raise UnsafeFileError(f"{name} has more than {max_rows:,} rows. Split it and retry.")

    columns: dict[str, None] = {}
    rows: list[SourceRow] = []
    for number, item in enumerate(content, start=1):
        if not isinstance(item, dict):
            rows.append(
                SourceRow(number, {"value": json.dumps(item)}, "The entry is not an object.")
            )
            continue
        values = {str(key): _json_text(value) for key, value in item.items()}
        columns.update(dict.fromkeys(values))
        rows.append(SourceRow(number, values))
    return list(columns), rows


def _load_json(text: str) -> Any:
    """Standard JSON, or JSON Lines when the whole text is not one document."""
    try:
        return json.loads(text)
    except ValueError:
        lines = [line for line in text.splitlines() if line.strip()]
        if len(lines) < 2:
            raise
        return [json.loads(line) for line in lines]


def _json_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False)
    return _cell_text(value).strip()
