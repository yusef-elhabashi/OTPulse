"""The frame around every page: sidebar, top bar, data and period selection, live updates."""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum
from html import escape
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import streamlit as st

from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot
from otpulse.application import Application
from otpulse.db.models import DataSource
from otpulse.domain.enums import DataOrigin
from otpulse.errors import InputError, OTPulseError
from otpulse.security.permissions import Actor, Permission
from otpulse.simulator.service import RunState
from otpulse.system.settings import DisplaySettings
from otpulse.ui.components.icons import svg_image
from otpulse.ui.components.parts import status_dot
from otpulse.ui.context import NEXT_SOURCE, Context
from otpulse.version import __version__

ASSETS = Path(__file__).parent / "assets"
_SOURCE, _PRESET = "scope_source", "scope_preset"


class Preset(StrEnum):
    """Periods count back from the end of the data, not from today."""

    DAY = "Last 24 hours"
    WEEK = "Last 7 days"
    MONTH = "Last 30 days"
    ALL = "All data"
    CUSTOM = "Custom"


@st.cache_resource(max_entries=3, show_spinner="Loading alarm data")
def _load_snapshot(_app: Application, source_id: int, _revision: int, revision: int) -> Snapshot:
    """Shared, read-only snapshot. The revision in the key makes new data load at once."""
    del revision
    return _app.snapshot(source_id)


def sidebar(app: Application, actor: Actor, pages: dict[str, Any], current: Any) -> None:
    with st.sidebar:
        logo = svg_image((ASSETS / "logo.svg").read_text(encoding="utf-8"), "OTPulse", 158, 34)
        st.html(f'<div class="op-logo">{logo}</div>')
        for name, page in pages.items():
            here = page.url_path == current.url_path
            with st.container(key="nav_current" if here else f"nav_{name}"):
                st.page_link(page, width="stretch")
        with st.container(key="sidebar_foot"):
            status = app.simulator.status()
            mode = {
                RunState.RUNNING: "Simulation running",
                RunState.PAUSED: "Simulation paused",
            }.get(status.state, "Analysis")
            st.html(
                f'<div class="op-foot"><b>{escape(actor.display_name)}</b>{actor.role.label}'
                f"<dl><dt>Mode</dt><dd>{mode}</dd><dt>Version</dt><dd>{__version__}</dd></dl></div>"
            )


def top_bar(
    app: Application,
    actor: Actor,
    display: DisplaySettings,
    pages: dict[str, Any],
    title: str,
) -> Context:
    """Draw the header and return the page context for the chosen data and period."""
    sources = app.data_sources()
    with st.container(key="topbar"):
        left, source_box, period_box, refresh_box, user_box = st.columns(
            [5.6, 2.3, 1.7, 0.6, 1.5], vertical_alignment="center", gap="small"
        )
        heading = left.empty()
        source = _choose_source(sources, source_box)
        snapshot = (
            _load_snapshot(app, source.id, source.revision, source.revision) if source else None
        )
        period = _choose_period(snapshot, display, period_box)
        with refresh_box:
            if st.button(
                "", key="refresh", icon=":material/refresh:", help="Reload data", width="stretch"
            ):
                _load_snapshot.clear()
                st.rerun()
        with user_box:
            _user_menu(app, actor)
        ctx = Context(app, actor, display, pages, snapshot, period)
        heading.html(_heading(ctx, title))
    # Always present: if it only existed during a run, starting one would move everything below
    # it, and Streamlit would reset the page's tabs.
    with st.container(key="live_updates"):
        if source:
            _live_updates(ctx, source.id, source.revision)
    return ctx


def _choose_source(sources: list[DataSource], box: Any) -> DataSource | None:
    by_id = {item.id: item for item in sources}
    if not by_id:
        return None
    wanted = st.session_state.pop(NEXT_SOURCE, None)
    if wanted in by_id:
        st.session_state[_SOURCE] = wanted
    elif st.session_state.get(_SOURCE) not in by_id:
        imported = [item.id for item in sources if item.origin is not DataOrigin.SIMULATED]
        st.session_state[_SOURCE] = imported[0] if imported else sources[0].id
    chosen = box.selectbox(
        "Data source",
        list(by_id),
        key=_SOURCE,
        format_func=lambda key: by_id[key].name,
        label_visibility="collapsed",
        help="Imported and simulated data are always kept apart.",
    )
    return by_id[chosen]


def _choose_period(snapshot: Snapshot | None, display: DisplaySettings, box: Any) -> Period | None:
    full = snapshot.full_period() if snapshot else None
    if full is None:
        return None
    preset = Preset(st.session_state.get(_PRESET) or Preset.WEEK)
    with box.popover(preset.value, icon=":material/date_range:", width="stretch"):
        preset = Preset(
            st.radio("Period", list(Preset), index=list(Preset).index(preset), key=_PRESET)
        )
        st.caption("Periods count back from the last record in the data.")
        if preset is Preset.CUSTOM:
            return _custom_period(full, ZoneInfo(display.timezone), snapshot.source_id)
    if preset is Preset.ALL:
        return full
    length = {
        Preset.DAY: timedelta(days=1),
        Preset.WEEK: timedelta(days=7),
        Preset.MONTH: timedelta(days=30),
    }[preset]
    return Period(full.end - length, full.end)


def _custom_period(full: Period, zone: ZoneInfo, source_id: int) -> Period:
    scope = f"{source_id}_{zone.key}"  # another source or timezone starts from its own dates
    begin = st.datetime_input(
        f"From ({zone.key})",
        full.start.astimezone(zone).replace(tzinfo=None),
        key=f"scope_from_{scope}",
    )
    end = st.datetime_input(
        f"To ({zone.key})",
        (full.end + timedelta(minutes=1)).astimezone(zone).replace(tzinfo=None, second=0),
        key=f"scope_to_{scope}",
    )
    if not isinstance(begin, datetime) or not isinstance(end, datetime):
        return full
    try:
        return Period(begin.replace(tzinfo=zone), end.replace(tzinfo=zone))
    except InputError as error:
        st.error(str(error))
        return full


def _heading(ctx: Context, title: str) -> str:
    """Page title with measured status: database, simulator, data origin and period."""
    health = ctx.app.health()
    chips = [
        status_dot("ok", "Database connected")
        if health.database_ok
        else status_dot("bad", f"Database error: {health.database_detail}")
    ]
    run = ctx.app.simulator.status()
    if run.state.is_active:
        label = "Simulation paused" if run.state is RunState.PAUSED else "Simulation running"
        chips.append(status_dot("warn", f"{label}, {run.progress:.0%}"))
    if ctx.snapshot:
        simulated = ctx.snapshot.origin is DataOrigin.SIMULATED
        chips.append(
            f'<span class="op-origin {"simulated" if simulated else ""}">'
            f"{escape(ctx.snapshot.origin.label)}</span>"
        )
    if ctx.period:
        chips.append(
            f"<span>{ctx.local(ctx.period.start, False)} to {ctx.local(ctx.period.end, False)} "
            f"({escape(ctx.display.timezone)})</span>"
        )
    return f'<h1 class="op-title">{escape(title)}</h1><div class="op-chips">{"".join(chips)}</div>'


def _user_menu(app: Application, actor: Actor) -> None:
    with st.popover(actor.username, icon=":material/account_circle:", width="stretch"):
        st.markdown(f"**{actor.role.label}**")
        # Plain links stay in this tab. A link button opens a second one, and after signing out
        # the first would keep showing alarm data.
        st.html(
            '<nav class="op-links"><a href="/auth/password" target="_self">Change password</a>'
            '<a href="/auth/sign-out" target="_self">Sign out</a></nav>'
        )
        run = app.simulator.status()
        if run.state.is_active and actor.can(Permission.RUN_SIMULATION):
            st.divider()
            simulation_controls(app, actor, "menu")


def simulation_controls(app: Application, actor: Actor, key: str) -> None:
    """Pause, resume and stop, for wherever a running simulation is shown."""
    run = app.simulator.status()
    first, second = st.columns(2)
    try:
        if run.state is RunState.RUNNING:
            if first.button("Pause", key=f"{key}_pause", icon=":material/pause:", width="stretch"):
                app.pause_simulation(actor)
                st.rerun()
        elif run.state is RunState.PAUSED and first.button(
            "Resume", key=f"{key}_resume", icon=":material/play_arrow:", width="stretch"
        ):
            app.resume_simulation(actor)
            st.rerun()
        if second.button("Stop", key=f"{key}_stop", icon=":material/stop:", width="stretch"):
            app.stop_simulation(actor)
            st.rerun()
    except OTPulseError as error:
        st.warning(str(error))


def _live_updates(ctx: Context, source_id: int, shown_revision: int) -> None:
    """While a simulation writes, redraw the page when its data has changed."""
    run = ctx.app.simulator.status()
    if not run.state.is_active:
        return

    @st.fragment(run_every=2.0)
    def watch() -> None:
        latest = ctx.app.data_source(source_id)
        now = ctx.app.simulator.status()
        if now.state is not run.state or (latest and latest.revision != shown_revision):
            st.rerun()

    watch()
