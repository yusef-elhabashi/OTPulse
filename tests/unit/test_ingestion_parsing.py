"""Reading files and normalising them to canonical records. No database involved."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime

import pytest
from openpyxl import Workbook

from otpulse.domain.enums import AlarmAction, IssueSeverity, Priority
from otpulse.errors import IngestionError, UnsafeFileError
from otpulse.ingestion.mapping import suggest_mapping
from otpulse.ingestion.normalizer import DateOrder, ImportOptions, NormalizedImport, normalize
from otpulse.ingestion.readers import read_table

HEADER = "Timestamp,Tag,Equipment,Area,Priority,State,Description\n"
ROW = "2026-01-05 08:00:00,P-101.VIB,P-101,Pumping,High,ACTIVE,Vibration high\n"


def parse(text: str, **options: object) -> NormalizedImport:
    table = read_table(text.encode(), "log.csv")
    return normalize(table, suggest_mapping(table.columns), ImportOptions(**options))


def codes(result: NormalizedImport, severity: IssueSeverity) -> list[str]:
    return [issue.code for issue in result.issues if issue.severity is severity]


# --- readers ------------------------------------------------------------------------------


def test_csv_xlsx_and_json_give_the_same_records() -> None:
    columns = HEADER.strip().split(",")
    values = ROW.strip().split(",")
    book = Workbook()
    book.active.append(columns)
    book.active.append([datetime(2026, 1, 5, 8, 0), *values[1:]])  # noqa: DTZ001
    buffer = io.BytesIO()
    book.save(buffer)
    files = {
        "log.csv": (HEADER + ROW).encode(),
        "log.xlsx": buffer.getvalue(),
        "log.json": json.dumps([dict(zip(columns, values, strict=True))]).encode(),
        "wrapped.json": json.dumps({"events": [dict(zip(columns, values, strict=True))]}).encode(),
    }
    seen = set()
    for name, data in files.items():
        table = read_table(data, name)
        result = normalize(table, suggest_mapping(table.columns), ImportOptions())
        assert result.issues == [], name
        seen.add(result.records[0].fingerprint())
    assert len(seen) == 1


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_csv_delimiters_are_detected(delimiter: str) -> None:
    result = parse((HEADER + ROW).replace(",", delimiter))
    assert result.records[0].tag == "P-101.VIB"


def test_rows_with_too_many_fields_are_reported_not_dropped() -> None:
    result = parse(HEADER + ROW + ROW.strip() + ",surplus,fields\n")
    assert (result.total_rows, result.rejected_rows, len(result.records)) == (2, 1, 1)
    assert codes(result, IssueSeverity.ERROR) == ["ROW_SHAPE"]


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("tool.exe", b"MZ", "CSV, XLSX and JSON"),
        ("macro.xlsm", b"PK", "CSV, XLSX and JSON"),
        ("fake.xlsx", b"MZ not a workbook", "not a valid XLSX"),
        ("binary.csv", b"a,b\n\x00\x01,2\n", "binary data"),
        ("empty.csv", b"", "empty"),
        ("broken.json", b'{"events": [', "not valid JSON"),
        ("deep.json", b"[" * 200_000, "not valid JSON"),
        ("scalar.json", b"42", "list of records"),
    ],
)
def test_unsupported_or_unsafe_files_are_refused(name: str, data: bytes, message: str) -> None:
    with pytest.raises(IngestionError, match=message):
        read_table(data, name)


def test_oversized_files_are_refused_before_parsing() -> None:
    with pytest.raises(UnsafeFileError, match="larger than"):
        read_table(b"a,b\n" * 400_000, "big.csv", max_bytes=1_000_000)


def test_a_workbook_that_expands_enormously_is_refused() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b"0" * 60_000_000)
    with pytest.raises(UnsafeFileError, match="expands to"):
        read_table(buffer.getvalue(), "bomb.xlsx", max_bytes=1_000_000)


def test_too_many_rows_are_refused() -> None:
    with pytest.raises(UnsafeFileError, match="rows"):
        read_table((HEADER + ROW * 11).encode(), "log.csv", max_rows=10)


# --- mapping ------------------------------------------------------------------------------


def test_common_scada_column_names_are_recognised() -> None:
    mapping = suggest_mapping(
        ["Event Time", "TagName", "Alarm Type", "Pri", "Alarm State", "Msg", "Asset", "Unit Area"]
    )
    assert mapping["timestamp"] == "Event Time"
    assert mapping["tag"] == "TagName"
    assert mapping["condition"] == "Alarm Type"
    assert mapping["priority"] == "Pri"
    assert mapping["state"] == "Alarm State"
    assert mapping["message"] == "Msg"
    assert mapping["equipment"] == "Asset"
    assert mapping["area"] == "Unit Area"


def test_a_missing_required_column_stops_the_import() -> None:
    with pytest.raises(IngestionError, match="Alarm tag"):
        parse("Timestamp,Priority\n2026-01-05 08:00:00,High\n")


# --- validation ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "code", "field"),
    [
        ("not-a-date,T1,E,A,High,ACTIVE,x", "INVALID_TIMESTAMP", "timestamp"),
        ("2026-02-30 08:00:00,T1,E,A,High,ACTIVE,x", "INVALID_TIMESTAMP", "timestamp"),
        ("2026,T1,E,A,High,ACTIVE,x", "INVALID_TIMESTAMP", "timestamp"),
        (",T1,E,A,High,ACTIVE,x", "MISSING_TIMESTAMP", "timestamp"),
        ("1970-01-01 00:00:00,T1,E,A,High,ACTIVE,x", "IMPLAUSIBLE_TIMESTAMP", "timestamp"),
        ("2026-01-05 08:00:00,,E,A,High,ACTIVE,x", "MISSING_TAG", "tag"),
        ("2026-01-05 08:00:00,T1,E,A,Purple,ACTIVE,x", "UNSUPPORTED_PRIORITY", "priority"),
        ("2026-01-05 08:00:00,T1,E,A,,ACTIVE,x", "MISSING_PRIORITY", "priority"),
        ("2026-01-05 08:00:00,T1,E,A,High,WOBBLY,x", "UNSUPPORTED_STATE", "state"),
        (f"2026-01-05 08:00:00,{'T' * 200},E,A,High,ACTIVE,x", "INVALID_VALUE", "tag"),
    ],
)
def test_invalid_rows_are_rejected_with_a_reason(row: str, code: str, field: str) -> None:
    result = parse(HEADER + ROW + row + "\n")
    assert len(result.records) == 1, "the valid row is still accepted"
    assert result.rejected_rows == 1
    (issue,) = [item for item in result.issues if item.severity is IssueSeverity.ERROR]
    assert (issue.code, issue.field, issue.row_number) == (code, field, 3)
    assert issue.raw_record is not None, "the original row is kept"


def test_every_row_is_accounted_for() -> None:
    bad = "oops,T1,E,A,Purple,ACTIVE,x\n"
    result = parse(HEADER + ROW + ROW + bad + bad)
    assert result.total_rows == 4
    assert len(result.records) + result.rejected_rows + result.duplicate_records == 4
    assert result.duplicate_records == 1


def test_missing_equipment_is_a_warning() -> None:
    result = parse(HEADER + "2026-01-05 08:00:00,T1,,,High,ACTIVE,x\n")
    assert result.records[0].equipment == "UNASSIGNED"
    assert codes(result, IssueSeverity.WARNING) == ["MISSING_EQUIPMENT"]


def test_custom_priority_and_state_names_can_be_mapped() -> None:
    text = HEADER + "2026-01-05 08:00:00,T1,E,A,750,KOMMT,x\n"
    result = parse(text, priority_map={"750": "CRITICAL"}, state_map={"kommt": "ACTIVATE"})
    assert result.records[0].priority is Priority.CRITICAL
    assert result.records[0].action is AlarmAction.ACTIVATE


def test_numeric_priorities_are_read_with_a_visible_assumption() -> None:
    result = parse(HEADER + "2026-01-05 08:00:00,T1,E,A,1,ACTIVE,x\n")
    assert result.records[0].priority is Priority.CRITICAL
    assert codes(result, IssueSeverity.WARNING) == ["NUMERIC_PRIORITY"]


# --- time ---------------------------------------------------------------------------------


def _time_of(value: str, **options: object) -> datetime:
    return parse(f"{HEADER}{value},T1,E,A,High,ACTIVE,x\n", **options).records[0].occurred_at


def test_local_times_are_converted_using_the_chosen_timezone() -> None:
    moment = _time_of("2026-01-05 08:00:00", timezone="Africa/Cairo")
    assert moment == datetime(2026, 1, 5, 6, 0, tzinfo=UTC)


def test_an_explicit_offset_wins_over_the_chosen_timezone() -> None:
    moment = _time_of("2026-01-05T08:00:00.250+03:00", timezone="Africa/Cairo")
    assert moment == datetime(2026, 1, 5, 5, 0, 0, 250_000, tzinfo=UTC)


@pytest.mark.parametrize(
    "value", ["13/01/2026 08:00:00", "13.01.2026 08:00:00", "1/13/2026 8:00:00 AM", "1768291200"]
)
def test_common_timestamp_formats(value: str) -> None:
    assert _time_of(value) == datetime(2026, 1, 13, 8, 0, tzinfo=UTC)


def test_ambiguous_day_and_month_are_flagged_and_can_be_decided() -> None:
    row = "03/04/2026 08:00:00,T1,E,A,High,ACTIVE,x\n"
    automatic = parse(HEADER + row)
    assert automatic.records[0].occurred_at.month == 4
    assert codes(automatic, IssueSeverity.WARNING) == ["AMBIGUOUS_DATE_ORDER"]
    decided = parse(HEADER + row, date_order=DateOrder.MONTH_FIRST)
    assert decided.records[0].occurred_at.month == 3
    assert decided.issues == []


def test_clock_changes_are_flagged() -> None:
    rows = (
        "2026-10-25 02:30:00,T1,E,A,High,ACTIVE,repeated hour\n"
        "2026-03-29 02:30:00,T2,E,A,High,ACTIVE,skipped hour\n"
    )
    result = parse(HEADER + rows, timezone="Europe/Berlin")
    assert len(result.records) == 2
    assert set(codes(result, IssueSeverity.WARNING)) == {"AMBIGUOUS_LOCAL_TIME", "SKIPPED_HOUR"}


def test_newest_first_logs_keep_same_second_records_in_their_true_order() -> None:
    result = parse(
        HEADER
        + "2026-01-05 08:00:09,T1,E,A,High,ACTIVE,later\n"
        + "2026-01-05 08:00:00,T1,E,A,High,CLEAR,x\n"
        + "2026-01-05 08:00:00,T1,E,A,High,ACTIVE,x\n"
    )
    assert [record.action for record in result.records][:2] == [
        AlarmAction.ACTIVATE,
        AlarmAction.CLEAR,
    ]


# --- one row per alarm --------------------------------------------------------------------


def test_one_row_per_alarm_exports_become_linked_records() -> None:
    result = parse(
        "Alarm Time,Ack Time,Clear Time,Tag,Priority\n"
        "2026-01-05 08:00:00,2026-01-05 08:01:00,2026-01-05 08:05:00,T1,High\n"
        "2026-01-05 09:00:00,,,T1,High\n"
    )
    assert [record.action for record in result.records] == [
        AlarmAction.ACTIVATE,
        AlarmAction.ACKNOWLEDGE,
        AlarmAction.CLEAR,
        AlarmAction.ACTIVATE,
    ]
    first = result.records[0].occurred_at
    assert {record.occurrence_at for record in result.records[:3]} == {first}


def test_a_clear_time_before_the_alarm_time_is_rejected() -> None:
    result = parse(
        "Alarm Time,Clear Time,Tag,Priority\n2026-01-05 08:00:00,2026-01-05 07:00:00,T1,High\n"
    )
    assert codes(result, IssueSeverity.ERROR) == ["TIME_ORDER"]
    assert result.records == []


def test_state_logs_with_an_acknowledge_time_keep_their_clears() -> None:
    """A cleared row is a clear, even when the file also has an acknowledge time column."""
    result = parse(
        "Timestamp,Tag,Priority,State,Ack Time\n"
        "2026-01-05 08:00:00,T1,High,ACTIVE,2026-01-05 08:01:00\n"
        "2026-01-05 08:05:00,T1,High,CLEARED,2026-01-05 08:01:00\n"
        "2026-01-05 09:00:00,T1,High,ACTIVE,\n"
        "2026-01-05 09:05:00,T1,High,CLEARED,\n"
    )
    assert [record.action for record in result.records] == [
        AlarmAction.ACTIVATE,
        AlarmAction.ACKNOWLEDGE,
        AlarmAction.CLEAR,
        AlarmAction.ACTIVATE,
        AlarmAction.CLEAR,
    ]
    assert codes(result, IssueSeverity.ERROR) == []
    assert "STATE_WITH_ACK_TIME" in codes(result, IssueSeverity.WARNING)


# --- numbers ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("12.5", 12.5),
        ("12,5", 12.5),
        ("1,234.5", 1234.5),
        ("1.234,5", 1234.5),
        ("1,234,567", 1234567.0),
        ("1.234.567", 1234567.0),
        ("-3,25", -3.25),
    ],
)
def test_decimal_and_thousands_separators(text: str, value: float) -> None:
    result = parse(f'Timestamp,Tag,Priority,Value\n2026-01-05 08:00:00,T1,High,"{text}"\n')
    assert result.records[0].value == value


def test_an_ambiguous_number_is_flagged() -> None:
    result = parse('Timestamp,Tag,Priority,Value\n2026-01-05 08:00:00,T1,High,"1,234"\n')
    assert result.records[0].value == 1.234
    assert "AMBIGUOUS_NUMBER" in codes(result, IssueSeverity.WARNING)


# --- suppression, bypass, maintenance and out-of-service columns ---------------------------


@pytest.mark.parametrize(
    ("column", "field"),
    [
        ("Suppressed", "suppressed"),
        ("Shelved", "suppressed"),
        ("Bypass", "bypassed"),
        ("Inhibited", "bypassed"),
        ("In Maintenance", "maintenance"),
        ("Maintenance Mode", "maintenance"),
        ("Out Of Service", "out_of_service"),
        ("OOS", "out_of_service"),
    ],
)
def test_suppression_columns_are_recognised(column: str, field: str) -> None:
    assert suggest_mapping(["Timestamp", "Tag", "Priority", column])[field] == column


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Yes", True), ("TRUE", True), ("1", True), ("Suppressed", True), ("Shelved", True),
        ("no", False), ("False", False), ("0", False), ("Not suppressed", False),
        ("", None), ("N/A", None),
    ],
)  # fmt: skip
def test_suppression_values_are_read(text: str, expected: bool | None) -> None:
    result = parse(HEADER.strip() + ",Suppressed\n" + ROW.strip() + f",{text}\n")
    assert result.records[0].inhibits.suppressed is expected
    assert result.issues == []


def test_an_unknown_suppression_value_is_reported_and_left_open() -> None:
    result = parse(HEADER.strip() + ",Suppressed\n" + ROW.strip() + ",perhaps\n")
    assert result.records[0].inhibits.suppressed is None
    assert codes(result, IssueSeverity.WARNING) == ["UNKNOWN_FLAG"]


def test_a_log_without_suppression_columns_says_nothing_about_them() -> None:
    record = parse(HEADER + ROW).records[0]
    assert not any(value is not None for value in record.inhibits)
