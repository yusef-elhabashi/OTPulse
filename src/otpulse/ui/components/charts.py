"""Plotly figures. Every figure shares one layout, and every colour has one meaning."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from otpulse.analytics.trends import Bucket
from otpulse.domain.enums import AlarmState, Priority

PANEL, GRID, LINE = "#0F1C28", "#1B2E3D", "#2A4456"
TEXT, SECONDARY, MUTED = "#E6EDF3", "#A9B8C6", "#8296A8"
TEAL, AMBER = "#1FA5A0", "#D98A1F"
PRIORITY_COLOR = {
    "CRITICAL": "#E5484D",
    "HIGH": "#D98A1F",
    "MEDIUM": "#4F8CE8",
    "LOW": "#8A9BAB",
}
"""Checked for colour-blind separation and contrast on the panel colour."""
TEAL_SCALE = [
    [0, "#122230"],
    [0.25, "#17494F"],
    [0.5, "#1A7573"],
    [0.75, "#1FA5A0"],
    [1, "#8FE3DD"],
]
FONT = "Segoe UI Variable Text, Segoe UI, system-ui, sans-serif"


def show(figure: go.Figure, key: str, alt: str, **options: Any) -> Any:
    """Render a figure with the shared configuration and a text alternative."""
    return st.plotly_chart(
        figure,
        key=key,
        theme=None,
        alt=alt,
        config={"displayModeBar": False, "responsive": True},
        **options,
    )


def _layout(figure: go.Figure, height: int, *, barcornerradius: int = 3, **extra: Any) -> go.Figure:
    figure.update_layout(
        height=height,
        margin={"l": 8, "r": 8, "t": 8, "b": 8},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": FONT, "size": 12.5, "color": SECONDARY},
        hoverlabel={
            "bgcolor": "#162735",
            "bordercolor": LINE,
            "font": {"family": FONT, "size": 12.5, "color": TEXT},
        },
        legend={
            "orientation": "h",
            "x": 0,
            "y": 1.02,
            "yanchor": "bottom",
            "font": {"color": SECONDARY},
        },
        bargap=0.25,
        barcornerradius=barcornerradius,
        **extra,
    )
    figure.update_xaxes(gridcolor=GRID, linecolor=LINE, zeroline=False, automargin=True)
    figure.update_yaxes(gridcolor=GRID, zeroline=False, automargin=True, rangemode="tozero")
    return figure


def _naive(moments: pd.Series) -> pd.Series:
    """Drop the timezone: Plotly shows the wall-clock time it is given."""
    return moments.dt.tz_localize(None)


def threshold_is_readable(series: pd.DataFrame, threshold: float) -> bool:
    """Whether drawing the threshold leaves the data itself readable."""
    return threshold <= 4 * max(float(series["per_hour"].max()), 1.0)


def trend_chart(
    series: pd.DataFrame,
    previous: pd.DataFrame | None,
    floods: pd.DataFrame,
    threshold: float,
    bucket: Bucket,
    timezone: str,
) -> go.Figure:
    """Alarm rate over time with the flood threshold, flood periods and the previous period."""
    figure = go.Figure()
    start = _naive(series["start"])
    # All at once: adding shapes one by one takes quadratic time, many seconds for a year of data.
    figure.update_layout(
        shapes=[
            {
                "type": "rect",
                "yref": "y domain",
                "x0": row.window_start.tz_convert(timezone).tz_localize(None),
                "x1": row.window_end.tz_convert(timezone).tz_localize(None),
                "y0": 0,
                "y1": 1,
                "fillcolor": AMBER,
                "opacity": 0.22,
                "line": {"width": 0},
            }
            for row in floods.itertuples()
        ]
    )
    if previous is not None and len(previous):
        size = min(len(previous), len(series))
        figure.add_scatter(
            x=start[:size],
            y=previous["per_hour"][:size],
            name="Previous period",
            mode="lines",
            line={"color": "#5F7486", "width": 1.5},
            hovertemplate="%{y:.2f}/h",
        )
    figure.add_scatter(
        x=start,
        y=series["per_hour"],
        name="Alarms per hour",
        mode="lines",
        line={"color": TEAL, "width": 2},
        fill="tozeroy",
        fillcolor="rgba(31,165,160,0.10)",
        customdata=series["alarms"],
        hovertemplate="%{y:.2f}/h, %{customdata} alarms",
    )
    if threshold_is_readable(series, threshold):
        figure.add_hline(
            y=threshold,
            line={"color": SECONDARY, "width": 1.5, "dash": "6px,4px"},
            annotation={
                "text": f"Flood threshold {threshold:g}/h",
                "font": {"color": SECONDARY, "size": 12},
                "yanchor": "bottom",
            },
            annotation_position="top right",
        )
    if len(floods):
        # At the moment the flood began, on the line. The start of its hour could be far off.
        moments = _naive(floods["triggered_at"].dt.tz_convert(timezone))
        ticks = start.astype("datetime64[us]").astype("int64")
        figure.add_scatter(
            x=moments,
            y=np.interp(
                moments.astype("datetime64[us]").astype("int64"), ticks, series["per_hour"]
            ),
            name="Alarm flood",
            mode="markers",
            marker={
                "symbol": "triangle-up",
                "size": 13,
                "color": AMBER,
                "line": {"color": PANEL, "width": 2},
            },
            customdata=floods["event_count"],
            hovertemplate="%{customdata} alarms in the flood",
        )
    _layout(figure, 290, hovermode="x unified", showlegend=True)
    figure.update_xaxes(showgrid=False, hoverformat="%a %d %b %Y, %H:%M")
    figure.update_yaxes(title={"text": f"Alarms per hour, by {bucket.label.lower()}"})
    return figure


def priority_chart(counts: dict[str, int]) -> go.Figure:
    """Alarms per priority, most urgent first."""
    total = sum(counts.values()) or 1
    names = [item.value for item in Priority]
    figure = go.Figure(
        go.Bar(
            y=[Priority(name).label for name in names],
            x=[counts.get(name, 0) for name in names],
            orientation="h",
            width=0.5,
            marker={"color": [PRIORITY_COLOR[name] for name in names]},
            text=[f"{counts.get(name, 0):,}" for name in names],
            textposition="outside",
            textfont={"color": TEXT, "size": 13},
            cliponaxis=False,
            customdata=[100 * counts.get(name, 0) / total for name in names],
            hovertemplate="%{y}: %{x:,} alarms, %{customdata:.1f}%<extra></extra>",
        )
    )
    _layout(figure, 250, showlegend=False)
    figure.update_layout(margin={"l": 8, "r": 46, "t": 8, "b": 8})
    figure.update_yaxes(autorange="reversed", showgrid=False, tickfont={"color": TEXT, "size": 13})
    figure.update_xaxes(showticklabels=False, showgrid=False)
    return figure


def priority_trend(series: pd.DataFrame, bucket: Bucket) -> go.Figure:
    """Alarms per bucket, stacked by priority."""
    figure = go.Figure()
    start = _naive(series["start"])
    for item in reversed(Priority):
        figure.add_bar(
            x=start,
            y=series[item.value],
            name=item.label,
            marker={
                "color": PRIORITY_COLOR[item.value],
                "line": {"color": PANEL, "width": 1 if len(series) <= 90 else 0},
            },
            hovertemplate="%{y:,}",
        )
    _layout(figure, 320, barmode="stack", hovermode="x unified", showlegend=True)
    figure.update_layout(legend={"traceorder": "reversed"}, barcornerradius=0)
    figure.update_xaxes(showgrid=False, hoverformat="%a %d %b %Y, %H:%M")
    figure.update_yaxes(title={"text": f"Alarms per {bucket.label.lower()}"})
    return figure


def hour_heatmap(profile: pd.DataFrame) -> go.Figure:
    """Alarms by weekday and hour of day."""
    figure = go.Figure(
        go.Heatmap(
            z=profile.to_numpy(),
            x=[f"{hour:02d}" for hour in profile.columns],
            y=list(profile.index),
            colorscale=TEAL_SCALE,
            xgap=2,
            ygap=2,
            colorbar={"title": {"text": "Alarms"}, "thickness": 10, "outlinewidth": 0},
            hovertemplate="%{y} %{x}:00, %{z:,} alarms<extra></extra>",
        )
    )
    _layout(figure, 280)
    figure.update_xaxes(showgrid=False, type="category", title={"text": "Hour of day"})
    figure.update_yaxes(showgrid=False, autorange="reversed")
    return figure


_DURATION_EDGES = [0, 10, 30, 60, 300, 900, 1800, 3600, 14_400, 86_400, np.inf]
_DURATION_LABELS = [
    "under 10 s", "10–30 s", "30–60 s", "1–5 min", "5–15 min", "15–30 min", "30–60 min", "1–4 h",
    "4–24 h", "over 24 h",
]  # fmt: skip


def duration_chart(seconds: pd.Series, title: str) -> go.Figure:
    """How many alarms lasted how long."""
    groups = pd.cut(seconds.dropna(), _DURATION_EDGES, labels=_DURATION_LABELS, right=False)
    counts = groups.value_counts().reindex(_DURATION_LABELS, fill_value=0)
    figure = go.Figure(
        go.Bar(
            x=_DURATION_LABELS,
            y=counts,
            marker={"color": TEAL},
            hovertemplate="%{x}: %{y:,} alarms<extra></extra>",
        )
    )
    _layout(figure, 280, showlegend=False)
    figure.update_xaxes(showgrid=False, tickangle=-35)
    figure.update_yaxes(title={"text": title})
    return figure


def equipment_chart(ranking: pd.DataFrame) -> go.Figure:
    """Alarms per equipment, stacked by priority."""
    figure = go.Figure()
    for item in Priority:
        figure.add_bar(
            y=ranking["equipment"],
            x=ranking[item.value.lower()],
            name=item.label,
            orientation="h",
            marker={"color": PRIORITY_COLOR[item.value], "line": {"color": PANEL, "width": 1.5}},
            hovertemplate="%{x:,}",
        )
    _layout(figure, max(220, 30 * len(ranking) + 70), barmode="stack", hovermode="y unified")
    figure.update_layout(barcornerradius=0, bargap=0.4)
    figure.update_yaxes(autorange="reversed", showgrid=False, tickfont={"color": TEXT})
    figure.update_xaxes(title={"text": "Alarms"})
    return figure


def timeline_chart(
    events: pd.DataFrame, horizon: datetime, timezone: str, *, by: str = "equipment"
) -> go.Figure:
    """Each alarm as a bar from activation to clear, one lane per ``by`` value.

    Alarms that are still active run to the end of the data. Alarms whose clear was never
    recorded are drawn as a hollow marker, because their length is unknown.
    """
    figure = go.Figure()
    local = events.assign(
        begin=_naive(events["activated_at"].dt.tz_convert(timezone)),
        finish=_naive(events["cleared_at"].fillna(pd.Timestamp(horizon)).dt.tz_convert(timezone)),
    )
    unknown = local["state"] == AlarmState.ENDED_UNKNOWN.value
    lanes = list(dict.fromkeys(local.sort_values("activated_at")[by]))
    for item in Priority:
        chosen = local[(local["priority"] == item.value) & ~unknown]
        if chosen.empty:
            continue
        milliseconds = (chosen["finish"] - chosen["begin"]).dt.total_seconds() * 1000
        figure.add_bar(
            base=chosen["begin"],
            x=milliseconds,
            y=chosen[by],
            orientation="h",
            name=item.label,
            width=0.55,
            marker={"color": PRIORITY_COLOR[item.value], "opacity": 0.45},
            customdata=chosen[["alarm", "description"]],
            hovertemplate="%{customdata[0]}<br>%{customdata[1]}<br>%{base|%d %b %H:%M:%S}"
            "<extra></extra>",
            showlegend=False,
        )
        figure.add_scatter(
            x=chosen["begin"],
            y=chosen[by],
            mode="markers",
            name=item.label,
            # No outline: in a chattering episode it would cover the neighbouring markers.
            marker={"color": PRIORITY_COLOR[item.value], "size": 9},
            customdata=chosen[["alarm", "description"]],
            hovertemplate="%{customdata[0]}<br>%{customdata[1]}<br>%{x|%d %b %H:%M:%S}"
            "<extra></extra>",
        )
    if unknown.any():
        chosen = local[unknown]
        figure.add_scatter(
            x=chosen["begin"],
            y=chosen[by],
            mode="markers",
            name="Clear not recorded",
            marker={"symbol": "circle-open", "color": SECONDARY, "size": 9},
            customdata=chosen[["alarm"]],
            hovertemplate="%{customdata[0]}<br>%{x|%d %b %H:%M:%S}<extra></extra>",
        )
    _layout(figure, max(220, 26 * len(lanes) + 90), barmode="overlay", barcornerradius=2)
    figure.update_xaxes(type="date")
    figure.update_yaxes(
        categoryorder="array",
        categoryarray=lanes[::-1],
        showgrid=True,
        rangemode="normal",
        tickfont={"color": TEXT},
    )
    return figure
