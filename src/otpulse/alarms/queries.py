"""Filter alarm events and look up one event with its history and evidence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from otpulse.analytics.frames import activated_in
from otpulse.analytics.period import Period
from otpulse.db.models import (
    AlarmDefinition,
    AlarmEvent,
    AlarmStateTransition,
    DetectionEvidence,
    DetectionResult,
    Equipment,
    EventCorrelation,
    EventCorrelationMember,
    ImportJob,
)
from otpulse.domain.enums import AlarmAction, AlarmState, Priority, TransitionAnomaly
from otpulse.errors import NotFoundError


@dataclass(frozen=True, slots=True)
class AlarmFilter:
    """Empty fields match everything."""

    search: str = ""
    priorities: tuple[Priority, ...] = ()
    states: tuple[AlarmState, ...] = ()
    equipment: tuple[str, ...] = ()
    areas: tuple[str, ...] = ()


def filter_alarms(events: pd.DataFrame, period: Period, wanted: AlarmFilter) -> pd.DataFrame:
    """Events of the period that match, newest first."""
    chosen = activated_in(events, period)
    for column, values in (
        ("priority", [item.value for item in wanted.priorities]),
        ("state", [item.value for item in wanted.states]),
        ("equipment", list(wanted.equipment)),
        ("area", list(wanted.areas)),
    ):
        if values:
            chosen = chosen[chosen[column].isin(values)]
    for word in wanted.search.lower().split():
        hit = pd.Series(False, index=chosen.index)
        for column in ("alarm", "equipment", "description"):
            text = chosen[column].fillna("").astype(str).str.lower()
            hit |= text.str.contains(word, regex=False)
        chosen = chosen[hit]
    return chosen.sort_values("activated_at", ascending=False)


@dataclass(frozen=True, slots=True)
class TransitionView:
    occurred_at: datetime
    action: AlarmAction
    from_state: AlarmState | None
    to_state: AlarmState | None
    anomaly: TransitionAnomaly | None
    operator: str | None
    value: float | None
    import_job_id: int
    file_name: str | None


@dataclass(frozen=True, slots=True)
class AlarmDetail:
    event: AlarmEvent
    transitions: list[TransitionView]
    detections: list[DetectionResult] = field(default_factory=list)
    correlations: list[EventCorrelation] = field(default_factory=list)


def get_alarm(session: Session, event_id: int) -> AlarmDetail:
    """One alarm event, every record behind it, and the results that cite it."""
    event = session.scalar(
        select(AlarmEvent)
        .where(AlarmEvent.id == event_id)
        .options(
            joinedload(AlarmEvent.definition)
            .joinedload(AlarmDefinition.equipment)
            .joinedload(Equipment.area)
        )
    )
    if event is None:
        raise NotFoundError(f"Alarm event {event_id} does not exist.")
    rows = session.execute(
        select(
            AlarmStateTransition.occurred_at,
            AlarmStateTransition.action,
            AlarmStateTransition.from_state,
            AlarmStateTransition.to_state,
            AlarmStateTransition.anomaly,
            AlarmStateTransition.operator,
            AlarmStateTransition.value,
            AlarmStateTransition.import_job_id,
            ImportJob.file_name,
        )
        .join(ImportJob, AlarmStateTransition.import_job_id == ImportJob.id)
        .where(AlarmStateTransition.event_id == event_id)
        .order_by(
            AlarmStateTransition.occurred_at,
            AlarmStateTransition.import_job_id,
            AlarmStateTransition.sequence,
        )
    )
    detections = session.scalars(
        select(DetectionResult)
        .where(
            DetectionResult.id.in_(
                select(DetectionEvidence.detection_id).where(DetectionEvidence.event_id == event_id)
            )
        )
        .order_by(DetectionResult.window_start)
    )
    correlations = session.scalars(
        select(EventCorrelation)
        .where(
            EventCorrelation.id.in_(
                select(EventCorrelationMember.correlation_id).where(
                    EventCorrelationMember.event_id == event_id
                )
            )
        )
        .order_by(EventCorrelation.strength.desc())
    )
    return AlarmDetail(
        event, [TransitionView(*row) for row in rows], list(detections), list(correlations)
    )
