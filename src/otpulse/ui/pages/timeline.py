"""Event Timeline: follow what happened, in order, and what happened around it."""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import streamlit as st

from otpulse.alarms.queries import AlarmFilter, filter_alarms
from otpulse.analytics.frames import overlapping
from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot
from otpulse.domain.enums import CorrelationMethod, Priority
from otpulse.domain.references import correlation_ref
from otpulse.ui.components import charts
from otpulse.ui.components.parts import empty, note, panel
from otpulse.ui.components.tables import data_table, priority_label
from otpulse.ui.context import Context
from otpulse.ui.pages.common import require_data

_MAX_BARS = 600
_SPANS = {
    "15 min": timedelta(minutes=15),
    "1 hour": timedelta(hours=1),
    "6 hours": timedelta(hours=6),
    "24 hours": timedelta(hours=24),
    "Whole period": None,
}


def render(ctx: Context) -> None:
    snapshot, period = require_data(ctx)
    window, events = _choose_window(ctx, snapshot, period)
    with panel("timeline"):
        st.html(
            f'<div class="op-head"><h3>{len(events):,} alarm events</h3><span>'
            f"{ctx.local(window.start)} to {ctx.local(window.end)}</span></div>"
        )
        if events.empty:
            empty("No alarms in this window", "Move the window, or choose a longer one.")
            return
        if len(events) > _MAX_BARS:
            note(f"The chart shows the first {_MAX_BARS} events. Choose a shorter window for all.")
        assert snapshot.horizon is not None  # noqa: S101 - guaranteed with a period
        figure = charts.timeline_chart(
            events.head(_MAX_BARS), snapshot.horizon, ctx.display.timezone
        )
        low = pd.Timestamp(window.start).tz_convert(ctx.display.timezone).tz_localize(None)
        high = pd.Timestamp(window.end).tz_convert(ctx.display.timezone).tz_localize(None)
        figure.update_xaxes(range=[low, high])
        charts.show(figure, "timeline_chart", "Alarms per equipment over time")
    _sequence(ctx, snapshot, events)


def _choose_window(ctx: Context, snapshot: Snapshot, period: Period) -> tuple[Period, pd.DataFrame]:
    """Controls for the time window and filters. Returns the window's events, oldest first."""
    with panel("timeline_controls"):
        span_box, search_box, priority_box, area_box = st.columns([2.6, 1.8, 1.5, 1.5])
        label = span_box.segmented_control(
            "Window", list(_SPANS), default="6 hours", required=True, key="timeline_span"
        )
        wanted = AlarmFilter(
            search=search_box.text_input("Search", placeholder="Tag or description", max_chars=100),
            priorities=tuple(
                priority_box.multiselect(
                    "Priority",
                    list(Priority),
                    format_func=lambda item: priority_label(item.value),
                    placeholder="Any",
                )
            ),
            areas=tuple(
                area_box.multiselect(
                    "Area", sorted(snapshot.events["area"].unique()), placeholder="Any"
                )
            ),
        )
        window = _place_window(ctx, snapshot, period, _SPANS[label or "6 hours"])
    events = filter_alarms(snapshot.events, window, wanted).sort_values(
        ["activated_at", "event_id"]
    )
    return window, events


def _busiest(activated: pd.Series, starts: list[datetime], span: timedelta) -> datetime:
    """The window start with the most activations; the earliest one when several are equal."""
    times = activated.sort_values()
    first = times.searchsorted(pd.DatetimeIndex(starts))
    last = times.searchsorted(pd.DatetimeIndex([start + span for start in starts]))
    return starts[int(np.argmax(last - first))]


def _place_window(
    ctx: Context, snapshot: Snapshot, period: Period, span: timedelta | None
) -> Period:
    covered = period.covered(
        snapshot.events["activated_at"].iloc[0].to_pydatetime(), snapshot.horizon or period.end
    )
    if covered is None or span is None or span >= covered.length:
        return covered or period
    steps = int(covered.length / span) + (1 if covered.length % span else 0)
    starts = [covered.start + span * index for index in range(steps)]
    start = st.select_slider(
        "Window start",
        starts,
        value=_busiest(snapshot.events["activated_at"], starts, span),
        format_func=lambda moment: ctx.local(moment, False),
        key=f"timeline_start_{span}_{covered.start}",
        help="Starts at the busiest window of the selected period.",
    )
    return Period(start, min(start + span, covered.end + timedelta(seconds=1)))


def _sequence(ctx: Context, snapshot: Snapshot, events: pd.DataFrame) -> None:
    """The events as an ordered list, and everything close to the selected one."""
    listing, related = st.columns([1.5, 1])
    shown = events.head(ctx.display.table_rows)
    gaps = shown["activated_at"].diff().dt.total_seconds()
    with listing, panel("sequence", "Sequence", "Select an event to see what surrounds it"):
        frame = pd.DataFrame(
            {
                "Time": ctx.local_column(shown["activated_at"]),
                "After previous (s)": gaps.round(1),
                "Alarm": shown["alarm"],
                "Area": shown["area"],
                "Priority": shown["priority"].map(priority_label),
                "Description": shown["description"],
            }
        )
        row = data_table(
            ctx,
            frame,
            "timeline_sequence",
            config={"Time": st.column_config.DatetimeColumn(format="DD MMM, HH:mm:ss")},
            priority_column="Priority",
            height=420,
            select=True,
            alt="Alarm events in order of activation",
        )
    with related, panel("related", "Around the selected event"):
        if row is None:
            empty("No event selected", "Select an event in the sequence to compare it with others.")
            return
        _related(ctx, snapshot, shown.iloc[row])


def _related(ctx: Context, snapshot: Snapshot, chosen: pd.Series) -> None:
    minutes = st.slider("Minutes before and after", 1, 60, 5)
    margin = timedelta(minutes=minutes)
    times = snapshot.events["activated_at"]
    near = snapshot.events[
        times.between(chosen.activated_at - margin, chosen.activated_at + margin)
    ]
    near = near[near["event_id"] != chosen.event_id].sort_values("activated_at")

    def relation(row: pd.Series) -> str:
        if row.equipment_id == chosen.equipment_id:
            return "Same equipment"
        return "Same area" if row.area_id == chosen.area_id else "Other area"

    if near.empty:
        note(f"Nothing else activated within {minutes} minutes of {chosen.alarm}.")
    else:
        offsets = (near["activated_at"] - chosen.activated_at).dt.total_seconds()
        frame = pd.DataFrame(
            {
                "Offset (s)": offsets.round(1),
                "Alarm": near["alarm"],
                "Relation": near.apply(relation, axis=1),
                "Priority": near["priority"].map(priority_label),
            }
        )
        picked = data_table(
            ctx,
            frame,
            "timeline_related",
            priority_column="Priority",
            height=220,
            select=True,
            alt="Events near the selected one",
        )
        if picked is not None:
            ctx.open_event(int(near.iloc[picked]["event_id"]))
    if st.button("Open this event", icon=":material/open_in_new:"):
        ctx.open_event(int(chosen.event_id))
    moment = Period(chosen.activated_at, chosen.activated_at + timedelta(seconds=1))
    cited = overlapping(snapshot.correlations, moment)
    cited = cited[cited["method"] != CorrelationMethod.SEQUENCE.value]
    for item in cited.head(4).itertuples():
        label = f"{correlation_ref(item.id)}  {CorrelationMethod(item.method).label}"
        if st.button(label, key=f"tl_{item.id}", type="tertiary", icon=":material/link:"):
            ctx.open_correlation(item.id)
