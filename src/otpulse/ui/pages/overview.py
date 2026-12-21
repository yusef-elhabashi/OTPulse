"""Overview: the state of the alarm system at a glance."""

from __future__ import annotations

from html import escape

import pandas as pd
import streamlit as st

from otpulse.analytics.equipment import rank_equipment
from otpulse.analytics.formatting import format_kpi
from otpulse.analytics.frames import activated_in, overlapping
from otpulse.analytics.kpis import KpiSet, compute_kpis
from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot
from otpulse.analytics.trends import Bucket, rate_series
from otpulse.domain.enums import EquipmentType, ImportStatus, Priority
from otpulse.ui.components import charts
from otpulse.ui.components.icons import equipment_icon
from otpulse.ui.components.parts import empty, facts, kpi_card, kpi_row, note, panel, status_dot
from otpulse.ui.components.tables import alarm_table, detection_table
from otpulse.ui.context import Context
from otpulse.ui.pages.common import require_data


def render(ctx: Context) -> None:
    snapshot, period = require_data(ctx)
    assert snapshot.horizon is not None  # noqa: S101 - guaranteed with a period
    kpis = compute_kpis(snapshot.events, snapshot.detections, period, snapshot.horizon)
    _key_figures(kpis)
    trend, priorities = st.columns([2.3, 1])
    with trend:
        _activity(ctx, snapshot, period)
    with priorities, panel("priority", "Priority distribution"):
        inside = activated_in(snapshot.events, period)
        if inside.empty:
            empty("No alarms", "Nothing activated in this period.")
        else:
            counts = inside["priority"].value_counts().to_dict()
            figure = charts.priority_chart(counts)
            charts.show(figure, "overview_priority", f"Alarms per priority: {counts}")
            note(f"{len(inside):,} alarms activated in the selected period.")
    recent, ranking = st.columns([2.3, 1])
    with recent, panel("recent", "Recent alarm events", "Select a row to open it"):
        newest = activated_in(snapshot.events, period).sort_values("activated_at", ascending=False)
        if newest.empty:
            empty("No alarms", "Nothing activated in this period.")
        else:
            chosen = alarm_table(ctx, newest.head(50), "overview_recent", height=346, brief=True)
            if chosen is not None:
                ctx.open_event(chosen)
    with ranking:
        _equipment(ctx, snapshot, period)
    summary, status = st.columns([2.3, 1])
    with (
        summary,
        panel(
            "intelligence",
            "Intelligence summary",
            "Most severe first. Select a row for its evidence",
        ),
    ):
        found = overlapping(snapshot.detections, period)
        rank = found["severity"].map(lambda item: Priority(item).rank)
        found = found.assign(rank=rank).sort_values(
            ["rank", "event_count"], ascending=[True, False]
        )
        if found.empty:
            empty("Nothing detected", "No pattern met its threshold in this period.")
        else:
            selected = detection_table(ctx, found, "overview_detections", height=312)
            if selected is not None:
                ctx.open_detection(selected)
    with status:
        _system_status(ctx)


def _key_figures(kpis: KpiSet) -> None:
    def count(key: str) -> float:
        return kpis[key].value or 0

    still = format_kpi(kpis["critical_active"])
    rate = kpis["average_rate"]
    kpi_row(
        [
            kpi_card(
                kpis["total_events"],
                f"{format_kpi(rate)} per hour" if rate.value is not None else rate.note,
            ),
            kpi_card(
                kpis["active_now"],
                "At the end of the period",
                "warn" if count("active_now") else "ok",
            ),
            kpi_card(
                kpis["critical_events"],
                f"{still} still active",
                "bad" if count("critical_active") else "warn" if count("critical_events") else "ok",
            ),
            kpi_card(
                kpis["flood_count"],
                f"{format_kpi(kpis['flood_time_share'])} of the time",
                "bad" if count("flood_count") else "ok",
            ),
            kpi_card(
                kpis["chattering_alarms"],
                kpis["chattering_alarms"].note,
                "warn" if count("chattering_alarms") else "ok",
            ),
            kpi_card(
                kpis["standing_alarms"],
                kpis["standing_alarms"].note,
                "warn" if count("standing_alarms") else "ok",
            ),
        ]
    )


def _activity(ctx: Context, snapshot: Snapshot, period: Period) -> None:
    assert snapshot.horizon is not None  # noqa: S101 - guaranteed with a period
    with panel("activity"):
        title, choice = st.columns([1.4, 2], vertical_alignment="center")
        title.html('<div class="op-head"><h3>Alarm activity</h3></div>')
        with choice.container(horizontal=True, horizontal_alignment="right"):
            bucket = st.segmented_control(
                "Group by",
                list(Bucket),
                default=Bucket.suggest(period.length),
                required=True,
                format_func=lambda item: item.label,
                label_visibility="collapsed",
                key=f"overview_bucket_{Bucket.suggest(period.length)}",
            )
        bucket = bucket or Bucket.suggest(period.length)
        zone = ctx.display.timezone
        series = rate_series(snapshot.events, period, snapshot.horizon, bucket, zone)
        if series.empty:
            empty("No data", "The data source does not cover this period.")
            return
        first = snapshot.events["activated_at"].iloc[0]
        before = period.previous()
        previous = (
            rate_series(snapshot.events, before, snapshot.horizon, bucket, zone)
            if first <= before.start
            else None
        )
        floods = overlapping(snapshot.detections, period)
        floods = floods[floods["algorithm"] == "ALARM_FLOOD"]
        params = snapshot.detection_params.flood
        threshold = params.start_count * 60 / params.window_minutes
        figure = charts.trend_chart(series, previous, floods, threshold, bucket, zone)
        charts.show(figure, "overview_trend", "Alarm rate over time with the flood threshold")
        notes = []
        if not charts.threshold_is_readable(series, threshold):
            notes.append(
                f"The flood threshold of {threshold:g} per hour ({params.start_count} alarms in "
                f"{params.window_minutes:g} min) lies above this chart."
            )
        if previous is None:
            notes.append("The data does not reach back far enough to compare an earlier period.")
        if notes:
            note(" ".join(notes))


def _equipment(ctx: Context, snapshot: Snapshot, period: Period) -> None:
    with panel("equipment", "Most problematic equipment"):
        ranking = rank_equipment(snapshot.events, snapshot.detections, period).head(6)
        if ranking.empty:
            empty("No alarms", "Nothing activated in this period.")
            return
        peak = ranking["alarms"].max()
        st.html(f'<div class="op-rank">{"".join(_rank_rows(ranking, peak))}</div>')
        if st.button("Compare equipment", type="tertiary", icon=":material/arrow_forward:"):
            st.switch_page(ctx.pages["equipment"])


def _rank_rows(ranking: pd.DataFrame, peak: int) -> list[str]:
    rows = []
    for row in ranking.itertuples():
        found = [
            f"<em>{getattr(row, name)} {name}</em>"
            for name in ("chattering", "standing", "repeated")
            if getattr(row, name)
        ]
        tags = ", ".join(found) or f"{row.critical} critical"
        rows.append(
            f'<div class="row">{equipment_icon(EquipmentType(row.equipment_type))}'
            f'<div class="name">{escape(row.equipment)}<small>{escape(row.area)}</small></div>'
            f'<div class="count">{row.alarms:,}</div>'
            f'<div class="bar"><b style="width:{100 * row.alarms / peak:.1f}%"></b></div>'
            f'<div class="tags">{tags}</div></div>'
        )
    return rows


def _system_status(ctx: Context) -> None:
    health = ctx.app.health()
    run = ctx.app.simulator.status()
    opcua = ctx.app.opcua_status()
    snapshot = ctx.snapshot
    size = f", {health.database_bytes / 1_048_576:.1f} MB" if health.database_bytes else ""
    last = health.last_import
    last_text = "None yet"
    if last is not None:
        issues = last.status is ImportStatus.COMPLETED_WITH_ISSUES
        last_text = status_dot(
            "warn" if issues else "ok",
            f"{ctx.local(last.finished_at, False)}{', with issues' if issues else ''}",
        )
    healthy = health.database_ok and opcua.state != "FAILED" and run.state != "FAILED"
    with panel("status", "System status"):
        facts(
            [
                (
                    "Application",
                    status_dot("ok", "Healthy")
                    if healthy
                    else status_dot("bad", "Needs attention"),
                ),
                (
                    "Database",
                    status_dot("ok", f"{health.database_detail}{size}")
                    if health.database_ok
                    else status_dot("bad", health.database_detail),
                ),
                (
                    "Data source",
                    status_dot("ok", f"Data to {ctx.local(snapshot.horizon, False)}")
                    if snapshot
                    else "None",
                ),
                (
                    "Simulator",
                    status_dot(
                        "warn"
                        if run.state.is_active
                        else "bad"
                        if run.state == "FAILED"
                        else "off",
                        f"{run.state.value.capitalize()}"
                        + (f", {run.progress:.0%}" if run.state.is_active else ""),
                    ),
                ),
                (
                    "OPC UA",
                    status_dot("bad" if opcua.state == "FAILED" else "off", opcua.state.label),
                ),
                ("Last import", last_text),
            ],
            narrow=True,
        )
