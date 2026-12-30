"""Validate a source table and convert it to canonical records.

Every source row ends up in exactly one place: accepted, rejected with a reason, or counted
as a duplicate. ``total_rows == accepted_rows + rejected_rows + duplicate_rows`` always holds.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import available_timezones

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from otpulse.domain.enums import AlarmAction, EquipmentType, IssueSeverity, Priority
from otpulse.domain.inhibits import FLAGS, Inhibits
from otpulse.domain.records import DEFAULT_CONDITION, UNASSIGNED, CanonicalRecord
from otpulse.errors import IngestionError
from otpulse.ingestion.mapping import ColumnMapping
from otpulse.ingestion.readers import SourceRow, SourceTable
from otpulse.ingestion.schema import (
    FIELD_BY_NAME,
    FIELDS,
    FLAG_SYNONYMS,
    NUMERIC_PRIORITIES,
    PRIORITY_SYNONYMS,
    STATE_SYNONYMS,
)
from otpulse.ingestion.timestamps import DateOrder, parse_times

EARLIEST_PLAUSIBLE = datetime(1990, 1, 1, tzinfo=UTC)
"""Older timestamps are unset clocks (1970-01-01) rather than alarms."""

_TIME_FIELDS = ("timestamp", "acknowledged_at", "cleared_at")
_NUMBER_FIELDS = ("value", "setpoint")


_AMBIGUOUS_NUMBER = re.compile(r"[+-]?[1-9]\d{0,2},\d{3}")
"""Such as 1,234: a decimal comma in one country, a thousands separator in another."""


def _plain_number(text: str) -> str:
    """Remove thousands separators. With both signs present, the last one is the decimal."""
    if "," in text and "." in text:
        thousands, decimal = (",", ".") if text.rfind(".") > text.rfind(",") else (".", ",")
        return text.replace(thousands, "").replace(decimal, ".")
    for sign in (",", "."):
        if text.count(sign) > 1:
            return text.replace(sign, "")
    return text.replace(",", ".")


class ImportOptions(BaseModel):
    """Choices made by the person importing. Stored with the import job."""

    model_config = ConfigDict(frozen=True)

    timezone: str = "UTC"
    date_order: DateOrder = DateOrder.AUTO
    timestamp_format: str | None = None
    priority_map: dict[str, Priority] = Field(default_factory=dict)
    state_map: dict[str, AlarmAction] = Field(default_factory=dict)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        if value not in available_timezones():
            raise ValueError(f"{value} is not a known timezone")
        return value

    @field_validator("priority_map", "state_map", mode="before")
    @classmethod
    def _fold_keys(cls, value: dict[str, Any]) -> dict[str, Any]:
        return {str(key).strip().lower(): item for key, item in value.items()}


@dataclass(frozen=True, slots=True)
class Issue:
    severity: IssueSeverity
    code: str
    message: str
    field: str | None = None
    row_number: int | None = None
    raw_record: dict[str, str] | None = None


@dataclass(slots=True)
class NormalizedImport:
    records: list[CanonicalRecord] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    total_rows: int = 0
    accepted_rows: int = 0
    rejected_rows: int = 0
    duplicate_records: int = 0
    """Records already present earlier in the same file."""

    def issue_counts(self) -> dict[tuple[IssueSeverity, str], int]:
        counts: dict[tuple[IssueSeverity, str], int] = defaultdict(int)
        for issue in self.issues:
            counts[issue.severity, issue.code] += 1
        return dict(counts)


def normalize(
    table: SourceTable, mapping: ColumnMapping, options: ImportOptions
) -> NormalizedImport:
    """Convert ``table`` to canonical records using ``mapping`` and ``options``."""
    _check_mapping(table, mapping)
    return _Normalizer(table, mapping, options).run()


def _check_mapping(table: SourceTable, mapping: ColumnMapping) -> None:
    missing = [spec.label for spec in FIELDS if spec.required and not mapping.get(spec.name)]
    if missing:
        raise IngestionError(f"Choose a source column for: {', '.join(missing)}.")
    for name, column in mapping.items():
        if name not in FIELD_BY_NAME:
            raise IngestionError(f'"{name}" is not a field OTPulse knows.')
        if column not in table.columns:
            raise IngestionError(f'The file has no column named "{column}".')


class _Normalizer:
    def __init__(self, table: SourceTable, mapping: ColumnMapping, options: ImportOptions) -> None:
        self.table = table
        self.mapping = mapping
        self.options = options
        self.priorities = {**PRIORITY_SYNONYMS, **options.priority_map}
        self.states = {**STATE_SYNONYMS, **options.state_map}
        self.result = NormalizedImport(total_rows=len(table.rows))
        self.state_log = "state" in mapping and "cleared_at" not in mapping
        """Each row is one state change, rather than one alarm with all its times."""
        self.flags = [name for name in FLAGS if name in mapping]
        """The suppression columns of this log. Most logs have none, and then none are read."""
        self.numeric_priority_rows = 0
        self.seen: set[str] = set()
        self.latest_plausible = datetime.now(UTC) + timedelta(days=1)

    def run(self) -> NormalizedImport:
        usable: list[SourceRow] = []
        for row in self.table.rows:
            if row.problem:
                self._reject(row, [("ROW_SHAPE", None, row.problem)])
            else:
                usable.append(row)
        if not usable:
            return self.result

        times = self._parse_times(usable)
        stamps = times["timestamp"]
        present = stamps.dropna()
        newest_first = (
            len(present) > 1
            and present.is_monotonic_decreasing
            and present.iloc[0] > present.iloc[-1]
        )
        order = range(len(usable) - 1, -1, -1) if newest_first else range(len(usable))
        as_datetimes = {name: series.array for name, series in times.items()}
        for sequence, position in enumerate(order):
            moments = {
                name: None if pd.isna(values[position]) else values[position].to_pydatetime()
                for name, values in as_datetimes.items()
            }
            self._convert(usable[position], moments, sequence * 3)

        if self.state_log and "acknowledged_at" in self.mapping:
            self._note(
                "STATE_WITH_ACK_TIME",
                "Every row was read as one state change, and acknowledge times were taken from "
                "the active rows only. If the file has one row per alarm, leave the state column "
                "unmapped.",
                "acknowledged_at",
            )
        if self.numeric_priority_rows:
            self._note(
                "NUMERIC_PRIORITY",
                f"{self.numeric_priority_rows:,} numeric priorities were read as 1 = Critical, "
                "2 = High, 3 = Medium, 4 = Low. Map them explicitly if your system differs.",
                "priority",
            )
        self.result.records.sort(key=lambda record: (record.occurred_at, record.sequence))
        return self.result

    # --- timestamps -----------------------------------------------------------------------

    def _parse_times(self, rows: list[SourceRow]) -> dict[str, pd.Series]:
        parsed: dict[str, pd.Series] = {}
        for name in _TIME_FIELDS:
            column = self.mapping.get(name)
            if column is None:
                continue
            values = pd.Series([row.values.get(column, "") for row in rows], dtype=object)
            times = parse_times(
                values,
                self.options.timezone,
                self.options.date_order,
                self.options.timestamp_format or None,
            )
            parsed[name] = times.utc
            if times.ambiguous_order:
                self._note(
                    "AMBIGUOUS_DATE_ORDER",
                    "Dates such as 03/04/2026 fit both day-first and month-first. They were read "
                    "as day-first. Choose the date order if that is wrong.",
                    name,
                )
            for position in times.repeated_hour:
                self._warn(
                    rows[position], "AMBIGUOUS_LOCAL_TIME", name,
                    "This local time occurs twice because clocks went back. The first was used.",
                )  # fmt: skip
            for position in times.skipped_hour:
                self._warn(
                    rows[position], "SKIPPED_HOUR", name,
                    "This local time does not exist because clocks went forward. The next valid "
                    "time was used.",
                )  # fmt: skip
        return parsed

    def _check_time(
        self, row: SourceRow, name: str, moment: datetime | None
    ) -> tuple[str, str, str] | None:
        """Return a problem, or None when the time is usable or legitimately absent."""
        text = self._text(row, name)
        label = FIELD_BY_NAME[name].label
        if not text:
            return None if name != "timestamp" else ("MISSING_TIMESTAMP", name, "No timestamp.")
        if moment is None:
            return ("INVALID_TIMESTAMP", name, f'{label} "{text[:60]}" is not a valid date-time.')
        if not EARLIEST_PLAUSIBLE <= moment <= self.latest_plausible:
            return (
                "IMPLAUSIBLE_TIMESTAMP",
                name,
                f'{label} "{text[:60]}" is before 1990 or in the future.',
            )
        return None

    # --- rows -----------------------------------------------------------------------------

    def _convert(self, row: SourceRow, moments: dict[str, datetime | None], sequence: int) -> None:
        problems = [
            problem
            for name, moment in moments.items()
            if (problem := self._check_time(row, name, moment)) is not None
        ]
        activated = moments["timestamp"]
        action_problems: list[tuple[str, str | None, str]] = []
        action = self._action(row, action_problems)
        # In a log of state changes, only the activating row can carry later times.
        activating = action is AlarmAction.ACTIVATE
        if not problems and activated is not None and activating:
            for name in ("acknowledged_at", "cleared_at"):
                later = moments.get(name)
                if later is not None and later < activated:
                    label = FIELD_BY_NAME[name].label
                    problems.append(("TIME_ORDER", name, f"{label} is before the alarm time."))

        if not self._text(row, "tag"):
            problems.append(("MISSING_TAG", "tag", "No alarm tag."))
        priority = self._priority(row, problems)
        problems += action_problems
        if problems or priority is None or action is None or activated is None:
            self._reject(row, problems)
            return

        common = self._common_fields(row, priority)
        steps: list[tuple[AlarmAction, datetime]]
        has_later_times = "acknowledged_at" in moments or "cleared_at" in moments
        if has_later_times and activating:
            common["occurrence_at"] = activated
            steps = [(AlarmAction.ACTIVATE, activated)]
            acknowledged, cleared = moments.get("acknowledged_at"), moments.get("cleared_at")
            if acknowledged is not None:
                steps.append((AlarmAction.ACKNOWLEDGE, acknowledged))
            if cleared is not None:
                steps.append((AlarmAction.CLEAR, cleared))
        else:
            steps = [(action, activated)]

        # An activation that starts the next state change must end an open occurrence normally.
        unlinked = {"occurrence_at": None}
        try:
            records = [
                CanonicalRecord(
                    occurred_at=moment,
                    action=step,
                    sequence=sequence + offset,
                    **(common | unlinked if self.state_log and not offset else common),
                )
                for offset, (step, moment) in enumerate(steps)
            ]
        except ValidationError as error:
            self._reject(
                row,
                [
                    ("INVALID_VALUE", str(detail["loc"][0]), f"{detail['msg']}.")
                    for detail in error.errors()
                ],
            )
            return
        self._accept(row, records)

    def _accept(self, row: SourceRow, records: list[CanonicalRecord]) -> None:
        fresh = []
        for record in records:
            fingerprint = record.fingerprint()
            if fingerprint not in self.seen:
                self.seen.add(fingerprint)
                fresh.append(record)
        if not fresh:
            self.result.duplicate_records += 1
            self.result.issues.append(
                Issue(
                    IssueSeverity.DUPLICATE,
                    "DUPLICATE_IN_FILE",
                    "The same record appears earlier in the file.",
                    row_number=row.number,
                    raw_record=row.values,
                )
            )
            return
        if fresh[0].equipment == UNASSIGNED:
            self._warn(
                row, "MISSING_EQUIPMENT", "equipment",
                f"No equipment is given, so the record is filed under {UNASSIGNED}.",
            )  # fmt: skip
        self.result.accepted_rows += 1
        self.result.records.extend(fresh)

    def _common_fields(self, row: SourceRow, priority: Priority) -> dict[str, Any]:
        text = {name: self._text(row, name) for name in self.mapping if name not in _TIME_FIELDS}
        fields: dict[str, Any] = {
            "tag": text["tag"],
            "priority": priority,
            "condition": text.get("condition") or DEFAULT_CONDITION,
            "equipment": text.get("equipment") or UNASSIGNED,
            "area": text.get("area") or UNASSIGNED,
            "row_number": row.number,
        }
        for name in ("equipment_name", "parent_equipment", "message", "unit", "operator",
                     "source_event_id"):  # fmt: skip
            fields[name] = text.get(name)
        fields["equipment_type"] = self._equipment_type(row, text.get("equipment_type", ""))
        for name in _NUMBER_FIELDS:
            fields[name] = self._number(row, name, text.get(name, ""))
        if self.flags:
            said = {name: self._flag(row, name, text[name]) for name in self.flags}
            fields["inhibits"] = Inhibits(**said)
        return fields

    def _priority(
        self, row: SourceRow, problems: list[tuple[str, str | None, str]]
    ) -> Priority | None:
        text = self._text(row, "priority")
        key = text.lower()
        if not key:
            problems.append(("MISSING_PRIORITY", "priority", "No priority."))
            return None
        if key in self.priorities:
            return self.priorities[key]
        if key in NUMERIC_PRIORITIES:
            self.numeric_priority_rows += 1
            return NUMERIC_PRIORITIES[key]
        problems.append(
            (
                "UNSUPPORTED_PRIORITY",
                "priority",
                f'Priority "{text[:60]}" is not recognised. Map it to a priority to accept it.',
            )
        )
        return None

    def _action(
        self, row: SourceRow, problems: list[tuple[str, str | None, str]]
    ) -> AlarmAction | None:
        if "state" not in self.mapping or "cleared_at" in self.mapping:
            return AlarmAction.ACTIVATE
        text = self._text(row, "state")
        action = self.states.get(text.lower())
        if action is None:
            code = "UNSUPPORTED_STATE" if text else "MISSING_STATE"
            detail = f'State "{text[:60]}" is not recognised.' if text else "No state."
            problems.append((code, "state", detail))
        return action

    def _equipment_type(self, row: SourceRow, text: str) -> EquipmentType | None:
        if not text:
            return None
        key = text.strip().upper().replace(" ", "_").replace("-", "_")
        if key in EquipmentType.__members__:
            return EquipmentType[key]
        self._warn(
            row, "UNKNOWN_EQUIPMENT_TYPE", "equipment_type",
            f'Equipment type "{text[:60]}" is not recognised and was read as Other.',
        )  # fmt: skip
        return EquipmentType.OTHER

    def _flag(self, row: SourceRow, name: str, text: str) -> bool | None:
        key = " ".join(text.lower().replace("_", " ").split())
        if key not in FLAG_SYNONYMS:
            self._warn(
                row, "UNKNOWN_FLAG", name,
                f'{FIELD_BY_NAME[name].label} "{text[:60]}" is neither yes nor no and was left '
                "open.",
            )  # fmt: skip
        return FLAG_SYNONYMS.get(key)

    def _number(self, row: SourceRow, name: str, text: str) -> float | None:
        if not text:
            return None
        if _AMBIGUOUS_NUMBER.fullmatch(text):
            self._warn(
                row, "AMBIGUOUS_NUMBER", name,
                f'{FIELD_BY_NAME[name].label} "{text[:60]}" was read with a decimal comma.',
            )  # fmt: skip
        try:
            return float(_plain_number(text))
        except ValueError:
            self._warn(
                row, "NOT_A_NUMBER", name,
                f'{FIELD_BY_NAME[name].label} "{text[:60]}" is not a number and was left empty.',
            )  # fmt: skip
            return None

    # --- helpers --------------------------------------------------------------------------

    def _text(self, row: SourceRow, name: str) -> str:
        column = self.mapping.get(name)
        return row.values.get(column, "").strip() if column else ""

    def _reject(self, row: SourceRow, problems: list[tuple[str, str | None, str]]) -> None:
        self.result.rejected_rows += 1
        for code, name, message in problems:
            self.result.issues.append(
                Issue(IssueSeverity.ERROR, code, message, name, row.number, row.values)
            )

    def _warn(self, row: SourceRow, code: str, name: str, message: str) -> None:
        self.result.issues.append(
            Issue(IssueSeverity.WARNING, code, message, name, row.number, row.values)
        )

    def _note(self, code: str, message: str, name: str) -> None:
        """A warning about the whole file."""
        self.result.issues.append(Issue(IssueSeverity.WARNING, code, message, name))
