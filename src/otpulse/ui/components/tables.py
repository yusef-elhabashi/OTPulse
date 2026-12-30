"""Data tables with one look and one way of selecting a row."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from otpulse.domain.enums import AlarmState, CorrelationMethod, DetectionAlgorithm, Priority
from otpulse.domain.references import correlation_ref, detection_ref
from otpulse.reporting.content import standing_class
from otpulse.system.settings import Density
from otpulse.ui.components.parts import GLYPH
from otpulse.ui.context import Context

_PRIORITY_TEXT = {
    "CRITICAL": "color: #FF7A7E; font-weight: 600",
    "HIGH": "color: #E9A23B",
    "MEDIUM": "color: #7FB0FF",
    "LOW": "color: #A9B8C6",
}
TIME_COLUMN = _TIME = st.column_config.DatetimeColumn(format="DD MMM YYYY, HH:mm:ss", width=156)
_SHORT_TIME = st.column_config.DatetimeColumn(format="DD MMM, HH:mm:ss", width=124)


def _widths(**columns: int) -> dict[str, Any]:
    """Fixed pixel widths, so that the columns people read first are never cut off."""
    return {name: st.column_config.Column(width=width) for name, width in columns.items()}


def _number(value: float) -> str:
    """A measurement with at most two decimals; a dash where nothing was recorded."""
    return "–" if pd.isna(value) else f"{round(value, 2):,}"


def priority_label(priority: str) -> str:
    return f"{GLYPH[priority]} {Priority(priority).label}"


_STYLE_BY_LABEL = {priority_label(name): css for name, css in _PRIORITY_TEXT.items()}


def data_table(
    ctx: Context,
    frame: pd.DataFrame,
    key: str,
    *,
    config: dict[str, Any] | None = None,
    priority_column: str | None = None,
    height: int | str = "auto",
    select: bool = False,
    alt: str = "",
) -> int | None:
    """Show a table. With ``select``, return the position of the chosen row."""
    shown: Any = frame
    if priority_column and len(frame) * len(frame.columns) < 200_000:
        shown = frame.style.map(
            lambda label: _STYLE_BY_LABEL.get(label, ""), subset=[priority_column]
        ).format(_number, subset=list(frame.select_dtypes("float").columns))
    options: dict[str, Any] = {
        "key": key,
        "hide_index": True,
        "column_config": config,
        "height": height,
        "row_height": 28 if ctx.display.density is Density.COMPACT else 34,
        "alt": alt or None,
    }
    if not select:
        st.dataframe(shown, **options)
        return None
    event = st.dataframe(shown, on_select="rerun", selection_mode="single-row", **options)
    rows = event["selection"]["rows"]
    return rows[0] if rows and rows[0] < len(frame) else None


def alarm_table(
    ctx: Context, events: pd.DataFrame, key: str, *, height: int | str = "auto", brief: bool = False
) -> int | None:
    """Alarm events; returns the selected event's id."""
    limited = events.head(ctx.display.table_rows)
    assert ctx.snapshot is not None  # noqa: S101 - pages with alarms always have a snapshot
    frame = pd.DataFrame(
        {
            "Activated": ctx.local_column(limited["activated_at"]),
            "Tag": limited["alarm"],
            "Equipment": limited["equipment"],
            "Description": limited["description"],
            "Priority": limited["priority"].map(priority_label),
            "State": limited["state"].map(lambda state: AlarmState(state).short_label),
        }
    )
    if not brief:
        frame["Area"] = limited["area"]
        frame["Duration (s)"] = limited["duration_s"].round(1)
        frame["Acknowledged after (s)"] = limited["ack_s"].round(1)
    frame["Source"] = ctx.snapshot.origin.label.removesuffix(" data")
    row = data_table(
        ctx,
        frame,
        key,
        config=_widths(Tag=128, Equipment=84, Description=176, Priority=84, State=108, Source=78)
        | {"Activated": _SHORT_TIME if brief else _TIME},
        priority_column="Priority",
        height=height,
        select=True,
        alt="Alarm events, newest first",
    )
    return None if row is None else int(limited.iloc[row]["event_id"])


def detection_table(
    ctx: Context,
    detections: pd.DataFrame,
    key: str,
    *,
    height: int | str = "auto",
    with_type: bool = True,
) -> int | None:
    """Detections; returns the selected detection's id."""
    frame = pd.DataFrame(
        {
            "ID": detections["id"].map(detection_ref),
            "Type": detections["algorithm"].map(lambda item: DetectionAlgorithm(item).label),
            "Severity": detections["severity"].map(priority_label),
            "Subject": detections["subject"],
            "Started": ctx.local_column(detections["window_start"]),
            "Events": detections["event_count"],
            "Status": detections["ongoing"].map(lambda on: "Ongoing" if on else "Ended"),
        }
    )
    classes = detections["metrics"].map(standing_class)
    if len(classes) and classes.notna().all():  # a list of standing alarms only
        frame.insert(4, "Classification", classes)
    if not with_type:
        frame = frame.drop(columns="Type")
    row = data_table(
        ctx,
        frame,
        key,
        config=_widths(
            ID=62, Type=112, Severity=84, Subject=248, Classification=176, Events=58, Status=64
        )
        | {"Started": _SHORT_TIME},
        priority_column="Severity",
        height=height,
        select=True,
        alt="Detections, newest first",
    )
    return None if row is None else int(detections.iloc[row]["id"])


def correlation_table(
    ctx: Context, correlations: pd.DataFrame, key: str, *, height: int | str = "auto"
) -> int | None:
    """Correlations; returns the selected correlation's id."""
    frame = pd.DataFrame(
        {
            "ID": correlations["id"].map(correlation_ref),
            "Method": correlations["method"].map(lambda item: CorrelationMethod(item).label),
            "Finding": correlations["title"],
            "Strength": correlations["strength"],
            "Started": ctx.local_column(correlations["window_start"]),
            "Events": correlations["event_count"],
        }
    )
    if correlations["rank"].notna().any():
        ranks = [f"{rank}" if pd.notna(rank) else "–" for rank in correlations["rank"]]
        frame.insert(1, "Rank", ranks)
    row = data_table(
        ctx,
        frame,
        key,
        config={
            **_widths(ID=66, Rank=52, Method=190, Finding=420, Events=58),
            "Strength": st.column_config.ProgressColumn(
                format="%.2f",
                min_value=0,
                max_value=1,
                help="How closely the events are associated, 0 to 1. Not a probability of cause.",
            ),
            "Started": _TIME,
        },
        height=height,
        select=True,
        alt="Correlations: ranked candidates, then the strongest first",
    )
    return None if row is None else int(correlations.iloc[row]["id"])
