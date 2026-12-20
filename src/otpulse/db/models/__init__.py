"""All ORM models. Importing this package registers every table on ``Base.metadata``."""

from otpulse.db.models.alarms import AlarmDefinition, AlarmEvent, AlarmStateTransition
from otpulse.db.models.assets import Area, DataSource, Equipment
from otpulse.db.models.imports import ImportIssue, ImportJob
from otpulse.db.models.intelligence import (
    AnalysisRun,
    DetectionEvidence,
    DetectionResult,
    EventCorrelation,
    EventCorrelationMember,
    ThresholdRule,
)
from otpulse.db.models.system import AuditLog, SystemSetting, User, UserSession

__all__ = [
    "AlarmDefinition",
    "AlarmEvent",
    "AlarmStateTransition",
    "AnalysisRun",
    "Area",
    "AuditLog",
    "DataSource",
    "DetectionEvidence",
    "DetectionResult",
    "Equipment",
    "EventCorrelation",
    "EventCorrelationMember",
    "ImportIssue",
    "ImportJob",
    "SystemSetting",
    "ThresholdRule",
    "User",
    "UserSession",
]
