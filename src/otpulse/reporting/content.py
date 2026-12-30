"""Assemble a report once; the PDF, Excel and CSV writers only lay it out.

All figures come from :mod:`otpulse.analytics`, the same functions the dashboard calls.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from otpulse.analytics.equipment import rank_equipment
from otpulse.analytics.formatting import INSUFFICIENT
from otpulse.analytics.frames import activated_in, overlapping
from otpulse.analytics.kpis import KpiSet, KpiStatus, compute_kpis
from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot
from otpulse.analytics.trends import Bucket, compare_periods, rate_series
from otpulse.domain.enums import (
    AlarmState,
    CorrelationMethod,
    DataOrigin,
    DetectionAlgorithm,
    EquipmentType,
    Priority,
    StandingClass,
)
from otpulse.domain.inhibits import FLAGS
from otpulse.domain.references import correlation_ref, detection_ref, event_ref
from otpulse.errors import InputError
from otpulse.version import __version__

Row = list[Any]


@dataclass(frozen=True, slots=True)
class Table:
    """One sheet, CSV file or PDF table. Datetimes in ``rows`` are aware."""

    title: str
    columns: list[str]
    rows: list[Row]


@dataclass(frozen=True, slots=True)
class ReportContent:
    title: str
    author: str
    generated_at: datetime
    timezone: ZoneInfo
    period: Period
    snapshot: Snapshot
    bucket: Bucket
    kpis: KpiSet
    trend: pd.DataFrame
    flood_rate_per_hour: float
    """The configured flood threshold expressed per hour, for the trend chart."""
    tables: dict[str, Table]

    @property
    def is_simulated(self) -> bool:
        return self.snapshot.origin is DataOrigin.SIMULATED

    def local(self, moment: datetime) -> str:
        return f"{moment.astimezone(self.timezone):%Y-%m-%d %H:%M:%S}"


@dataclass(frozen=True, slots=True)
class EvidenceRow:
    """An alarm event cited by a detection or correlation."""

    reference: str
    event_id: int
    occurred_at: datetime
    alarm: str
    note: str


def build_content(
    snapshot: Snapshot,
    evidence: list[EvidenceRow],
    *,
    title: str,
    author: str,
    period: Period,
    timezone: str,
    generated_at: datetime,
) -> ReportContent:
    inside = activated_in(snapshot.events, period)
    if snapshot.is_empty or inside.empty or snapshot.horizon is None:
        raise InputError("The selected period has no alarms to report.")
    zone = ZoneInfo(timezone)
    bucket = Bucket.suggest(period.length)
    kpis = compute_kpis(snapshot.events, snapshot.detections, period, snapshot.horizon)
    trend = rate_series(snapshot.events, period, snapshot.horizon, bucket, timezone)
    detections = overlapping(snapshot.detections, period)
    correlations = overlapping(snapshot.correlations, period)
    flood = snapshot.detection_params.flood
    cited = {detection_ref(item) for item in detections["id"]}
    cited |= {correlation_ref(item) for item in correlations["id"]}

    content = ReportContent(
        title=title,
        author=author,
        generated_at=generated_at,
        timezone=zone,
        period=period,
        snapshot=snapshot,
        bucket=bucket,
        kpis=kpis,
        trend=trend,
        flood_rate_per_hour=flood.start_count * 60 / flood.window_minutes,
        tables={
            "kpis": _kpi_table(kpis),
            "priorities": _priority_table(inside),
            "comparison": _comparison_table(snapshot, period, snapshot.horizon),
            "trend": _trend_table(trend, bucket),
            "equipment": _equipment_table(snapshot, period),
            "detections": _detection_table(detections),
            "correlations": _correlation_table(correlations),
            "evidence": Table(
                "Evidence",
                ["Result", "Event", "Time", "Alarm", "Contribution"],
                [
                    [row.reference, event_ref(row.event_id), row.occurred_at, row.alarm, row.note]
                    for row in evidence
                    if row.reference in cited
                ],
            ),
            "alarms": alarm_table(inside),
            "limitations": Table(
                "Limitations", ["Note"], [[note] for note in limitations(snapshot, inside, kpis)]
            ),
        },
    )
    content.tables["about"] = _about_table(content)
    return content


def limitations(snapshot: Snapshot, inside: pd.DataFrame, kpis: KpiSet) -> list[str]:
    """Plain statements about what the figures do not cover."""
    notes = []
    if snapshot.origin is DataOrigin.SIMULATED:
        notes.append("All data in this report is simulated. It describes no real plant.")
    unknown = int((inside["state"] == AlarmState.ENDED_UNKNOWN.value).sum())
    if unknown:
        notes.append(
            f"For {unknown:,} alarms the clear was never recorded. They are missing from duration "
            "figures, active counts and standing alarm detection."
        )
    if kpis["ack_mean"].status is KpiStatus.INSUFFICIENT:
        notes.append(
            "The source contains no acknowledgements for this period, so acknowledgement times "
            "are not available."
        )
    still_active = int(inside["state"].isin(["ACTIVE_UNACK", "ACTIVE_ACK"]).sum())
    if still_active:
        notes.append(
            f"{still_active:,} alarms were still active at the end of the data. Their final "
            "duration is unknown and is not estimated."
        )
    orphans = sum(count for kind, count in snapshot.anomalies.items() if kind.startswith("ORPHAN"))
    if orphans:
        notes.append(
            f"{orphans:,} acknowledge or clear records in the data source have no matching "
            "activation, usually because the log starts later. They are stored but not counted."
        )
    if snapshot.rejected_rows:
        notes.append(
            f"{snapshot.rejected_rows:,} source rows were rejected during import. The import "
            "history lists each one with its reason."
        )
    absent = [kpi.label for kpi in kpis.values() if kpi.status is KpiStatus.INSUFFICIENT]
    if absent:
        notes.append(f"Too little data for: {', '.join(absent)}.")
    notes.append(
        "Correlation is not proof of cause. Potential root cause candidates are starting points "
        "for an investigation."
    )
    notes.append(
        "Thresholds are configurable defaults. This report does not claim conformity with "
        "ISA-18.2 or IEC 62682."
    )
    return notes


def _about_table(content: ReportContent) -> Table:
    snapshot = content.snapshot
    covered = snapshot.full_period()
    zone = content.timezone.key
    rows: list[Row] = [
        ["Report", content.title],
        ["Generated", f"{content.local(content.generated_at)} ({zone})"],
        ["Generated by", content.author],
        ["Application", f"OTPulse {__version__}"],
        ["Data source", snapshot.name],
        ["Origin", snapshot.origin.label],
        ["Period", f"{content.local(content.period.start)} to {content.local(content.period.end)}"],
        ["Timezone", zone],
    ]
    if covered and snapshot.horizon:
        rows.append(
            ["Data covers", f"{content.local(covered.start)} to {content.local(snapshot.horizon)}"]
        )
    if snapshot.analysed_at:
        rows.append(["Detections computed", content.local(snapshot.analysed_at)])
    for key, value in snapshot.details.items():
        rows.append([key.replace("_", " ").capitalize(), str(value)])
    params = snapshot.detection_params
    rows += [
        ["Flood threshold", f"{params.flood.start_count} alarms in "
         f"{params.flood.window_minutes:g} min, ends below {params.flood.end_count}"],
        ["Chattering threshold", f"{params.chattering.min_activations} activations in "
         f"{params.chattering.window_seconds:g} s"],
        ["Standing threshold", f"Active for {params.standing.min_hours:g} h"],
        ["Repeated threshold", f"{params.repeated.min_occurrences} occurrences in "
         f"{params.repeated.window_minutes:g} min"],
        ["Burst threshold", f"{params.burst.min_activations} activations of "
         f"{params.burst.min_distinct_alarms} alarms in {params.burst.window_seconds:g} s"],
    ]  # fmt: skip
    return Table("About", ["Item", "Value"], rows)


def _kpi_table(kpis: KpiSet) -> Table:
    return Table(
        "KPIs",
        ["KPI", "Value", "Unit", "Alarms used", "Note"],
        [
            [
                kpi.label,
                INSUFFICIENT if kpi.value is None else kpi.value,
                kpi.unit,
                kpi.sample_size,
                kpi.note,
            ]
            for kpi in kpis.values()
        ],
    )


def _priority_table(inside: pd.DataFrame) -> Table:
    counts = inside["priority"].value_counts()
    return Table(
        "Priorities",
        ["Priority", "Alarms", "Share (%)"],
        [
            [item.label, int(counts.get(item.value, 0)),
             round(100 * int(counts.get(item.value, 0)) / len(inside), 2)]
            for item in Priority
        ],
    )  # fmt: skip


def _comparison_table(snapshot: Snapshot, period: Period, horizon: datetime) -> Table:
    frame = compare_periods(snapshot.events, snapshot.detections, period, horizon)

    def shown(value: float) -> float | str:
        return INSUFFICIENT if pd.isna(value) else round(value, 2)

    return Table(
        "Comparison",
        ["KPI", "This period", "Previous period", "Change (%)", "Unit"],
        [
            [row.label, shown(row.current), shown(row.previous), shown(row.change_percent),
             row.unit]
            for row in frame.itertuples()
        ],
    )  # fmt: skip


def _trend_table(trend: pd.DataFrame, bucket: Bucket) -> Table:
    return Table(
        "Trend",
        [f"{bucket.label} starting", "Alarms", "Alarms per hour", "Partly covered",
         *(item.label for item in Priority)],
        [
            [row.start.to_pydatetime(), int(row.alarms), float(row.per_hour),
             "Yes" if row.partial else "No", *(int(getattr(row, item.value)) for item in Priority)]
            for row in trend.itertuples()
        ],
    )  # fmt: skip


def _equipment_table(snapshot: Snapshot, period: Period) -> Table:
    ranking = rank_equipment(snapshot.events, snapshot.detections, period)
    return Table(
        "Equipment",
        ["Equipment", "Type", "Area", "Problem score", "Alarms", "Share (%)", "Critical", "High",
         "Medium", "Low", "Chattering", "Standing", "Repeated", "Median duration (s)"],
        [
            [row.equipment, EquipmentType(row.equipment_type).label, row.area,
             round(float(row.score), 1), int(row.alarms), round(float(row.share_percent), 2),
             int(row.critical), int(row.high), int(row.medium), int(row.low),
             int(row.chattering), int(row.standing), int(row.repeated),
             INSUFFICIENT if pd.isna(row.median_duration_s) else round(row.median_duration_s, 1)]
            for row in ranking.itertuples()
        ],
    )  # fmt: skip


def _detection_table(detections: pd.DataFrame) -> Table:
    return Table(
        "Detections",
        ["Detection", "Type", "Severity", "Subject", "Start", "End", "Ongoing", "Events",
         "Explanation", "Thresholds", "Classification"],
        [
            [detection_ref(row.id), DetectionAlgorithm(row.algorithm).label,
             Priority(row.severity).label, row.subject, row.window_start.to_pydatetime(),
             row.window_end.to_pydatetime(), "Yes" if row.ongoing else "No", int(row.event_count),
             row.explanation, json.dumps(row.thresholds, default=str),
             standing_class(row.metrics)]
            for row in detections.itertuples()
        ],
    )  # fmt: skip


def standing_class(metrics: dict[str, Any]) -> str | None:
    """Operational, maintenance or unknown for a standing alarm; None for other patterns."""
    value = metrics.get("classification")
    return StandingClass(value).label if value else None


def _correlation_table(correlations: pd.DataFrame) -> Table:
    return Table(
        "Correlations",
        ["Correlation", "Method", "Title", "Start", "End", "Strength (0-1)", "Closeness",
         "Relation", "Recurrence", "Events", "Explanation", "Grouped by", "Rank"],
        [
            [correlation_ref(row.id), CorrelationMethod(row.method).label, row.title,
             row.window_start.to_pydatetime(), row.window_end.to_pydatetime(),
             float(row.strength), row.strength_parts["closeness"], row.strength_parts["relation"],
             row.strength_parts["recurrence"], int(row.event_count), row.explanation,
             row.metrics.get("grouped_by", "").capitalize() or None, row.metrics.get("rank")]
            for row in correlations.itertuples()
        ],
    )  # fmt: skip


def alarm_table(inside: pd.DataFrame) -> Table:
    """Every field of the given alarm events. Also used for the Alarm Center download."""

    def moment(value: pd.Timestamp) -> datetime | None:
        return None if pd.isna(value) else value.to_pydatetime()

    def number(value: float) -> float | None:
        return None if pd.isna(value) else round(value, 3)

    def answer(value: bool | None) -> str | None:
        return None if pd.isna(value) else "Yes" if value else "No"

    return Table(
        "Alarms",
        ["Event", "Activated", "Tag", "Condition", "Equipment", "Area", "Priority", "State",
         "Acknowledged", "Acknowledged by", "Cleared", "Duration (s)", "Acknowledged after (s)",
         "Description", "Suppressed", "Bypassed", "Maintenance", "Out of service"],
        [
            [event_ref(row.event_id), moment(row.activated_at), row.tag, row.condition,
             row.equipment, row.area, Priority(row.priority).label, AlarmState(row.state).label,
             moment(row.acknowledged_at), row.acknowledged_by, moment(row.cleared_at),
             number(row.duration_s), number(row.ack_s), row.description,
             *(answer(getattr(row, name)) for name in FLAGS)]
            for row in inside.itertuples()
        ],
    )  # fmt: skip
