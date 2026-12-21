"""Dashboard building blocks that can be checked without a browser."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from otpulse.analytics.period import Period
from otpulse.analytics.trends import Bucket, hour_profile, rate_series
from otpulse.ui.components import charts
from otpulse.ui.components.tables import _number
from otpulse.ui.pages.timeline import _busiest

START = datetime(2026, 1, 5, tzinfo=UTC)


@pytest.fixture
def events() -> pd.DataFrame:
    """One alarm per priority: cleared, still active, and with an unrecorded clear."""
    begin = pd.to_datetime([START + timedelta(hours=hour) for hour in range(4)], utc=True)
    end = pd.Series([begin[0] + timedelta(minutes=5), pd.NaT, pd.NaT, begin[3]])
    return pd.DataFrame(
        {
            "event_id": range(4),
            "activated_at": begin,
            "cleared_at": pd.to_datetime(end, utc=True),
            "state": ["CLEARED_ACK", "ACTIVE_UNACK", "ENDED_UNKNOWN", "CLEARED_UNACK"],
            "priority": ["CRITICAL", "HIGH", "MEDIUM", "LOW"],
            "equipment": ["P-101", "P-101", "T-201", "V-301"],
            "alarm": ["P-101 TRIP", "P-101 HI", "T-201 HI", "V-301 DEV"],
            "description": ["Trip", "High", "High", "Deviation"],
        }
    )


def test_the_timeline_draws_every_kind_of_alarm(events: pd.DataFrame) -> None:
    figure = charts.timeline_chart(events, START + timedelta(hours=5), "Europe/Berlin")
    bars = [trace for trace in figure.data if trace.type == "bar"]
    assert sum(len(trace.y) for trace in bars) == 3
    assert [trace.name for trace in figure.data][-1] == "Clear not recorded"
    still_active = next(trace for trace in bars if trace.name == "High")
    assert list(still_active.x) == [4 * 3_600_000]  # from 01:00 to the end of the data
    assert figure.layout.barcornerradius == 2


def test_every_other_chart_can_be_built(events: pd.DataFrame) -> None:
    period = Period(START, START + timedelta(hours=5))
    series = rate_series(events, period, period.end, Bucket.HOUR, "UTC")
    floods = pd.DataFrame(
        {
            "window_start": events["activated_at"][:1],
            "window_end": events["activated_at"][1:2].to_numpy(),
            "triggered_at": events["activated_at"][:1],
            "event_count": [4],
        }
    )
    floods["window_end"] = pd.to_datetime(floods["window_end"], utc=True)
    ranking = pd.DataFrame(
        {"equipment": ["P-101"], "critical": [1], "high": [1], "medium": [0], "low": [0]}
    )
    figures = [
        charts.trend_chart(series, series, floods, 60, Bucket.HOUR, "UTC"),
        charts.priority_chart({"HIGH": 3}),
        charts.priority_trend(series, Bucket.HOUR),
        charts.hour_heatmap(hour_profile(events, period, "UTC")),
        charts.duration_chart(pd.Series([5.0, 400.0]), "Alarms"),
        charts.equipment_chart(ranking),
    ]
    assert all(len(figure.data) for figure in figures)


def test_numbers_are_short_and_missing_ones_are_marked() -> None:
    assert _number(414.6) == "414.6"
    assert _number(1044.7) == "1,044.7"
    assert _number(7.25) == "7.25"
    assert _number(float("nan")) == "–"


def test_the_timeline_opens_at_the_busiest_window() -> None:
    hours = [0, 0.5, 6, 6.2, 6.9, 12]
    activated = pd.Series(pd.to_datetime([START + timedelta(hours=h) for h in hours], utc=True))
    span = timedelta(hours=1)
    starts = [START + span * index for index in range(13)]
    assert _busiest(activated, starts, span) == START + 6 * span
    assert _busiest(activated[:1], starts, span) == START  # the first of several equal windows


def test_hundreds_of_floods_are_drawn_quickly(events: pd.DataFrame) -> None:
    period = Period(START, START + timedelta(hours=5))
    series = rate_series(events, period, period.end, Bucket.HOUR, "UTC")
    begin = pd.Series(pd.date_range(START, periods=400, freq="30s"))
    floods = pd.DataFrame(
        {
            "window_start": begin,
            "window_end": begin + timedelta(seconds=10),
            "triggered_at": begin,
            "event_count": 10,
        }
    )
    began = time.perf_counter()
    figure = charts.trend_chart(series, None, floods, 1, Bucket.HOUR, "UTC")
    assert time.perf_counter() - began < 5  # took over 40 s when each was added on its own
    assert len(figure.layout.shapes) == 401  # the floods and the threshold line
    assert figure.layout.shapes[0].x1 == (START + timedelta(seconds=10)).replace(tzinfo=None)
