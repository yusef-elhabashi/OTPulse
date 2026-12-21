"""Reports: choose a period and format, then download."""

from __future__ import annotations

import streamlit as st

from otpulse.errors import OTPulseError
from otpulse.reporting.service import Report, ReportFormat, ReportRequest
from otpulse.ui.components.parts import facts, note, panel, text
from otpulse.ui.context import Context
from otpulse.ui.pages.common import require_data

_READY = "report_ready"


def render(ctx: Context) -> None:
    snapshot, period = require_data(ctx)
    scope = (snapshot.source_id, snapshot.revision, period, ctx.display.timezone)
    setup, contents = st.columns([1.3, 1])
    with setup, panel("report", "Create a report"):
        facts(
            [
                ("Data source", snapshot.name),
                ("Period", f"{ctx.local(period.start, False)} to {ctx.local(period.end, False)}"),
                ("Origin", snapshot.origin.label),
            ]
        )
        note("Change the data source or period in the top bar.")
        with st.form("report", border=False):
            title = st.text_input("Title", "Alarm performance report", max_chars=120)
            kind = st.segmented_control(
                "Format",
                list(ReportFormat),
                default=ReportFormat.PDF,
                required=True,
                format_func=lambda item: item.label,
            )
            if st.form_submit_button("Create report", type="primary"):
                st.session_state.pop(_READY, None)
                try:
                    with st.spinner("Creating the report"):
                        created = ctx.app.create_report(
                            ctx.actor,
                            ReportRequest(
                                source_id=snapshot.source_id,
                                period=period,
                                report_format=kind or ReportFormat.PDF,
                                timezone=ctx.display.timezone,
                                title=title,
                                author=ctx.actor.display_name,
                            ),
                        )
                    st.session_state[_READY] = (scope, created)
                except OTPulseError as error:
                    st.error(str(error))
        ready: tuple[object, Report] | None = st.session_state.get(_READY)
        if ready is not None and ready[0] == scope:  # never offer a report about other data
            report = ready[1]
            st.success(f"{report.file_name} is ready, {len(report.content) / 1024:,.0f} KB.")
            st.download_button(
                "Download",
                report.content,
                report.file_name,
                report.mime_type,
                icon=":material/download:",
                on_click="ignore",
            )
    with contents, panel("report_contents", "What a report contains"):
        text(
            "Key figures, the alarm trend, priorities, equipment ranking, detections and "
            "correlations with references to their evidence, a comparison with the period before, "
            "the thresholds used, and the limits of the data."
        )
        facts(
            [
                ("PDF", "For reading and printing. Lists the 20 most important results."),
                ("Excel", "Every result, evidence record and alarm on separate sheets."),
                ("CSV", "The same tables as individual files for other tools."),
            ],
            narrow=False,
        )
        note("Reports use the same calculations as the dashboard, so the figures match.")
