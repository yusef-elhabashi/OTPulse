"""Alarm Center: search, filter and inspect individual alarm events."""

from __future__ import annotations

import streamlit as st

from otpulse.alarms.queries import AlarmFilter, filter_alarms
from otpulse.analytics.kpis import active_at
from otpulse.domain.enums import AlarmState, Priority
from otpulse.errors import NotFoundError
from otpulse.reporting.content import alarm_table as alarm_export
from otpulse.reporting.csv_bundle import table_to_csv
from otpulse.ui.components.details import show_alarm
from otpulse.ui.components.parts import empty, panel
from otpulse.ui.components.tables import alarm_table, priority_label
from otpulse.ui.context import FOCUS_EVENT, Context
from otpulse.ui.pages.common import require_data

_STATES = {
    "Active": (AlarmState.ACTIVE_UNACK, AlarmState.ACTIVE_ACK),
    "Unacknowledged": (AlarmState.ACTIVE_UNACK, AlarmState.CLEARED_UNACK),
    "Acknowledged": (AlarmState.ACTIVE_ACK, AlarmState.CLEARED_ACK),
    "Cleared": (AlarmState.CLEARED_UNACK, AlarmState.CLEARED_ACK),
    "Clear not recorded": (AlarmState.ENDED_UNKNOWN,),
}


def render(ctx: Context) -> None:
    snapshot, period = require_data(ctx)
    focused = st.session_state.get(FOCUS_EVENT)
    if focused is not None:
        _focused_event(ctx, focused)

    events = snapshot.events
    with panel("filters"):
        search, priority, state, equipment, area = st.columns([2.2, 1.5, 1.8, 1.5, 1.3])
        wanted_states = state.multiselect("State", list(_STATES), placeholder="Any")
        wanted = AlarmFilter(
            search=search.text_input(
                "Search", placeholder="Tag, equipment or description", max_chars=100
            ),
            priorities=tuple(
                priority.multiselect(
                    "Priority",
                    list(Priority),
                    format_func=lambda item: priority_label(item.value),
                    placeholder="Any",
                )
            ),
            states=tuple({item for name in wanted_states for item in _STATES[name]}),
            equipment=tuple(
                equipment.multiselect(
                    "Equipment", sorted(events["equipment"].unique()), placeholder="Any"
                )
            ),
            areas=tuple(
                area.multiselect("Area", sorted(events["area"].unique()), placeholder="Any")
            ),
        )
    found = filter_alarms(events, period, wanted)
    active = len(active_at(found, snapshot.horizon)) if snapshot.horizon else 0
    shown = min(len(found), ctx.display.table_rows)
    limit_note = f", newest {shown:,} shown" if shown < len(found) else ""
    with panel("alarms"):
        title, export = st.columns([4, 1], vertical_alignment="center")
        title.html(
            f'<div class="op-head"><h3>{len(found):,} alarm events</h3>'
            f"<span>{active:,} active at the end of the data{limit_note}. "
            "Click a column to sort, a row to inspect.</span></div>"
        )
        if found.empty:
            empty("No alarms match", "Widen the period or remove a filter.")
            return
        export.download_button(
            "Download CSV",
            data=lambda: table_to_csv(alarm_export(found), ctx.zone),
            file_name="otpulse-alarms.csv",
            mime="text/csv",
            icon=":material/download:",
            width="stretch",
            on_click="ignore",
        )
        chosen = alarm_table(ctx, found, "alarm_center", height=430)
    if chosen is not None:
        with panel("alarm_detail"):
            show_alarm(ctx, chosen)


def _focused_event(ctx: Context, event_id: int) -> None:
    """An event opened from another page, shown above the list until it is closed."""
    with panel("focused_event"):
        try:
            show_alarm(ctx, event_id)
        except NotFoundError as error:
            st.warning(str(error))
        if st.button("Close", key="close_event", icon=":material/close:"):
            st.session_state.pop(FOCUS_EVENT, None)
            st.rerun()
