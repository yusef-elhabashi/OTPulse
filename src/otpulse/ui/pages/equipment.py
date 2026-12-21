"""Equipment: one asset in depth, assets compared, and the registry."""

from __future__ import annotations

from html import escape

import pandas as pd
import streamlit as st

from otpulse.analytics.equipment import rank_equipment
from otpulse.analytics.formatting import INSUFFICIENT
from otpulse.analytics.frames import activated_in, overlapping
from otpulse.analytics.kpis import active_at
from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot
from otpulse.analytics.trends import Bucket, rate_series
from otpulse.db.models import Equipment
from otpulse.detection.findings import format_span
from otpulse.domain.enums import EquipmentType
from otpulse.errors import OTPulseError
from otpulse.security.permissions import Permission
from otpulse.ui.components import charts
from otpulse.ui.components.icons import equipment_icon
from otpulse.ui.components.parts import empty, facts, note, panel
from otpulse.ui.components.tables import alarm_table, data_table, detection_table
from otpulse.ui.context import Context
from otpulse.ui.pages.common import require_data


def render(ctx: Context) -> None:
    snapshot, period = require_data(ctx)
    registry = ctx.app.equipment(snapshot.source_id)
    ranking = rank_equipment(snapshot.events, snapshot.detections, period)
    single, compare, edit = st.tabs(["Equipment detail", "Comparison", "Registry"])
    with single:
        _detail(ctx, snapshot, period, registry, ranking)
    with compare:
        _comparison(ctx, ranking)
    with edit:
        _registry(ctx, registry)


def _detail(
    ctx: Context,
    snapshot: Snapshot,
    period: Period,
    registry: list[Equipment],
    ranking: pd.DataFrame,
) -> None:
    by_tag = {item.tag: item for item in registry}
    ordered = [tag for tag in ranking["equipment"] if tag in by_tag]
    ordered += [tag for tag in by_tag if tag not in ordered]
    picker, _ = st.columns([1.4, 3])
    tag = picker.selectbox(
        "Equipment",
        ordered,
        format_func=lambda key: f"{key}  {by_tag[key].name or ''}".strip(),
        key="equipment_tag",
        help="Ordered by problem score in the selected period.",
    )
    item = by_tag[tag]
    parents = {entry.id: entry.tag for entry in registry}
    children = [entry.tag for entry in registry if entry.parent_id == item.id]
    events = snapshot.events[snapshot.events["equipment_id"] == item.id]
    inside = activated_in(events, period)
    found = overlapping(snapshot.detections, period)
    found = found[found["equipment_id"] == item.id]
    row = ranking[ranking["equipment_id"] == item.id]

    with panel("identity"):
        st.html(
            f'<div class="op-head">{equipment_icon(item.equipment_type, 26)}'
            f"<h3>{escape(item.tag)}</h3>"
            f"<span>{escape(item.name or 'No name recorded')}</span></div>"
        )
        median = inside["duration_s"].median() if len(inside) else float("nan")
        still = len(active_at(events, snapshot.horizon)) if snapshot.horizon else 0
        facts(
            [
                ("Type", item.equipment_type.label),
                ("Area", item.area.name),
                ("Part of", parents.get(item.parent_id or 0, "Nothing")),
                ("Connected equipment", ", ".join(children) or "None"),
                ("Alarms in period", f"{len(inside):,}"),
                ("Active now", f"{still:,}"),
                ("Median duration", INSUFFICIENT if pd.isna(median) else format_span(median)),
                ("Problem score", f"{row['score'].iloc[0]:.0f} of 100" if len(row) else "0 of 100"),
                ("Chattering episodes", f"{int(row['chattering'].iloc[0]) if len(row) else 0}"),
                ("Standing alarms", f"{int(row['standing'].iloc[0]) if len(row) else 0}"),
            ]
        )
    if inside.empty:
        with panel("equipment_quiet"):
            empty("No alarms in this period", f"{item.tag} raised no alarms. Try a longer period.")
        return
    trend, split = st.columns([2.3, 1])
    with trend, panel("equipment_trend", "Alarm history"):
        assert snapshot.horizon is not None  # noqa: S101 - guaranteed with a period
        bucket = Bucket.suggest(period.length)
        bucket = Bucket.DAY if bucket is Bucket.HOUR else bucket
        series = rate_series(events, period, snapshot.horizon, bucket, ctx.display.timezone)
        charts.show(
            charts.priority_trend(series, bucket), "equipment_trend", f"Alarms of {item.tag}"
        )
    with split, panel("equipment_priority", "Priority distribution"):
        counts = inside["priority"].value_counts().to_dict()
        charts.show(
            charts.priority_chart(counts), "equipment_priority", f"Alarms per priority: {counts}"
        )
    with panel("equipment_detections", "Related detections", "Select a row for its evidence"):
        if found.empty:
            note("No single-alarm pattern was detected on this equipment in the period.")
        else:
            chosen = detection_table(ctx, found, "equipment_detections")
            if chosen is not None:
                ctx.open_detection(chosen)
    with panel("equipment_alarms", "Alarm history", "Select a row to open it"):
        newest = inside.sort_values("activated_at", ascending=False)
        event_id = alarm_table(ctx, newest, "equipment_alarms", height=330)
        if event_id is not None:
            ctx.open_event(event_id)


def _comparison(ctx: Context, ranking: pd.DataFrame) -> None:
    if ranking.empty:
        empty("No alarms", "Nothing activated in this period.")
        return
    with panel("compare_chart", "Alarms by equipment", "The 15 most problematic"):
        charts.show(charts.equipment_chart(ranking.head(15)), "compare", "Alarms per equipment")
    with panel("compare_table", "Ranking"):
        note(
            "The problem score compares equipment within this period: 40 points for alarm count, "
            "30 for priority load (critical counts most) and 30 for chattering, standing and "
            "repeated detections, each relative to the highest value. It does not measure "
            "condition or risk."
        )
        frame = pd.DataFrame(
            {
                "Equipment": ranking["equipment"],
                "Type": ranking["equipment_type"].map(lambda item: EquipmentType(item).label),
                "Area": ranking["area"],
                "Problem score": ranking["score"],
                "Alarms": ranking["alarms"],
                "Share (%)": ranking["share_percent"].round(1),
                "Critical": ranking["critical"],
                "High": ranking["high"],
                "Chattering": ranking["chattering"],
                "Standing": ranking["standing"],
                "Repeated": ranking["repeated"],
                "Median duration (s)": ranking["median_duration_s"].round(1),
            }
        )
        data_table(
            ctx,
            frame,
            "ranking",
            config={
                "Problem score": st.column_config.ProgressColumn(
                    format="%.0f", min_value=0, max_value=100
                )
            },
            height=460,
            alt="Equipment ranking",
        )


def _registry(ctx: Context, registry: list[Equipment]) -> None:
    tags = {item.id: item.tag for item in registry}
    with panel("registry", "Equipment registry", "Select a row to edit it"):
        frame = pd.DataFrame(
            {
                "Tag": [item.tag for item in registry],
                "Name": [item.name for item in registry],
                "Type": [item.equipment_type.label for item in registry],
                "Area": [item.area.name for item in registry],
                "Part of": [tags.get(item.parent_id or 0) for item in registry],
            }
        )
        row = data_table(
            ctx, frame, "registry", height=420, select=True, alt="Registered equipment"
        )
    if row is None:
        return
    item = registry[row]
    if not ctx.can(Permission.EDIT_EQUIPMENT):
        note("Your role can view the registry but not change it.")
        return
    with panel("registry_edit", f"Edit {item.tag}"), st.form(f"equipment_{item.id}", border=False):
        name_box, type_box, area_box, parent_box = st.columns(4)
        name = name_box.text_input("Name", item.name or "", max_chars=200)
        kinds = list(EquipmentType)
        kind = type_box.selectbox(
            "Type", kinds, index=kinds.index(item.equipment_type), format_func=lambda k: k.label
        )
        area = area_box.text_input(
            "Area", item.area.name, max_chars=120, help="A new name adds it."
        )
        options = [None, *(entry.id for entry in registry if entry.id != item.id)]
        parent = parent_box.selectbox(
            "Part of",
            options,
            index=options.index(item.parent_id) if item.parent_id in options else 0,
            format_func=lambda key: tags.get(key, "Nothing"),
        )
        if st.form_submit_button("Save", type="primary"):
            try:
                ctx.app.update_equipment(
                    ctx.actor,
                    item.id,
                    name=name,
                    equipment_type=kind,
                    area_name=area,
                    parent_id=parent,
                )
            except OTPulseError as error:
                st.error(str(error))
            else:
                st.toast(f"{item.tag} saved. Run the analysis again to apply it to results.")
                st.rerun()
