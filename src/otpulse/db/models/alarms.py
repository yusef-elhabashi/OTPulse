"""Alarm definitions, alarm events (occurrences) and their state transitions."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from otpulse.db.base import Base
from otpulse.db.models.assets import Equipment
from otpulse.db.types import enum_column
from otpulse.domain.enums import AlarmAction, AlarmState, Priority, TransitionAnomaly


class AlarmDefinition(Base):
    """A configured alarm: one condition on one tag. It exists whether or not it ever activates."""

    __tablename__ = "alarm_definitions"
    __table_args__ = (
        UniqueConstraint("data_source_id", "tag", "condition"),
        Index("ix_alarm_definitions_equipment_id", "equipment_id"),
        Index("ix_alarm_definitions_tag", "tag"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"))
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id", ondelete="RESTRICT"))
    tag: Mapped[str] = mapped_column(String(128))
    condition: Mapped[str] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[Priority] = mapped_column(enum_column(Priority, "priority"))
    setpoint: Mapped[float | None]
    unit: Mapped[str | None] = mapped_column(String(32))

    equipment: Mapped[Equipment] = relationship()


class AlarmEvent(Base):
    """One occurrence of an alarm, from its activation until it clears."""

    __tablename__ = "alarm_events"
    __table_args__ = (
        UniqueConstraint("data_source_id", "activation_key"),
        Index("ix_alarm_events_source_activated", "data_source_id", "activated_at"),
        Index("ix_alarm_events_definition_activated", "definition_id", "activated_at"),
        Index("ix_alarm_events_priority_activated", "priority", "activated_at"),
        Index("ix_alarm_events_state", "state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"))
    definition_id: Mapped[int] = mapped_column(
        ForeignKey("alarm_definitions.id", ondelete="CASCADE")
    )
    activation_key: Mapped[str] = mapped_column(String(64))
    """Fingerprint of the activating record; keeps event ids stable when history is rebuilt."""
    priority: Mapped[Priority] = mapped_column(enum_column(Priority, "priority"))
    state: Mapped[AlarmState] = mapped_column(enum_column(AlarmState, "state"))
    activated_at: Mapped[datetime]
    acknowledged_at: Mapped[datetime | None]
    cleared_at: Mapped[datetime | None]
    acknowledged_by: Mapped[str | None] = mapped_column(String(120))
    message: Mapped[str | None] = mapped_column(Text)
    value: Mapped[float | None]
    suppressed: Mapped[bool | None]
    """This and the next three are None when the log does not say."""
    bypassed: Mapped[bool | None]
    maintenance: Mapped[bool | None]
    out_of_service: Mapped[bool | None]

    definition: Mapped[AlarmDefinition] = relationship()


class AlarmStateTransition(Base):
    """One accepted log record. Alarm events are derived from these rows and can be rebuilt."""

    __tablename__ = "alarm_state_transitions"
    __table_args__ = (
        UniqueConstraint("data_source_id", "fingerprint"),
        Index("ix_alarm_state_transitions_definition_time", "definition_id", "occurred_at"),
        Index("ix_alarm_state_transitions_source_time", "data_source_id", "occurred_at"),
        Index("ix_alarm_state_transitions_event_id", "event_id"),
        Index("ix_alarm_state_transitions_import_job_id", "import_job_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"))
    definition_id: Mapped[int] = mapped_column(
        ForeignKey("alarm_definitions.id", ondelete="CASCADE")
    )
    event_id: Mapped[int | None] = mapped_column(ForeignKey("alarm_events.id", ondelete="SET NULL"))
    import_job_id: Mapped[int] = mapped_column(ForeignKey("import_jobs.id", ondelete="CASCADE"))
    action: Mapped[AlarmAction] = mapped_column(enum_column(AlarmAction, "action"))
    from_state: Mapped[AlarmState | None] = mapped_column(enum_column(AlarmState, "from_state"))
    to_state: Mapped[AlarmState | None] = mapped_column(enum_column(AlarmState, "to_state"))
    anomaly: Mapped[TransitionAnomaly | None] = mapped_column(
        enum_column(TransitionAnomaly, "anomaly")
    )
    occurred_at: Mapped[datetime]
    occurrence_at: Mapped[datetime | None]
    """Activation time of the occurrence this record belongs to, when the source states it."""
    sequence: Mapped[int]
    """Order within the import, to break ties between equal timestamps."""
    priority: Mapped[Priority] = mapped_column(enum_column(Priority, "priority"))
    value: Mapped[float | None]
    operator: Mapped[str | None] = mapped_column(String(120))
    message: Mapped[str | None] = mapped_column(Text)
    source_event_id: Mapped[str | None] = mapped_column(String(128))
    suppressed: Mapped[bool | None]
    """This and the next three are None when the log does not say."""
    bypassed: Mapped[bool | None]
    maintenance: Mapped[bool | None]
    out_of_service: Mapped[bool | None]
    fingerprint: Mapped[str] = mapped_column(String(64))
