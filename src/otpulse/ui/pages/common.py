"""States shared by several pages."""

from __future__ import annotations

import streamlit as st

from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot
from otpulse.security.permissions import Permission
from otpulse.ui.components.parts import empty, panel
from otpulse.ui.context import NEXT_SOURCE, Context


def require_data(ctx: Context) -> tuple[Snapshot, Period]:
    """The loaded data. Without any, explain how to get some and stop the page."""
    if ctx.snapshot is None or ctx.period is None:
        _explain_missing_data(ctx)
        st.stop()
    return ctx.snapshot, ctx.period


def _explain_missing_data(ctx: Context) -> None:
    with panel("no_data"):
        running = ctx.snapshot is not None and ctx.app.simulator.status().state.is_active
        if running:
            empty("Waiting for the first alarm", "The simulation is running. This page updates.")
        elif ctx.can(Permission.IMPORT_DATA):
            empty(
                "No alarm data yet",
                "Import an alarm log from your SCADA system, or run a simulated plant week to "
                "see how OTPulse works.",
            )
            _, first, second, _ = st.columns([2, 1.5, 1.5, 2])
            if first.button("Import a log", icon=":material/upload_file:", width="stretch"):
                st.switch_page(ctx.pages["imports"])
            if second.button(
                "Simulate a plant week",
                type="primary",
                icon=":material/play_arrow:",
                width="stretch",
            ):
                with st.spinner("Simulating seven days"):
                    st.session_state[NEXT_SOURCE] = ctx.app.simulate_instantly(
                        ctx.actor, "plant_week", 42
                    )
                st.rerun()
        else:
            empty("No alarm data yet", "An engineer or administrator can import an alarm log.")
