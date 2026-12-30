"""Inspection views for one alarm event, one detection and one correlation."""

from __future__ import annotations

from html import escape
from typing import Any

import pandas as pd
import streamlit as st

from otpulse.correlation.engine import CANDIDATE_ROLE, how_often
from otpulse.detection.findings import format_span
from otpulse.domain.enums import CorrelationMethod, DetectionAlgorithm, StandingClass
from otpulse.domain.inhibits import FLAGS, Inhibits
from otpulse.domain.references import correlation_ref, detection_ref, event_ref, import_ref
from otpulse.errors import NotFoundError
from otpulse.ui.components import charts
from otpulse.ui.components.parts import Html, facts, note, priority_mark
from otpulse.ui.components.tables import data_table, priority_label
from otpulse.ui.context import Context

_LABELS = {
    "window_minutes": "Window (min)",
    "window_seconds": "Window (s)",
    "start_count": "Starts at",
    "end_count": "Ends below",
    "min_activations": "Activations needed",
    "min_hours": "Limit (h)",
    "min_occurrences": "Occurrences needed",
    "merge_seconds": "Merged within (s)",
    "min_distinct_alarms": "Different alarms needed",
    "threshold": "Limit",
    "metric": "Measures",
    "duration_seconds": "Lasted",
    "mean_interval_seconds": "Mean interval (s)",
    "mean_interval_minutes": "Mean interval (min)",
    "peak_count": "Peak in window",
    "peak_in_window": "Peak in window",
    "activations_without_chattering": "Without chattering alarms",
    "deduplicated_activations": "Counted once per alarm and window",
    "first_out": "First-out",
    "first_other_alarm": "First other alarm",
    "first_other_seconds": "First other alarm after",
}


def _pairs(values: dict[str, Any]) -> list[tuple[str, str]]:
    """Readable label and value pairs for stored thresholds or measurements."""
    pairs = []
    for key, value in values.items():
        if value is None and key.startswith("first_other"):
            continue
        label = _LABELS.get(key, key.replace("_", " ").capitalize())
        if key == "top_alarms":
            shown = ", ".join(f"{item['alarm']} ({item['activations']})" for item in value)
        elif value is None:
            shown = "None"
        elif key in ("duration_seconds", "span_seconds", "first_other_seconds"):
            shown = format_span(value)
        elif key == "classification":
            shown = StandingClass(value).label
        elif isinstance(value, bool):
            shown = "Yes" if value else "No"
        elif isinstance(value, list):
            shown = ", ".join(map(str, value))
        elif isinstance(value, float):
            shown = f"{value:g}"
        else:
            shown = str(value)
        pairs.append((label, shown))
    return pairs


def show_alarm(ctx: Context, event_id: int) -> None:
    """One alarm event with its history and the results that cite it."""
    detail = ctx.app.alarm(event_id)
    event = detail.event
    definition = event.definition
    name = definition.tag
    if definition.condition != "ALARM":
        name = f"{name} {definition.condition}"
    duration = (
        format_span((event.cleared_at - event.activated_at).total_seconds())
        if event.cleared_at
        else "Still active"
        if event.state.is_active
        else "Not recorded"
    )
    waited = (
        format_span((event.acknowledged_at - event.activated_at).total_seconds())
        if event.acknowledged_at
        else "Not acknowledged"
    )
    st.html(
        f'<div class="op-finding {event.priority.value.lower()}"><h4>{escape(name)}</h4>'
        f"<p>{escape(event.message or definition.description or 'No description')}</p></div>"
    )
    limit = "–"
    if definition.setpoint is not None:
        limit = f"{definition.setpoint:g} {definition.unit or ''}".strip()
    facts(
        [
            ("Event", Html(f'<span class="op-mono">{event_ref(event.id)}</span>')),
            ("Priority", priority_mark(event.priority.value)),
            ("State", event.state.label),
            ("Equipment", definition.equipment.tag),
            ("Area", definition.equipment.area.name),
            ("Active for", duration),
            ("Acknowledged after", waited),
            ("Alarm limit", limit),
        ]
    )
    stated = Inhibits(*(getattr(event, name) for name in FLAGS))
    if stated.words(True):
        note(f"The log marks this alarm as {' and '.join(stated.words(True))}.")
    history, results = st.columns([3, 2], gap="large")
    with history:
        st.html('<div class="op-head"><h3>State transitions</h3></div>')
        steps = []
        for step in detail.transitions:
            change = (
                f"{step.from_state.label} → {step.to_state.label}"
                if step.from_state and step.to_state
                else "No state change"
            )
            extra = [
                f"by {step.operator}" if step.operator else "",
                f"value {step.value:g} {definition.unit or ''}".strip()
                if step.value is not None
                else "",
                step.anomaly.label if step.anomaly else "",
                f"{import_ref(step.import_job_id)}{f' {step.file_name}' if step.file_name else ''}",
            ]
            steps.append(
                f'<li class="{step.action.value.lower()}">'
                f"<time>{ctx.local(step.occurred_at)}</time>"
                f"<span><b>{escape(step.action.value.capitalize())}</b> {escape(change)}"
                f"<small>{escape(' · '.join(item for item in extra if item))}</small></span></li>"
            )
        st.html(f'<ol class="op-steps">{"".join(steps)}</ol>')
    with results:
        st.html('<div class="op-head"><h3>Evidence for</h3></div>')
        if not detail.detections and not detail.correlations:
            note("No detection or correlation cites this event.")
        for item in detail.detections:
            label = f"{detection_ref(item.id)}  {item.algorithm.label}"
            if st.button(
                label, key=f"alarm_det_{item.id}", type="tertiary", icon=":material/search:"
            ):
                ctx.open_detection(item.id)
        for item in detail.correlations[:8]:
            label = f"{correlation_ref(item.id)}  {item.method.label}"
            if st.button(
                label, key=f"alarm_cor_{item.id}", type="tertiary", icon=":material/link:"
            ):
                ctx.open_correlation(item.id)


def _evidence_events(ctx: Context, event_ids: list[int]) -> pd.DataFrame:
    assert ctx.snapshot is not None  # noqa: S101 - results exist only for a loaded source
    events = ctx.snapshot.events
    return events[events["event_id"].isin(event_ids)]


def show_detection(ctx: Context, detection_id: int, key: str) -> None:
    """Why a pattern was detected: explanation, thresholds, measurements and evidence."""
    try:
        result, evidence = ctx.app.detection(detection_id)
    except NotFoundError as error:
        st.warning(str(error))
        return
    title = f"{detection_ref(result.id)}  {result.algorithm.label}: {result.subject}"
    st.html(
        f'<div class="op-finding {result.severity.value.lower()}"><h4>{escape(title)}</h4>'
        f"<p>{escape(result.explanation)}</p></div>"
    )
    facts(
        [
            ("First met", ctx.local(result.triggered_at)),
            ("Started", ctx.local(result.window_start)),
            ("Last event", ctx.local(result.window_end)),
            ("Status", "Ongoing at the end of the data" if result.ongoing else "Ended"),
            ("Computed", ctx.local(result.detected_at)),
        ]
    )
    measured, limits = st.columns(2, gap="large")
    with measured:
        st.html('<div class="op-head"><h3>Measured</h3></div>')
        facts(_pairs(result.metrics), narrow=True)
    with limits:
        st.html('<div class="op-head"><h3>Thresholds used</h3></div>')
        facts(_pairs(result.thresholds), narrow=True)

    events = _evidence_events(ctx, [item.event_id for item in evidence])
    if ctx.snapshot and ctx.snapshot.horizon and 1 < len(events) <= 600:
        single = result.algorithm in (DetectionAlgorithm.CHATTERING, DetectionAlgorithm.REPEATED)
        figure = charts.timeline_chart(
            events,
            ctx.snapshot.horizon,
            ctx.display.timezone,
            by="alarm" if single else "equipment",
        )
        charts.show(figure, f"{key}_strip", "When each alarm in the evidence was active")
    by_id = events.set_index("event_id")
    rows = [item for item in evidence if item.event_id in by_id.index]
    frame = pd.DataFrame(
        {
            "Event": [event_ref(item.event_id) for item in rows],
            "Time": [item.occurred_at for item in rows],
            "Alarm": [by_id.at[item.event_id, "alarm"] for item in rows],
            "Priority": [priority_label(by_id.at[item.event_id, "priority"]) for item in rows],
            "Contribution": [item.note for item in rows],
        }
    )
    _evidence_table(ctx, frame, [item.event_id for item in rows], f"{key}_evidence")


def show_correlation(ctx: Context, correlation_id: int, key: str) -> None:
    """Why events are associated: members, time differences and the strength score."""
    try:
        result, members = ctx.app.correlation(correlation_id)
    except NotFoundError as error:
        st.warning(str(error))
        return
    title = f"{correlation_ref(result.id)}  {result.method.label}: {result.title}"
    st.html(
        f'<div class="op-finding medium"><h4>{escape(title)}</h4>'
        f"<p>{escape(result.explanation)}</p></div>"
    )
    parts, weights = result.strength_parts, result.parameters
    score, shared = st.columns(2, gap="large")
    with score:
        st.html(
            '<div class="op-head"><h3>Strength</h3><span>0 to 1, not a probability</span></div>'
        )
        facts(
            [
                ("Total", f"{result.strength:.2f}"),
                (
                    "Closeness in time",
                    f"{parts['closeness']:.2f} × {weights['weight_closeness']:g}",
                ),
                (
                    "Shared equipment or area",
                    f"{parts['relation']:.2f} × {weights['weight_relation']:g}",
                ),
                ("Recurrence", f"{parts['recurrence']:.2f} × {weights['weight_recurrence']:g}"),
            ],
            narrow=True,
        )
    with shared:
        st.html('<div class="op-head"><h3>In common</h3></div>')
        registry = {item.id: item.tag for item in ctx.app.equipment(result.data_source_id)}
        areas = {item.id: item.name for item in ctx.app.areas(result.data_source_id)}
        facts(
            [
                ("Grouped by", result.metrics.get("grouped_by", "–").capitalize()),
                ("Equipment", registry.get(result.shared_equipment_id or 0, "None")),
                ("Area", areas.get(result.shared_area_id or 0, "None")),
                ("First event", ctx.local(result.window_start)),
                ("Last event", ctx.local(result.window_end)),
            ],
            narrow=True,
        )
    if result.method is CorrelationMethod.CAUSAL_CANDIDATE:
        facts([("Named because", named_because(result.metrics))], narrow=True)
        note("A candidate is where to start looking. It is not a confirmed cause.")
    events = _evidence_events(ctx, [item.event_id for item in members]).set_index("event_id")
    rows = [item for item in members if item.event_id in events.index]
    frame = pd.DataFrame(
        {
            "Event": [event_ref(item.event_id) for item in rows],
            "Time": [events.at[item.event_id, "activated_at"] for item in rows],
            "After first (s)": [item.offset_seconds for item in rows],
            "Alarm": [events.at[item.event_id, "alarm"] for item in rows],
            "Equipment": [events.at[item.event_id, "equipment"] for item in rows],
            "Priority": [priority_label(events.at[item.event_id, "priority"]) for item in rows],
            "Role": [
                item.role if item.role != CANDIDATE_ROLE else "Root cause candidate"
                for item in rows
            ],
        }
    )
    if result.method is CorrelationMethod.SEQUENCE:
        frame.insert(0, "Occurrence", [item.group_index + 1 for item in rows])
    _evidence_table(ctx, frame, [item.event_id for item in rows], f"{key}_members")


def named_because(metrics: dict[str, Any]) -> str:
    """Why a candidate is more than a coincidence."""
    if "recurring" not in metrics:
        return "Not recorded. Run the analysis again"
    if metrics["recurring"]:
        return "It starts a sequence that keeps returning"
    return f"Coincidence would produce such a group {how_often(metrics['chance_weeks'])}"


def _evidence_table(ctx: Context, frame: pd.DataFrame, event_ids: list[int], key: str) -> None:
    frame["Time"] = ctx.local_column(pd.to_datetime(frame["Time"], utc=True))
    st.html(
        f'<div class="op-head"><h3>Evidence</h3><span>{len(frame):,} events. '
        "Select one to open it.</span></div>"
    )
    row = data_table(
        ctx,
        frame,
        key,
        config={"Time": st.column_config.DatetimeColumn(format="DD MMM YYYY, HH:mm:ss")},
        priority_column="Priority",
        height=min(390, 38 + 35 * max(len(frame), 1)),
        select=True,
        alt="Events that support this result",
    )
    if row is not None:
        ctx.open_event(event_ids[row])
