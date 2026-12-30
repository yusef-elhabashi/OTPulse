"""Everything the dashboard and the reports need about one data source, loaded once.

A snapshot is identified by the source's revision, which changes with every import, live
simulation step and analysis. Two views built from the same snapshot cannot disagree.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from otpulse.analytics.frames import detections_frame, events_frame
from otpulse.analytics.period import Period
from otpulse.db.models import (
    AlarmDefinition,
    AlarmEvent,
    AlarmStateTransition,
    AnalysisRun,
    Area,
    DataSource,
    DetectionResult,
    Equipment,
    EventCorrelation,
    ImportJob,
)
from otpulse.detection.params import DetectionParams
from otpulse.domain.enums import DataOrigin
from otpulse.domain.inhibits import FLAGS
from otpulse.errors import NotFoundError

CORRELATION_COLUMNS = [
    "id", "method", "title", "shared_equipment_id", "shared_area_id", "window_start",
    "window_end", "strength", "strength_parts", "metrics", "explanation", "event_count",
]  # fmt: skip


@dataclass(frozen=True, slots=True)
class Snapshot:
    source_id: int
    name: str
    origin: DataOrigin
    details: dict[str, Any]
    revision: int
    horizon: datetime | None
    """Latest record. Stands in for "now" in every calculation."""
    events: pd.DataFrame
    detections: pd.DataFrame
    correlations: pd.DataFrame
    detection_params: DetectionParams
    """Parameters the stored detections were computed with."""
    analysed_at: datetime | None
    rejected_rows: int = 0
    duplicate_records: int = 0
    anomalies: dict[str, int] = field(default_factory=dict)
    """Stored records that did not fit the activate/acknowledge/clear order, by kind."""

    @property
    def is_empty(self) -> bool:
        return self.events.empty or self.horizon is None

    def full_period(self) -> Period | None:
        """From the first alarm to just after the last record."""
        if self.horizon is None or self.events.empty:
            return None
        first = self.events["activated_at"].iloc[0].to_pydatetime()
        return Period(first, self.horizon + timedelta(seconds=1))


def load_snapshot(session: Session, source_id: int) -> Snapshot:
    source = session.get(DataSource, source_id)
    if source is None:
        raise NotFoundError("That data source no longer exists.")
    run = session.scalar(
        select(AnalysisRun)
        .where(AnalysisRun.data_source_id == source_id)
        .order_by(AnalysisRun.id.desc())
        .limit(1)
    )
    rejected, duplicates = session.execute(
        select(func.sum(ImportJob.rejected_rows), func.sum(ImportJob.duplicate_records)).where(
            ImportJob.data_source_id == source_id
        )
    ).one()
    anomalies = session.execute(
        select(AlarmStateTransition.anomaly, func.count())
        .where(
            AlarmStateTransition.data_source_id == source_id,
            AlarmStateTransition.anomaly.is_not(None),
        )
        .group_by(AlarmStateTransition.anomaly)
    ).all()
    return Snapshot(
        source_id=source.id,
        name=source.name,
        origin=source.origin,
        details=source.details or {},
        revision=source.revision,
        horizon=source.horizon,
        events=_load_events(session, source_id),
        detections=_load_detections(session, source_id),
        correlations=_load_correlations(session, source_id),
        detection_params=(
            DetectionParams.model_validate(run.parameters["detection"])
            if run
            else DetectionParams()
        ),
        analysed_at=run.finished_at if run else None,
        rejected_rows=rejected or 0,
        duplicate_records=duplicates or 0,
        anomalies={kind.value: count for kind, count in anomalies},
    )


def _load_events(session: Session, source_id: int) -> pd.DataFrame:
    rows = session.execute(
        select(
            AlarmEvent.id.label("event_id"),
            AlarmEvent.definition_id,
            AlarmDefinition.tag,
            AlarmDefinition.condition,
            func.coalesce(AlarmEvent.message, AlarmDefinition.description).label("description"),
            AlarmDefinition.equipment_id,
            Equipment.tag.label("equipment"),
            Equipment.equipment_type,
            Equipment.area_id,
            Area.name.label("area"),
            AlarmEvent.priority,
            AlarmEvent.state,
            AlarmEvent.activated_at,
            AlarmEvent.acknowledged_at,
            AlarmEvent.acknowledged_by,
            AlarmEvent.cleared_at,
            *(getattr(AlarmEvent, name) for name in FLAGS),
        )
        .join(AlarmDefinition, AlarmEvent.definition_id == AlarmDefinition.id)
        .join(Equipment, AlarmDefinition.equipment_id == Equipment.id)
        .join(Area, Equipment.area_id == Area.id)
        .where(AlarmEvent.data_source_id == source_id)
    ).mappings()
    frame = events_frame(rows)
    for name in ("priority", "state", "equipment_type"):
        frame[name] = frame[name].map(str)
    return frame


def _load_detections(session: Session, source_id: int) -> pd.DataFrame:
    columns = [
        getattr(DetectionResult, name)
        for name in (
            "id", "algorithm", "severity", "subject", "definition_id", "equipment_id", "area_id",
            "window_start", "window_end", "triggered_at", "detected_at", "ongoing", "event_count",
            "thresholds", "metrics", "explanation",
        )
    ]  # fmt: skip
    rows = session.execute(
        select(*columns)
        .where(DetectionResult.data_source_id == source_id)
        .order_by(DetectionResult.window_start.desc(), DetectionResult.id)
    ).mappings()
    frame = detections_frame(rows)
    for name in ("algorithm", "severity"):
        frame[name] = frame[name].map(str)
    return frame


def _load_correlations(session: Session, source_id: int) -> pd.DataFrame:
    """Candidates in the order of their rank, then the other methods, strongest first."""
    rows = session.execute(
        select(*(getattr(EventCorrelation, name) for name in CORRELATION_COLUMNS))
        .where(EventCorrelation.data_source_id == source_id)
        .order_by(EventCorrelation.strength.desc(), EventCorrelation.window_start.desc())
    ).mappings()
    frame = pd.DataFrame.from_records([dict(row) for row in rows]).reindex(
        columns=CORRELATION_COLUMNS
    )
    for name in ("window_start", "window_end"):
        frame[name] = pd.to_datetime(frame[name], utc=True).astype("datetime64[us, UTC]")
    frame["method"] = frame["method"].map(str)
    ranks = [metrics.get("rank") for metrics in frame["metrics"]]
    frame["rank"] = pd.array(ranks, dtype="Int64")
    return frame.sort_values("rank", kind="stable", na_position="last", ignore_index=True)
