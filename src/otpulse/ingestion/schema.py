"""Canonical import fields, the column names they are recognised by, and value synonyms."""

from __future__ import annotations

from dataclasses import dataclass

from otpulse.domain.enums import AlarmAction, Priority


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """One field a source column can be mapped to."""

    name: str
    label: str
    help: str
    synonyms: tuple[str, ...]
    required: bool = False


FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec(
        "timestamp", "Timestamp", "When the record was logged, or when the alarm activated.",
        ("timestamp", "time", "datetime", "date time", "event time", "alarm time", "time stamp",
         "occurred at", "activated at", "active time", "start time", "on time", "eventtime"),
        required=True,
    ),
    FieldSpec(
        "tag", "Alarm tag", "Identifier of the alarm point, such as P-101.VIB.",
        ("tag", "tag name", "tagname", "alarm tag", "point", "point name", "alarm name", "name",
         "source name", "item", "alarm id"),
        required=True,
    ),
    FieldSpec(
        "priority", "Priority", "Mapped to Critical, High, Medium or Low.",
        ("priority", "pri", "severity", "alarm priority", "alarm severity", "level"),
        required=True,
    ),
    FieldSpec(
        "state", "State", "Active, acknowledged or cleared. Without it every row is an activation.",
        ("state", "alarm state", "status", "event type", "event", "transition", "action",
         "event state"),
    ),
    FieldSpec(
        "condition", "Condition", "Which alarm on the tag: HIHI, LOW, FAULT.",
        ("condition", "alarm type", "type", "alarm condition", "subcondition", "condition name",
         "limit type"),
    ),
    FieldSpec(
        "equipment", "Equipment", "Asset the alarm belongs to.",
        ("equipment", "equipment id", "equipment tag", "asset", "asset id", "device", "machine",
         "unit id"),
    ),
    FieldSpec(
        "equipment_name", "Equipment name", "Readable asset name.",
        ("equipment name", "asset name", "device name"),
    ),
    FieldSpec(
        "equipment_type", "Equipment type", "Pump, motor, tank, valve or sensor type.",
        ("equipment type", "asset type", "device type"),
    ),
    FieldSpec(
        "parent_equipment", "Parent equipment", "Asset this one is part of.",
        ("parent equipment", "parent", "parent asset"),
    ),
    FieldSpec(
        "area", "Area", "Plant area or process unit.",
        ("area", "plant area", "unit area", "zone", "location", "alarm area", "group",
         "alarm group", "unit", "plant unit"),
    ),
    FieldSpec(
        "message", "Description", "Alarm text.",
        ("message", "description", "msg", "alarm text", "text", "comment", "alarm message",
         "alarm description"),
    ),
    FieldSpec(
        "acknowledged_at", "Acknowledged at", "For logs with one row per alarm.",
        ("acknowledged at", "ack time", "acknowledge time", "acknowledged time", "time ack"),
    ),
    FieldSpec(
        "cleared_at", "Cleared at", "For logs with one row per alarm.",
        ("cleared at", "clear time", "rtn time", "return time", "end time", "off time",
         "normal time", "cleared time"),
    ),
    FieldSpec("value", "Value", "Process value at the time.",
              ("value", "process value", "pv", "alarm value", "current value")),
    FieldSpec("setpoint", "Alarm limit", "Configured limit.",
              ("setpoint", "limit", "alarm limit", "check value", "threshold")),
    FieldSpec("unit", "Engineering unit", "bar, °C, m³/h.",
              ("engineering unit", "units", "eu", "uom", "eng unit")),
    FieldSpec("operator", "Operator", "Who acknowledged the alarm.",
              ("operator", "user", "acknowledged by", "ack by", "operator name", "username")),
    FieldSpec("source_event_id", "Source event ID", "The exporting system's own record ID.",
              ("event id", "id", "record id", "source event id", "sequence number")),
    FieldSpec(
        "suppressed", "Suppressed", "Yes or no: suppressed or shelved at the time.",
        ("suppressed", "is suppressed", "alarm suppressed", "suppression", "suppression state",
         "shelved", "is shelved", "alarm shelved"),
    ),
    FieldSpec(
        "bypassed", "Bypassed", "Yes or no: bypassed or inhibited at the time.",
        ("bypassed", "is bypassed", "bypass", "in bypass", "bypass active", "inhibited",
         "is inhibited", "alarm inhibited", "inhibit"),
    ),
    FieldSpec(
        "maintenance", "Maintenance", "Yes or no: the equipment was under maintenance.",
        ("maintenance", "in maintenance", "under maintenance", "maintenance mode",
         "maintenance active", "maint"),
    ),
    FieldSpec(
        "out_of_service", "Out of service", "Yes or no: taken out of service.",
        ("out of service", "is out of service", "oos", "not in service"),
    ),
)  # fmt: skip

FIELD_BY_NAME = {spec.name: spec for spec in FIELDS}

PRIORITY_SYNONYMS: dict[str, Priority] = {
    "critical": Priority.CRITICAL,
    "crit": Priority.CRITICAL,
    "emergency": Priority.CRITICAL,
    "urgent": Priority.CRITICAL,
    "high": Priority.HIGH,
    "h": Priority.HIGH,
    "major": Priority.HIGH,
    "medium": Priority.MEDIUM,
    "med": Priority.MEDIUM,
    "m": Priority.MEDIUM,
    "moderate": Priority.MEDIUM,
    "low": Priority.LOW,
    "l": Priority.LOW,
    "minor": Priority.LOW,
}
"""Accepted without comment. Anything else must be mapped by the person importing."""

NUMERIC_PRIORITIES: dict[str, Priority] = {
    "1": Priority.CRITICAL,
    "2": Priority.HIGH,
    "3": Priority.MEDIUM,
    "4": Priority.LOW,
}
"""A common convention, not a universal one, so using it raises a visible warning."""

FLAG_SYNONYMS: dict[str, bool | None] = {
    **dict.fromkeys(
        (
            "yes",
            "y",
            "true",
            "t",
            "1",
            "x",
            "on",
            "active",
            "suppressed",
            "shelved",
            "bypassed",
            "bypass",
            "inhibited",
            "maintenance",
            "in maintenance",
            "under maintenance",
            "out of service",
            "oos",
        ),
        True,
    ),
    **dict.fromkeys(
        (
            "no",
            "n",
            "false",
            "f",
            "0",
            "off",
            "inactive",
            "normal",
            "in service",
            "not suppressed",
            "unsuppressed",
            "not shelved",
            "unshelved",
            "not bypassed",
            "not inhibited",
            "not in maintenance",
        ),
        False,
    ),
    **dict.fromkeys(("", "-", "n/a", "na", "null", "none", "unknown"), None),
}
"""Values of the suppression, bypass, maintenance and out-of-service columns."""

STATE_SYNONYMS: dict[str, AlarmAction] = {
    **dict.fromkeys(
        ("active", "activate", "activated", "act", "alarm", "alm", "unack_alm", "in", "on",
         "raised", "raise", "set", "incoming", "came in", "active_unack"),
        AlarmAction.ACTIVATE,
    ),
    **dict.fromkeys(
        ("acknowledged", "acknowledge", "ack", "acked", "ack_alm", "active_ack"),
        AlarmAction.ACKNOWLEDGE,
    ),
    **dict.fromkeys(
        ("cleared", "clear", "clr", "rtn", "return", "returned", "return to normal", "normal",
         "inactive", "off", "out", "reset", "outgoing", "went out", "unack_rtn", "ok",
         "cleared_unack"),
        AlarmAction.CLEAR,
    ),
}  # fmt: skip
