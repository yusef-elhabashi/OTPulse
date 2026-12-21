"""What every page needs: the user, the selected data and formatting in local time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot
from otpulse.application import Application
from otpulse.security.permissions import Actor, Permission
from otpulse.system.settings import DisplaySettings

FOCUS_EVENT, FOCUS_DETECTION, FOCUS_CORRELATION = "focus_event", "focus_detection", "focus_corr"
NEXT_SOURCE = "next_source"
"""Data source the top bar should select on the next run."""


@dataclass(frozen=True, slots=True)
class Context:
    app: Application
    actor: Actor
    display: DisplaySettings
    pages: dict[str, Any]
    snapshot: Snapshot | None
    period: Period | None

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.display.timezone)

    def can(self, permission: Permission) -> bool:
        return self.actor.can(permission)

    def local(self, moment: datetime | pd.Timestamp | None, seconds: bool = True) -> str:
        if moment is None or pd.isna(moment):
            return "–"
        pattern = "%d %b %Y, %H:%M:%S" if seconds else "%d %b %Y, %H:%M"
        return moment.astimezone(self.zone).strftime(pattern)

    def local_column(self, moments: pd.Series) -> pd.Series:
        """Local wall-clock times for a table column."""
        return moments.dt.tz_convert(self.display.timezone).dt.tz_localize(None)

    # --- moving between pages ---------------------------------------------------------

    def open_event(self, event_id: int) -> None:
        st.session_state[FOCUS_EVENT] = int(event_id)
        st.switch_page(self.pages["alarms"])

    def open_detection(self, detection_id: int) -> None:
        st.session_state[FOCUS_DETECTION] = int(detection_id)
        st.session_state.pop(FOCUS_CORRELATION, None)
        st.switch_page(self.pages["intelligence"])

    def open_correlation(self, correlation_id: int) -> None:
        st.session_state[FOCUS_CORRELATION] = int(correlation_id)
        st.session_state.pop(FOCUS_DETECTION, None)
        st.switch_page(self.pages["intelligence"])
