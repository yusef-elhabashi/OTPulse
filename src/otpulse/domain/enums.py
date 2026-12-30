"""Vocabulary shared by every layer. Values are stored in the database: do not rename them."""

from __future__ import annotations

from enum import StrEnum


class DataOrigin(StrEnum):
    """Where a data source's records came from. Shown wherever its data is shown."""

    IMPORTED = "IMPORTED"
    SIMULATED = "SIMULATED"
    OPCUA = "OPCUA"

    @property
    def label(self) -> str:
        return {"IMPORTED": "Imported data", "SIMULATED": "Simulated data", "OPCUA": "OPC UA"}[self]


class Priority(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"

    @property
    def label(self) -> str:
        return self.value.title()

    @property
    def rank(self) -> int:
        """1 is the most urgent."""
        return list(Priority).index(self) + 1


class AlarmAction(StrEnum):
    """What one log record says happened to an alarm."""

    ACTIVATE = "ACTIVATE"
    ACKNOWLEDGE = "ACKNOWLEDGE"
    CLEAR = "CLEAR"


class AlarmState(StrEnum):
    """State of one alarm event (one occurrence), or NORMAL before it exists."""

    NORMAL = "NORMAL"
    ACTIVE_UNACK = "ACTIVE_UNACK"
    ACTIVE_ACK = "ACTIVE_ACK"
    CLEARED_UNACK = "CLEARED_UNACK"
    CLEARED_ACK = "CLEARED_ACK"
    ENDED_UNKNOWN = "ENDED_UNKNOWN"

    @property
    def label(self) -> str:
        return {
            "NORMAL": "Normal",
            "ACTIVE_UNACK": "Active, unacknowledged",
            "ACTIVE_ACK": "Active, acknowledged",
            "CLEARED_UNACK": "Cleared, unacknowledged",
            "CLEARED_ACK": "Cleared, acknowledged",
            "ENDED_UNKNOWN": "Ended, clear not recorded",
        }[self]

    @property
    def short_label(self) -> str:
        """For narrow table columns."""
        return {
            "NORMAL": "Normal",
            "ACTIVE_UNACK": "Active, unack",
            "ACTIVE_ACK": "Active, ack",
            "CLEARED_UNACK": "Cleared, unack",
            "CLEARED_ACK": "Cleared, ack",
            "ENDED_UNKNOWN": "Ended, no clear",
        }[self]

    @property
    def is_active(self) -> bool:
        return self in (AlarmState.ACTIVE_UNACK, AlarmState.ACTIVE_ACK)


class TransitionAnomaly(StrEnum):
    """Why a stored record did not fit the expected activate/acknowledge/clear order."""

    ORPHAN_ACK = "ORPHAN_ACK"
    ORPHAN_CLEAR = "ORPHAN_CLEAR"
    REDUNDANT_ACK = "REDUNDANT_ACK"
    REDUNDANT_CLEAR = "REDUNDANT_CLEAR"
    MISSING_CLEAR = "MISSING_CLEAR"

    @property
    def label(self) -> str:
        return {
            "ORPHAN_ACK": "Acknowledged, but no activation is recorded",
            "ORPHAN_CLEAR": "Cleared, but no activation is recorded",
            "REDUNDANT_ACK": "Acknowledged again",
            "REDUNDANT_CLEAR": "Cleared again",
            "MISSING_CLEAR": "Activated again without a recorded clear",
        }[self]


class EquipmentType(StrEnum):
    PUMP = "PUMP"
    MOTOR = "MOTOR"
    TANK = "TANK"
    VALVE = "VALVE"
    FLOW_SENSOR = "FLOW_SENSOR"
    PRESSURE_SENSOR = "PRESSURE_SENSOR"
    TEMPERATURE_SENSOR = "TEMPERATURE_SENSOR"
    LEVEL_SENSOR = "LEVEL_SENSOR"
    OTHER = "OTHER"

    @property
    def label(self) -> str:
        return self.value.replace("_", " ").capitalize()


class ImportKind(StrEnum):
    FILE = "FILE"
    SIMULATION = "SIMULATION"
    OPCUA = "OPCUA"


class ImportStatus(StrEnum):
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_ISSUES = "COMPLETED_WITH_ISSUES"
    FAILED = "FAILED"


class IssueSeverity(StrEnum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    DUPLICATE = "DUPLICATE"


class DetectionAlgorithm(StrEnum):
    ALARM_FLOOD = "ALARM_FLOOD"
    CHATTERING = "CHATTERING"
    STANDING = "STANDING"
    REPEATED = "REPEATED"
    BURST = "BURST"
    THRESHOLD = "THRESHOLD"

    @property
    def label(self) -> str:
        return {
            "ALARM_FLOOD": "Alarm flood",
            "CHATTERING": "Chattering alarm",
            "STANDING": "Standing alarm",
            "REPEATED": "Repeated alarm",
            "BURST": "Alarm burst",
            "THRESHOLD": "Threshold rule",
        }[self]


class StandingClass(StrEnum):
    """Why a standing alarm may be standing, as far as the log says."""

    OPERATIONAL = "OPERATIONAL"
    MAINTENANCE = "MAINTENANCE"
    UNKNOWN = "UNKNOWN"

    @property
    def label(self) -> str:
        return {
            "OPERATIONAL": "Operational",
            "MAINTENANCE": "Maintenance or suppressed",
            "UNKNOWN": "Unknown",
        }[self]


class ThresholdMetric(StrEnum):
    """What a user-defined threshold rule measures."""

    ALARM_COUNT = "ALARM_COUNT"
    CONCURRENT_ACTIVE = "CONCURRENT_ACTIVE"
    ALARM_DURATION = "ALARM_DURATION"
    ACK_TIME = "ACK_TIME"

    @property
    def label(self) -> str:
        return {
            "ALARM_COUNT": "Alarms within a time window",
            "CONCURRENT_ACTIVE": "Alarms active at the same time",
            "ALARM_DURATION": "Alarm duration (minutes)",
            "ACK_TIME": "Acknowledgement time (minutes)",
        }[self]


class CorrelationMethod(StrEnum):
    TIME = "TIME"
    EQUIPMENT = "EQUIPMENT"
    AREA = "AREA"
    SEQUENCE = "SEQUENCE"
    CAUSAL_CANDIDATE = "CAUSAL_CANDIDATE"

    @property
    def label(self) -> str:
        return {
            "TIME": "Time proximity",
            "EQUIPMENT": "Shared equipment",
            "AREA": "Shared area",
            "SEQUENCE": "Recurring sequence",
            "CAUSAL_CANDIDATE": "Potential root cause candidate",
        }[self]


class Role(StrEnum):
    ADMINISTRATOR = "ADMINISTRATOR"
    ENGINEER = "ENGINEER"
    VIEWER = "VIEWER"

    @property
    def label(self) -> str:
        return self.value.title()
