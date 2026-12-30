"""Intelligence Center: every detection and correlation, with its reasoning and evidence."""

from __future__ import annotations

import streamlit as st

from otpulse.analytics.frames import overlapping
from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot
from otpulse.domain.enums import CorrelationMethod, DetectionAlgorithm
from otpulse.domain.references import correlation_ref, detection_ref
from otpulse.errors import OTPulseError
from otpulse.security.permissions import Permission
from otpulse.ui.components.details import show_correlation, show_detection
from otpulse.ui.components.parts import empty, note, panel
from otpulse.ui.components.tables import correlation_table, detection_table
from otpulse.ui.context import FOCUS_CORRELATION, FOCUS_DETECTION, Context
from otpulse.ui.pages.common import require_data


def _logic(snapshot: Snapshot) -> dict[DetectionAlgorithm, str]:
    """How each pattern is recognised, with the thresholds that were actually used."""
    p = snapshot.detection_params
    return {
        DetectionAlgorithm.ALARM_FLOOD: (
            f"A flood starts when {p.flood.start_count} alarms activate within "
            f"{p.flood.window_minutes:g} minutes and ends when the count falls below "
            f"{p.flood.end_count}. The first-out is the first alarm in it that is neither "
            "chattering nor standing. It must come before the threshold is reached, or start a "
            "flood of its own."
        ),
        DetectionAlgorithm.CHATTERING: (
            f"An alarm chatters when it activates {p.chattering.min_activations} times within "
            f"{p.chattering.window_seconds:g} seconds and clears each time in between."
        ),
        DetectionAlgorithm.STANDING: (
            f"An alarm is standing once it has been active for {p.standing.min_hours:g} hours "
            "without a break. Active alarms are judged at the end of the data. The classification "
            "repeats what the log says about suppression or maintenance, and is never guessed."
        ),
        DetectionAlgorithm.REPEATED: (
            f"An alarm is repeated when it returns {p.repeated.min_occurrences} times within "
            f"{p.repeated.window_minutes:g} minutes. Activations less than "
            f"{p.repeated.merge_seconds:g} seconds apart count once."
        ),
        DetectionAlgorithm.BURST: (
            f"A burst is {p.burst.min_activations} activations of at least "
            f"{p.burst.min_distinct_alarms} different alarms within "
            f"{p.burst.window_seconds:g} seconds."
        ),
        DetectionAlgorithm.THRESHOLD: (
            "Rules that your engineers defined under Settings, Threshold rules."
        ),
    }


def render(ctx: Context) -> None:
    snapshot, period = require_data(ctx)
    _toolbar(ctx, snapshot)
    if not _focused(ctx):
        _sections(ctx, snapshot, period)


def _toolbar(ctx: Context, snapshot: Snapshot) -> None:
    info, action = st.columns([4, 1], vertical_alignment="center")
    when = ctx.local(snapshot.analysed_at) if snapshot.analysed_at else "never"
    with info:
        note(f"Last analysis: {when}. Results always come from recorded events, with evidence.")
    if ctx.can(Permission.RUN_ANALYSIS) and action.button(
        "Run analysis again",
        icon=":material/refresh:",
        width="stretch",
        help="Applies the current thresholds and rules.",
    ):
        try:
            with st.spinner("Analysing"):
                summary = ctx.app.analyse(ctx.actor, snapshot.source_id)
        except OTPulseError as error:
            st.error(str(error))
        else:
            st.toast(f"{summary.detections} detections, {summary.correlations} correlations")
            st.rerun()


def _focused(ctx: Context) -> bool:
    """A result opened from another page, shown on its own until it is closed."""
    detection = st.session_state.get(FOCUS_DETECTION)
    correlation = st.session_state.get(FOCUS_CORRELATION)
    if detection is None and correlation is None:
        return False
    label = detection_ref(detection) if detection is not None else correlation_ref(correlation)
    if st.button("All results", key="close_result", icon=":material/arrow_back:", help=label):
        st.session_state.pop(FOCUS_DETECTION, None)
        st.session_state.pop(FOCUS_CORRELATION, None)
        st.rerun()
    with panel("focused_result"):
        if detection is not None:
            show_detection(ctx, detection, "focus")
        else:
            show_correlation(ctx, correlation, "focus")
    return True


def _sections(ctx: Context, snapshot: Snapshot, period: Period) -> None:
    detections = overlapping(snapshot.detections, period)
    correlations = overlapping(snapshot.correlations, period)
    logic = _logic(snapshot)
    names = {
        DetectionAlgorithm.ALARM_FLOOD: "Alarm floods",
        DetectionAlgorithm.CHATTERING: "Chattering",
        DetectionAlgorithm.STANDING: "Standing alarms",
        DetectionAlgorithm.REPEATED: "Repeated alarms",
        DetectionAlgorithm.BURST: "Bursts",
        DetectionAlgorithm.THRESHOLD: "Threshold rules",
    }
    groups = {item: detections[detections["algorithm"] == item.value] for item in names}
    labels = [f"{names[item]} ({len(group)})" for item, group in groups.items()]
    tabs = st.tabs([*labels, f"Event correlation ({len(correlations)})"])
    for tab, (algorithm, found) in zip(tabs, groups.items(), strict=False):
        with tab:
            key = algorithm.value.lower()
            with panel(f"list_{key}"):
                note(logic[algorithm])
                if found.empty:
                    empty("Nothing detected", "No event pattern met the threshold in this period.")
                    continue
                height = min(320, 38 + 35 * len(found))
                chosen = detection_table(ctx, found, f"list_{key}", height=height, with_type=False)
            with panel(f"detail_{key}"):
                first = int(found.iloc[0]["id"])
                show_detection(ctx, first if chosen is None else chosen, f"detail_{key}")
    with tabs[-1]:
        _correlations(ctx, correlations)


def _correlations(ctx: Context, correlations) -> None:
    with panel("list_correlation"):
        note(
            "Events are associated by time, shared equipment, shared area or a recurring order. "
            "Strength runs from 0 to 1 and combines closeness in time, shared assets and "
            "recurrence. Candidates are ranked by strength and number of alarms. Correlation is "
            "not proof of cause."
        )
        if correlations.empty:
            empty("No related events", "No events were close enough to associate in this period.")
            return
        method = st.segmented_control(
            "Method",
            list(CorrelationMethod),
            format_func=lambda item: (
                f"{item.label} ({(correlations['method'] == item.value).sum()})"
            ),
            label_visibility="collapsed",
            key="correlation_method",
        )
        shown = correlations
        if method is not None:
            shown = correlations[correlations["method"] == method.value]
        if shown.empty:
            empty("None of this kind", "Choose another method.")
            return
        height = min(360, 38 + 35 * len(shown))
        chosen = correlation_table(ctx, shown, f"correlations_{method}", height=height)
    with panel("detail_correlation"):
        first = int(shown.iloc[0]["id"])
        show_correlation(ctx, first if chosen is None else chosen, "correlation")
