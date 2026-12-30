"""Event and detection tables as DataFrames with fixed columns, also when empty."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

from otpulse.analytics.period import Period
from otpulse.domain.inhibits import FLAGS

SOURCE_COLUMNS = [
    "event_id", "definition_id", "tag", "condition", "description", "equipment_id", "equipment",
    "equipment_type", "area_id", "area", "priority", "state", "activated_at", "acknowledged_at",
    "acknowledged_by", "cleared_at", *FLAGS,
]  # fmt: skip
EVENT_COLUMNS = [*SOURCE_COLUMNS, "alarm", "duration_s", "ack_s"]
DETECTION_COLUMNS = [
    "id", "algorithm", "severity", "subject", "definition_id", "equipment_id", "area_id",
    "window_start", "window_end", "triggered_at", "detected_at", "ongoing", "event_count",
    "thresholds", "metrics", "explanation",
]  # fmt: skip
_TIME = "datetime64[us, UTC]"


def events_frame(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    """Build the event table and derive the alarm name, duration and acknowledgement time."""
    frame = _table(rows, SOURCE_COLUMNS, ("activated_at", "acknowledged_at", "cleared_at"))
    plain = frame["condition"] == "ALARM"
    full_name = frame["tag"].astype(str) + " " + frame["condition"].astype(str)
    frame["alarm"] = frame["tag"].where(plain, full_name)
    frame["duration_s"] = (frame["cleared_at"] - frame["activated_at"]).dt.total_seconds()
    frame["ack_s"] = (frame["acknowledged_at"] - frame["activated_at"]).dt.total_seconds()
    return frame.sort_values(["activated_at", "event_id"], ignore_index=True)


def detections_frame(rows: Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    return _table(
        rows, DETECTION_COLUMNS, ("window_start", "window_end", "triggered_at", "detected_at")
    )


def _table(
    rows: Iterable[Mapping[str, Any]], columns: list[str], times: tuple[str, ...]
) -> pd.DataFrame:
    frame = pd.DataFrame.from_records([dict(row) for row in rows]).reindex(columns=columns)
    for name in times:
        frame[name] = pd.to_datetime(frame[name], utc=True).astype(_TIME)
    return frame


def activated_in(events: pd.DataFrame, period: Period) -> pd.DataFrame:
    """Alarm events that activated within the period."""
    times = events["activated_at"]
    return events[(times >= period.start) & (times < period.end)]


def overlapping(detections: pd.DataFrame, period: Period) -> pd.DataFrame:
    """Detections whose window touches the period."""
    return detections[
        (detections["window_start"] < period.end) & (detections["window_end"] >= period.start)
    ]
