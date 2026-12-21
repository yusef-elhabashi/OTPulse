"""Analytics: trends, comparisons and performance figures over the selected period."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from otpulse.analytics.formatting import INSUFFICIENT, format_kpi
from otpulse.analytics.frames import activated_in
from otpulse.analytics.kpis import KpiStatus, compute_kpis
from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot
from otpulse.analytics.trends import Bucket, compare_periods, hour_profile, rate_series
from otpulse.detection.findings import format_span
from otpulse.domain.enums import Priority
from otpulse.ui.components import charts
from otpulse.ui.components.parts import empty, note, panel
from otpulse.ui.components.tables import data_table, priority_label
from otpulse.ui.context import Context
from otpulse.ui.pages.common import require_data


def render(ctx: Context) -> None:
    snapshot, period = require_data(ctx)
    inside = activated_in(snapshot.events, period)
    if inside.empty:
        with panel("analytics_empty"):
            empty("No alarms in this period", "Choose a longer period in the top bar.")
        return
    trends, figures, comparison = st.tabs(["Trends", "Performance figures", "Period comparison"])
    with trends:
        _trends(ctx, snapshot, period, inside)
    with figures:
        _figures(ctx, snapshot, period, inside)
    with comparison:
        _comparison(ctx, snapshot, period)


def _trends(ctx: Context, snapshot: Snapshot, period: Period, inside: pd.DataFrame) -> None:
    assert snapshot.horizon is not None  # noqa: S101 - guaranteed with a period
    suggested = Bucket.suggest(period.length)
    with panel("trend", "Alarms over time", "Stacked by priority"):
        bucket = (
            st.segmented_control(
                "Group by",
                [Bucket.HOUR, Bucket.DAY, Bucket.WEEK],
                default=Bucket.HOUR if suggested is Bucket.TEN_MINUTES else suggested,
                required=True,
                format_func=lambda item: item.label,
                key=f"analytics_bucket_{suggested}",
            )
            or Bucket.HOUR
        )
        series = rate_series(
            snapshot.events, period, snapshot.horizon, bucket, ctx.display.timezone
        )
        charts.show(charts.priority_trend(series, bucket), "analytics_trend", "Alarms over time")
        if series["partial"].any():
            note("The data covers the first or last group only partly.")
        with st.expander("Show as table"):
            data_table(
                ctx,
                pd.DataFrame(
                    {
                        f"{bucket.label} starting": series["start"].dt.tz_localize(None),
                        "Alarms": series["alarms"],
                        "Per hour": series["per_hour"],
                        **{item.label: series[item.value] for item in Priority},
                        "Partly covered": series["partial"],
                    }
                ),
                "analytics_trend_table",
                height=300,
            )
    hours, durations = st.columns(2)
    with hours, panel("hours", "When alarms occur", "Weekday and local hour"):
        profile = hour_profile(snapshot.events, period, ctx.display.timezone)
        charts.show(charts.hour_heatmap(profile), "analytics_hours", "Alarms per weekday and hour")
    with durations, panel("durations", "How long alarms last"):
        recorded = inside["duration_s"].notna().sum()
        if recorded:
            charts.show(
                charts.duration_chart(inside["duration_s"], "Alarms"),
                "analytics_durations",
                "Number of alarms per duration range",
            )
            note(f"{recorded:,} of {len(inside):,} alarms have a recorded clear.")
        else:
            empty(INSUFFICIENT, "The source recorded no clears in this period.")


def _figures(ctx: Context, snapshot: Snapshot, period: Period, inside: pd.DataFrame) -> None:
    assert snapshot.horizon is not None  # noqa: S101 - guaranteed with a period
    kpis = compute_kpis(snapshot.events, snapshot.detections, period, snapshot.horizon)
    with panel("kpis", "Alarm performance"):
        note(
            'Figures come from recorded data. Where it is not enough, "Insufficient Data" is shown '
            "instead of an estimate. These figures do not establish conformity with ISA-18.2 or "
            "IEC 62682."
        )
        frame = pd.DataFrame(
            {
                "Figure": [kpi.label for kpi in kpis.values()],
                "Value": [format_kpi(kpi) for kpi in kpis.values()],
                "Unit": ["time" if kpi.unit == "s" else kpi.unit for kpi in kpis.values()],
                "Basis": [
                    "Not available" if kpi.status is KpiStatus.INSUFFICIENT else "Measured"
                    for kpi in kpis.values()
                ],
                "Alarms used": [kpi.sample_size for kpi in kpis.values()],
                "Note": [kpi.note for kpi in kpis.values()],
            }
        )
        data_table(
            ctx,
            frame,
            "kpi_table",
            config={"Note": st.column_config.TextColumn(width="large")},
            height=38 + 35 * len(frame),
            alt="All performance figures",
        )
    with panel("priorities", "By priority"):
        rows = []
        for item in Priority:
            group = inside[inside["priority"] == item.value]

            def middle(values: pd.Series) -> str:
                return INSUFFICIENT if values.dropna().empty else format_span(values.median())

            rows.append(
                {
                    "Priority": priority_label(item.value),
                    "Alarms": len(group),
                    "Share (%)": round(100 * len(group) / len(inside), 1),
                    "Median duration": middle(group["duration_s"]),
                    "Median acknowledgement": middle(group["ack_s"]),
                }
            )
        data_table(
            ctx, pd.DataFrame(rows), "priority_table", priority_column="Priority", height=178
        )


def _comparison(ctx: Context, snapshot: Snapshot, period: Period) -> None:
    assert snapshot.horizon is not None  # noqa: S101 - guaranteed with a period
    before = period.previous()
    with panel("comparison", "This period and the one before"):
        note(
            f"Now: {ctx.local(period.start, False)} to {ctx.local(period.end, False)}. "
            f"Before: {ctx.local(before.start, False)} to {ctx.local(before.end, False)}."
        )
        rows = compare_periods(snapshot.events, snapshot.detections, period, snapshot.horizon)

        def shown(value: float, unit: str) -> str:
            if pd.isna(value):
                return INSUFFICIENT
            return format_span(value) if unit == "s" else f"{value:,.2f}".removesuffix(".00")

        frame = pd.DataFrame(
            {
                "Figure": rows["label"],
                "This period": [
                    shown(v, u) for v, u in zip(rows["current"], rows["unit"], strict=True)
                ],
                "Period before": [
                    shown(v, u) for v, u in zip(rows["previous"], rows["unit"], strict=True)
                ],
                "Change": [
                    "–" if pd.isna(value) else f"{value:+.0f}%" for value in rows["change_percent"]
                ],
            }
        )
        data_table(ctx, frame, "comparison_table", height=38 + 35 * len(frame))
        if rows["previous"].isna().all():
            note("The data does not reach back far enough to cover the whole period before.")
