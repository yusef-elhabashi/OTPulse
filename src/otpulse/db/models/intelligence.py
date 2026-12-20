"""Analysis runs, detections, correlations and user-defined threshold rules."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from otpulse.db.base import Base, utc_now
from otpulse.db.types import enum_column
from otpulse.domain.enums import (
    CorrelationMethod,
    DetectionAlgorithm,
    Priority,
    ThresholdMetric,
)


class AnalysisRun(Base):
    """One execution of all detectors and correlation methods, with the parameters used."""

    __tablename__ = "analysis_runs"
    __table_args__ = (Index("ix_analysis_runs_data_source_id", "data_source_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"))
    started_at: Mapped[datetime] = mapped_column(default=utc_now)
    finished_at: Mapped[datetime | None]
    horizon: Mapped[datetime | None]
    parameters: Mapped[dict[str, Any]]
    event_count: Mapped[int] = mapped_column(default=0)
    detection_count: Mapped[int] = mapped_column(default=0)
    correlation_count: Mapped[int] = mapped_column(default=0)
    username: Mapped[str | None] = mapped_column(String(64))


class DetectionResult(Base):
    __tablename__ = "detection_results"
    __table_args__ = (
        UniqueConstraint("data_source_id", "fingerprint"),
        Index("ix_detection_results_lookup", "data_source_id", "algorithm", "window_start"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"))
    run_id: Mapped[int] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    fingerprint: Mapped[str] = mapped_column(String(64))
    """Algorithm, subject and start time; keeps ids stable when the analysis is repeated."""
    algorithm: Mapped[DetectionAlgorithm] = mapped_column(
        enum_column(DetectionAlgorithm, "algorithm")
    )
    severity: Mapped[Priority] = mapped_column(enum_column(Priority, "severity"))
    subject: Mapped[str] = mapped_column(String(300))
    definition_id: Mapped[int | None] = mapped_column(
        ForeignKey("alarm_definitions.id", ondelete="CASCADE")
    )
    equipment_id: Mapped[int | None] = mapped_column(ForeignKey("equipment.id", ondelete="CASCADE"))
    area_id: Mapped[int | None] = mapped_column(ForeignKey("areas.id", ondelete="CASCADE"))
    window_start: Mapped[datetime]
    window_end: Mapped[datetime]
    triggered_at: Mapped[datetime]
    """When, in the data, the criterion was first met."""
    detected_at: Mapped[datetime] = mapped_column(default=utc_now)
    """When OTPulse computed the result."""
    ongoing: Mapped[bool] = mapped_column(default=False)
    """The criterion still held at the end of the available data."""
    thresholds: Mapped[dict[str, Any]]
    metrics: Mapped[dict[str, Any]]
    explanation: Mapped[str] = mapped_column(Text)
    event_count: Mapped[int]

    evidence: Mapped[list[DetectionEvidence]] = relationship(
        back_populates="detection", passive_deletes=True, order_by="DetectionEvidence.position"
    )


class DetectionEvidence(Base):
    """One alarm event that supports a detection, and why."""

    __tablename__ = "detection_evidence"
    __table_args__ = (
        Index("ix_detection_evidence_detection_id", "detection_id", "position"),
        Index("ix_detection_evidence_event_id", "event_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    detection_id: Mapped[int] = mapped_column(
        ForeignKey("detection_results.id", ondelete="CASCADE")
    )
    event_id: Mapped[int] = mapped_column(ForeignKey("alarm_events.id", ondelete="CASCADE"))
    position: Mapped[int]
    occurred_at: Mapped[datetime]
    note: Mapped[str] = mapped_column(Text)

    detection: Mapped[DetectionResult] = relationship(back_populates="evidence")


class EventCorrelation(Base):
    __tablename__ = "event_correlations"
    __table_args__ = (
        UniqueConstraint("data_source_id", "fingerprint"),
        Index("ix_event_correlations_lookup", "data_source_id", "method", "window_start"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"))
    run_id: Mapped[int] = mapped_column(ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    fingerprint: Mapped[str] = mapped_column(String(64))
    method: Mapped[CorrelationMethod] = mapped_column(enum_column(CorrelationMethod, "method"))
    title: Mapped[str] = mapped_column(String(400))
    shared_equipment_id: Mapped[int | None] = mapped_column(
        ForeignKey("equipment.id", ondelete="CASCADE")
    )
    shared_area_id: Mapped[int | None] = mapped_column(ForeignKey("areas.id", ondelete="CASCADE"))
    window_start: Mapped[datetime]
    window_end: Mapped[datetime]
    strength: Mapped[float]
    strength_parts: Mapped[dict[str, Any]]
    parameters: Mapped[dict[str, Any]]
    metrics: Mapped[dict[str, Any]]
    explanation: Mapped[str] = mapped_column(Text)
    event_count: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    members: Mapped[list[EventCorrelationMember]] = relationship(
        back_populates="correlation",
        passive_deletes=True,
        order_by="EventCorrelationMember.position",
    )


class EventCorrelationMember(Base):
    __tablename__ = "event_correlation_members"
    __table_args__ = (
        Index("ix_event_correlation_members_correlation_id", "correlation_id", "position"),
        Index("ix_event_correlation_members_event_id", "event_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    correlation_id: Mapped[int] = mapped_column(
        ForeignKey("event_correlations.id", ondelete="CASCADE")
    )
    event_id: Mapped[int] = mapped_column(ForeignKey("alarm_events.id", ondelete="CASCADE"))
    position: Mapped[int]
    group_index: Mapped[int] = mapped_column(default=0)
    """Occurrence of a recurring sequence this event belongs to."""
    offset_seconds: Mapped[float]
    """Time since the first event of its group."""
    role: Mapped[str] = mapped_column(String(48))

    correlation: Mapped[EventCorrelation] = relationship(back_populates="members")


class ThresholdRule(Base):
    """A user-defined detection rule. Empty filters match everything."""

    __tablename__ = "threshold_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    metric: Mapped[ThresholdMetric] = mapped_column(enum_column(ThresholdMetric, "metric"))
    threshold: Mapped[float]
    window_minutes: Mapped[float | None]
    priority: Mapped[Priority | None] = mapped_column(enum_column(Priority, "priority"))
    area: Mapped[str | None] = mapped_column(String(120))
    equipment: Mapped[str | None] = mapped_column(String(128))
    tag_contains: Mapped[str | None] = mapped_column(String(128))
    severity: Mapped[Priority] = mapped_column(enum_column(Priority, "severity"))
    enabled: Mapped[bool] = mapped_column(default=True)
