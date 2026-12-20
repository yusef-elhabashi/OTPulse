"""Alarm activity over time."""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum

import numpy as np
import pandas as pd

from otpulse.analytics.frames import activated_in
from otpulse.analytics.kpis import KPI_LABELS, compute_kpis
from otpulse.analytics.period import Period
from otpulse.domain.enums import Priority

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class Bucket(StrEnum):
    TEN_MINUTES = "10min"
    HOUR = "hour"
    DAY = "day"
    WEEK = "week"

    @property
    def label(self) -> str:
        return "10 minutes" if self is Bucket.TEN_MINUTES else self.value.capitalize()

    @classmethod
    def suggest(cls, length: timedelta) -> Bucket:
        """A size that gives a readable number of points for a period of this length."""
        if length <= timedelta(hours=12):
            return cls.TEN_MINUTES
        if length <= timedelta(days=10):
            return cls.HOUR
        if length <= timedelta(days=120):
            return cls.DAY
        return cls.WEEK


def rate_series(
    events: pd.DataFrame, period: Period, horizon: datetime, bucket: Bucket, timezone: str
) -> pd.DataFrame:
    """Alarms per bucket, including empty buckets, over the part of the period with data.

    Days and weeks follow local midnight, so a day can have 23 or 25 hours. ``per_hour``
    divides by the time the data covers in that bucket; ``partial`` marks buckets it does not
    cover completely.
    """
    columns = ["start", "alarms", "per_hour", "partial", *(item.value for item in Priority)]
    covered = None if events.empty else period.covered(events["activated_at"].iloc[0], horizon)
    if covered is None:
        return pd.DataFrame(columns=columns)

    local_edges = _edges(covered, bucket, timezone)
    edges = local_edges.tz_convert("UTC").as_unit("us")
    starts, ends = edges[:-1], edges[1:]
    from_ = starts.where(starts > covered.start, covered.start)
    to = ends.where(ends < covered.end, covered.end)
    hours = (to - from_).total_seconds().to_numpy() / 3600

    inside = activated_in(events, period)
    stamps = inside["activated_at"].dt.as_unit("us").astype("int64").to_numpy()
    position = np.searchsorted(edges.asi8, stamps, side="right") - 1
    size = len(starts)

    def count(chosen: np.ndarray) -> np.ndarray:
        return np.bincount(np.minimum(position[chosen], size - 1), minlength=size)

    alarms = count(np.ones(len(inside), dtype=bool))
    frame = pd.DataFrame(
        {
            "start": local_edges[:-1],
            "alarms": alarms,
            "per_hour": np.round(alarms / np.maximum(hours, 1e-9), 3),
            "partial": (from_ > starts) | (to < ends),
        }
    )
    for item in Priority:
        frame[item.value] = count((inside["priority"] == item.value).to_numpy())
    return frame[columns]


def _edges(covered: Period, bucket: Bucket, timezone: str) -> pd.DatetimeIndex:
    """Local bucket boundaries from before the start of the covered time to its end."""
    begin = pd.Timestamp(covered.start).tz_convert(timezone)
    finish = pd.Timestamp(covered.end).tz_convert(timezone)
    if bucket in (Bucket.DAY, Bucket.WEEK):
        first = begin.normalize()
        if bucket is Bucket.WEEK:
            first = (first - pd.DateOffset(days=begin.day_of_week)).normalize()
        step: pd.DateOffset | pd.Timedelta = pd.DateOffset(days=7 if bucket is Bucket.WEEK else 1)
    else:
        size = pd.Timedelta(minutes=10 if bucket is Bucket.TEN_MINUTES else 60)
        into_hour = timedelta(
            minutes=begin.minute, seconds=begin.second, microseconds=begin.microsecond
        )
        first = begin - into_hour % size.to_pytimedelta()
        step = size
    edges = [first]
    while edges[-1] < finish:
        edges.append(edges[-1] + step)
    return pd.DatetimeIndex(edges)


def hour_profile(events: pd.DataFrame, period: Period, timezone: str) -> pd.DataFrame:
    """Alarms by weekday (rows) and local hour (columns)."""
    local = activated_in(events, period)["activated_at"].dt.tz_convert(timezone)
    table = np.zeros((7, 24), dtype=int)
    np.add.at(table, (local.dt.day_of_week.to_numpy(), local.dt.hour.to_numpy()), 1)
    return pd.DataFrame(table, index=list(WEEKDAYS), columns=range(24))


COMPARED_KPIS = (
    "total_events",
    "critical_events",
    "average_rate",
    "peak_10min",
    "flood_count",
    "chattering_alarms",
    "standing_alarms",
    "duration_median",
    "ack_median",
)


def compare_periods(
    events: pd.DataFrame, detections: pd.DataFrame, period: Period, horizon: datetime
) -> pd.DataFrame:
    """Main KPIs next to those of the equally long period before.

    The earlier value is missing, not zero, when the data does not cover that whole period.
    """
    before = period.previous()
    current = compute_kpis(events, detections, period, horizon)
    has_before = not events.empty and events["activated_at"].iloc[0] <= before.start
    previous = compute_kpis(events, detections, before, horizon) if has_before else {}
    rows = []
    for key in COMPARED_KPIS:
        label, unit = KPI_LABELS[key]
        now = current[key].value
        then = previous[key].value if key in previous else None
        rows.append(
            {
                "key": key,
                "label": label,
                "unit": unit,
                "current": now,
                "previous": then,
                "change_percent": 100 * (now - then) / then if now is not None and then else None,
            }
        )
    return pd.DataFrame(rows).astype({"current": float, "previous": float, "change_percent": float})
