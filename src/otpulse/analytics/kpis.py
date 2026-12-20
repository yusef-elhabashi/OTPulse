"""Key performance indicators.

Each KPI carries its unit, sample size and status. A KPI without enough source data has the
status INSUFFICIENT and no value: it is never replaced by zero or an extrapolation. A rate
"per X" needs at least X of covered data. docs/DETECTION_LOGIC.md lists every formula.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

import numpy as np
import pandas as pd

from otpulse.analytics.frames import activated_in, overlapping
from otpulse.analytics.period import Period
from otpulse.domain.enums import AlarmState, DetectionAlgorithm, Priority


class KpiStatus(StrEnum):
    MEASURED = "MEASURED"
    INSUFFICIENT = "INSUFFICIENT"


@dataclass(frozen=True, slots=True)
class Kpi:
    key: str
    label: str
    value: float | None
    unit: str
    note: str = ""
    sample_size: int | None = None
    status: KpiStatus = KpiStatus.MEASURED


KpiSet = dict[str, Kpi]

KPI_LABELS: dict[str, tuple[str, str]] = {
    "total_events": ("Total alarm events", "alarms"),
    "active_now": ("Active alarms", "alarms"),
    "critical_events": ("Critical alarms", "alarms"),
    "critical_active": ("Critical alarms active", "alarms"),
    "average_rate": ("Average alarm rate", "alarms/h"),
    "average_10min": ("Average per 10 minutes", "alarms/10 min"),
    "peak_10min": ("Peak in 10 minutes", "alarms"),
    "flood_count": ("Alarm floods", "floods"),
    "floods_per_day": ("Alarm flood frequency", "floods/day"),
    "flood_time_share": ("Time in flood", "%"),
    "chattering_alarms": ("Chattering alarms", "alarms"),
    "standing_alarms": ("Standing alarms", "alarms"),
    "duration_mean": ("Mean alarm duration", "s"),
    "duration_median": ("Median alarm duration", "s"),
    "duration_p95": ("95th percentile duration", "s"),
    "ack_mean": ("Mean acknowledgement time", "s"),
    "ack_median": ("Median acknowledgement time", "s"),
    "ack_p95": ("95th percentile acknowledgement time", "s"),
}
"""Every KPI: label and unit. The order is the order used in reports."""


def compute_kpis(
    events: pd.DataFrame, detections: pd.DataFrame, period: Period, horizon: datetime
) -> KpiSet:
    """Compute every KPI for ``period``. ``horizon`` is the end of the available data."""
    covered = None if events.empty else period.covered(events["activated_at"].iloc[0], horizon)
    if covered is None:
        reason = "The data source has no data in this period."
        return {key: _missing(key, reason) for key in KPI_LABELS}
    inside = activated_in(events, period)
    computed = {
        kpi.key: kpi
        for kpi in (
            *_counts(events, inside, covered),
            *_rates(inside, covered),
            *_detections(overlapping(detections, period), covered),
            *_times(inside),
        )
    }
    return {key: computed[key] for key in KPI_LABELS}


def active_at(events: pd.DataFrame, moment: datetime) -> pd.DataFrame:
    """Alarms known to be active at ``moment``.

    Alarms whose clear was never recorded are left out: when they ended is unknown.
    """
    started = events["activated_at"] <= moment
    not_cleared = events["cleared_at"].isna() | (events["cleared_at"] > moment)
    known = events["state"] != AlarmState.ENDED_UNKNOWN.value
    return events[started & not_cleared & known]


def peak_count(times: pd.Series, window: timedelta) -> int:
    """Most activations within any window of the given length."""
    if times.empty:
        return 0
    stamps = np.sort(times.dt.as_unit("us").astype("int64").to_numpy())
    span = int(window.total_seconds() * 1_000_000)
    first = np.searchsorted(stamps, stamps - span, side="left")
    return int((np.arange(len(stamps)) - first + 1).max())


def _kpi(key: str, value: float, note: str = "", sample: int | None = None) -> Kpi:
    label, unit = KPI_LABELS[key]
    return Kpi(key, label, value, unit, note, sample)


def _missing(key: str, reason: str) -> Kpi:
    label, unit = KPI_LABELS[key]
    return Kpi(key, label, None, unit, reason, 0, KpiStatus.INSUFFICIENT)


def _counts(events: pd.DataFrame, inside: pd.DataFrame, covered: Period) -> list[Kpi]:
    active = active_at(events, covered.end)
    critical = Priority.CRITICAL.value
    return [
        _kpi("total_events", len(inside)),
        _kpi("active_now", len(active), "At the end of the period."),
        _kpi("critical_events", int((inside["priority"] == critical).sum())),
        _kpi("critical_active", int((active["priority"] == critical).sum())),
    ]


def _rates(inside: pd.DataFrame, covered: Period) -> list[Kpi]:
    hours = covered.length.total_seconds() / 3600
    note = f"Over {hours:,.1f} h of data."
    result = [_kpi("peak_10min", peak_count(inside["activated_at"], timedelta(minutes=10)))]
    for key, unit_hours in (("average_rate", 1.0), ("average_10min", 1 / 6)):
        if hours >= unit_hours:
            result.append(_kpi(key, len(inside) / hours * unit_hours, note, len(inside)))
        else:
            result.append(_missing(key, "The data covers too little time for a rate."))
    return result


def _detections(found: pd.DataFrame, covered: Period) -> list[Kpi]:
    def of(algorithm: DetectionAlgorithm) -> pd.DataFrame:
        return found[found["algorithm"] == algorithm.value]

    floods = of(DetectionAlgorithm.ALARM_FLOOD)
    chattering = of(DetectionAlgorithm.CHATTERING)
    standing = of(DetectionAlgorithm.STANDING)
    still_active = int(standing["ongoing"].astype(bool).sum())
    days = covered.length.total_seconds() / 86_400
    return [
        _kpi("flood_count", len(floods)),
        _kpi("floods_per_day", len(floods) / days, f"Over {days:,.1f} days.")
        if days >= 1
        else _missing("floods_per_day", "A daily frequency needs at least one day of data."),
        _kpi("flood_time_share", _time_share(floods, covered)),
        _kpi(
            "chattering_alarms",
            int(chattering["definition_id"].nunique()),
            f"{len(chattering)} episodes.",
        ),
        _kpi("standing_alarms", len(standing), f"{still_active} still active."),
    ]


def _time_share(windows: pd.DataFrame, covered: Period) -> float:
    """Percentage of the covered time inside any of the windows, counting overlaps once."""
    total = 0.0
    reached = covered.start
    ordered = windows.sort_values("window_start")
    for start, end in zip(ordered["window_start"], ordered["window_end"], strict=True):
        begin, finish = max(start, reached), min(end, covered.end)
        if finish > begin:
            total += (finish - begin).total_seconds()
            reached = finish
    return 100 * total / covered.length.total_seconds()


def _times(inside: pd.DataFrame) -> list[Kpi]:
    result = []
    for prefix, column, absent in (
        ("duration", "duration_s", "No alarm in this period has a recorded clear."),
        ("ack", "ack_s", "The source recorded no acknowledgements in this period."),
    ):
        values = inside[column].dropna()
        missing = len(inside) - len(values)
        note = f"{missing:,} alarms without a recorded time are left out." if missing else ""
        for suffix, quantile in (("mean", None), ("median", 0.5), ("p95", 0.95)):
            key = f"{prefix}_{suffix}"
            if values.empty:
                result.append(_missing(key, absent))
                continue
            value = values.mean() if quantile is None else values.quantile(quantile)
            result.append(_kpi(key, float(value), note, len(values)))
    return result
