"""KPI values are checked against numbers worked out by hand."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from otpulse.analytics.equipment import rank_equipment
from otpulse.analytics.frames import detections_frame, events_frame
from otpulse.analytics.kpis import KpiStatus, compute_kpis
from otpulse.analytics.period import Period
from otpulse.analytics.trends import Bucket, compare_periods, hour_profile, rate_series
from otpulse.domain.enums import AlarmState, DetectionAlgorithm, Priority
from tests.factories import T0, EventFactory, at

HOUR, DAY = 3600, 86_400


@pytest.fixture
def event() -> EventFactory:
    return EventFactory()


def frame(events) -> pd.DataFrame:
    return events_frame(
        [asdict(item) | {"equipment_type": "PUMP", "acknowledged_by": None} for item in events]
    )


def found(algorithm: DetectionAlgorithm, start: float, end: float, **extra) -> dict:
    """A detection row lasting from ``start`` to ``end`` seconds after T0."""
    base = {
        "id": 1,
        "severity": "HIGH",
        "subject": "x",
        "definition_id": 1,
        "equipment_id": 1,
        "area_id": 1,
        "ongoing": False,
        "event_count": 1,
        "explanation": "",
        "metrics": {},
        "thresholds": {},
        "detected_at": T0,
        "triggered_at": at(start),
        "algorithm": algorithm,
        "window_start": at(start),
        "window_end": at(end),
    }
    return base | extra


NONE = detections_frame([])


def test_average_rate_uses_the_hours_covered_by_data(event: EventFactory) -> None:
    events = frame([event(i * HOUR / 2, 60) for i in range(48)])
    kpis = compute_kpis(events, NONE, Period(T0, at(DAY)), horizon=at(DAY))
    assert kpis["total_events"].value == 48
    assert kpis["average_rate"].value == pytest.approx(2.0)
    assert kpis["average_rate"].unit == "alarms/h"


def test_hours_without_data_do_not_dilute_the_rate(event: EventFactory) -> None:
    events = frame([event(i * HOUR / 2, 60) for i in range(48)])
    wide = Period(at(-30 * DAY), at(30 * DAY))
    assert compute_kpis(events, NONE, wide, at(DAY))["average_rate"].value == pytest.approx(2.0)


def test_rates_need_enough_data(event: EventFactory) -> None:
    events = frame([event(0, 5), event(60, 5)])
    kpis = compute_kpis(events, NONE, Period(T0, at(DAY)), horizon=at(600))
    assert kpis["average_rate"].status is KpiStatus.INSUFFICIENT
    assert kpis["average_rate"].value is None
    assert kpis["floods_per_day"].status is KpiStatus.INSUFFICIENT


def test_peak_is_the_busiest_ten_minutes(event: EventFactory) -> None:
    events = frame([event(i * HOUR, 5) for i in range(5)] + [event(9000 + i, 5) for i in range(7)])
    kpis = compute_kpis(events, NONE, Period(T0, at(DAY)), horizon=at(DAY))
    assert kpis["peak_10min"].value == 7


def test_durations_use_only_recorded_clears(event: EventFactory) -> None:
    events = frame(
        [event(0, 60), event(10, 120), event(20, 300), event(30), event(40, None, tag="B.X")]
    )
    kpis = compute_kpis(events, NONE, Period(T0, at(DAY)), horizon=at(DAY))
    assert kpis["duration_mean"].value == pytest.approx(160)
    assert kpis["duration_median"].value == pytest.approx(120)
    assert kpis["duration_mean"].sample_size == 3
    assert "2 alarms" in kpis["duration_mean"].note


def test_acknowledgement_time_is_unavailable_without_acknowledgements(event: EventFactory) -> None:
    without = compute_kpis(frame([event(0, 60)]), NONE, Period(T0, at(DAY)), at(DAY))
    assert without["ack_mean"].status is KpiStatus.INSUFFICIENT
    events = frame([event(0, 600, ack_after=30), event(5, 600, ack_after=90), event(9, 60)])
    with_acks = compute_kpis(events, NONE, Period(T0, at(DAY)), at(DAY))
    assert with_acks["ack_mean"].value == pytest.approx(60)
    assert with_acks["ack_mean"].sample_size == 2


def test_active_alarms_are_counted_at_the_end_of_the_period(event: EventFactory) -> None:
    events = frame(
        [
            event(0, 2 * HOUR, tag="A.X", priority=Priority.CRITICAL),
            event(0, tag="B.X"),
            event(0, 60, tag="C.X"),
            event(0, tag="D.X", state=AlarmState.ENDED_UNKNOWN),
        ]
    )
    early = compute_kpis(events, NONE, Period(T0, at(HOUR)), horizon=at(DAY))
    late = compute_kpis(events, NONE, Period(T0, at(DAY)), horizon=at(DAY))
    assert (early["active_now"].value, late["active_now"].value) == (2, 1)
    assert early["critical_active"].value == 1


def test_period_start_is_included_and_end_is_not(event: EventFactory) -> None:
    events = frame([event(0, 5), event(HOUR, 5)])
    kpis = compute_kpis(events, NONE, Period(T0, at(HOUR)), horizon=at(DAY))
    assert kpis["total_events"].value == 1


def test_detection_counts(event: EventFactory) -> None:
    events = frame([event(i * 100, 5) for i in range(20)])
    detections = detections_frame(
        [
            found(DetectionAlgorithm.ALARM_FLOOD, 0, 6 * HOUR, definition_id=None),
            found(DetectionAlgorithm.CHATTERING, 0, 50),
            found(DetectionAlgorithm.CHATTERING, 500, 550),
            found(DetectionAlgorithm.STANDING, -2 * DAY, 60, definition_id=2),
            found(DetectionAlgorithm.STANDING, -9 * DAY, -5 * DAY, definition_id=3),
        ]
    )
    kpis = compute_kpis(events, detections, Period(T0, at(2 * DAY)), horizon=at(2 * DAY))
    assert kpis["flood_count"].value == 1
    assert kpis["floods_per_day"].value == pytest.approx(0.5)
    assert kpis["flood_time_share"].value == pytest.approx(12.5)
    assert kpis["chattering_alarms"].value == 1, "two episodes of one alarm"
    assert kpis["standing_alarms"].value == 1, "only the one that reaches into the period"


def test_an_empty_period_has_no_misleading_zero_rate(event: EventFactory) -> None:
    events = frame([event(0, 5)])
    after = Period(at(10 * DAY), at(11 * DAY))
    kpis = compute_kpis(events, NONE, after, horizon=at(DAY))
    assert kpis["total_events"].status is KpiStatus.INSUFFICIENT
    assert kpis["average_rate"].status is KpiStatus.INSUFFICIENT


# --- trends -------------------------------------------------------------------------------


def test_rate_series_accounts_for_every_alarm_and_fills_gaps(event: EventFactory) -> None:
    events = frame([event(i * 700, 5) for i in range(30)] + [event(20 * HOUR, 5)])
    series = rate_series(events, Period(T0, at(DAY)), at(DAY), Bucket.HOUR, "UTC")
    assert len(series) == 24
    assert series["alarms"].sum() == 31
    assert (series["alarms"] == 0).any()
    assert series["per_hour"].tolist() == series["alarms"].tolist()


def test_partial_buckets_are_marked_and_scaled(event: EventFactory) -> None:
    events = frame([event(0, 5), event(5, 5), event(HOUR + 5, 5)])
    series = rate_series(events, Period(T0, at(DAY)), at(1.5 * HOUR), Bucket.HOUR, "UTC")
    assert series["partial"].tolist() == [False, True]
    assert series["per_hour"].tolist() == [2.0, 2.0]


def test_daily_buckets_follow_local_midnight_and_clock_changes(event: EventFactory) -> None:
    start = datetime(2026, 10, 24, 22, 0, tzinfo=UTC)  # 25 October, 00:00 in Berlin
    offset = (start - T0).total_seconds()
    events = frame([event(offset + hour * HOUR, 5) for hour in range(49)])
    period = Period(start, start + timedelta(hours=49))
    series = rate_series(events, period, period.end, Bucket.DAY, "Europe/Berlin")
    assert series["alarms"].tolist() == [25, 24], "the day clocks go back has 25 hours"
    assert series["per_hour"].tolist() == [1.0, 1.0]


def test_weekly_buckets_start_on_monday(event: EventFactory) -> None:
    events = frame([event(day * DAY, 5) for day in range(14)])  # T0 is a Monday
    series = rate_series(events, Period(T0, at(14 * DAY)), at(14 * DAY), Bucket.WEEK, "UTC")
    assert [moment.day_of_week for moment in series["start"]] == [0, 0, 0]
    assert series["alarms"].tolist() == [7, 7, 0]


def test_previous_period_comparison(event: EventFactory) -> None:
    events = frame(
        [event(i * HOUR, 5) for i in range(24)] + [event(DAY + i * HOUR / 2, 5) for i in range(48)]
    )
    rows = compare_periods(events, NONE, Period(at(DAY), at(2 * DAY)), horizon=at(2 * DAY))
    rate = rows.set_index("key").loc["average_rate"]
    assert (rate["previous"], rate["current"]) == (pytest.approx(1.0), pytest.approx(2.0))
    assert rate["change_percent"] == pytest.approx(100)


def test_comparison_without_earlier_data_is_not_invented(event: EventFactory) -> None:
    events = frame([event(i * HOUR, 5) for i in range(24)])
    rows = compare_periods(events, NONE, Period(T0, at(DAY)), horizon=at(DAY)).set_index("key")
    assert pd.isna(rows.loc["total_events", "previous"])
    assert pd.isna(rows.loc["total_events", "change_percent"])


def test_hour_profile_uses_local_time(event: EventFactory) -> None:
    profile = hour_profile(frame([event(0, 5)]), Period(T0, at(DAY)), "Africa/Cairo")
    assert profile.loc["Mon", 10] == 1
    assert profile.to_numpy().sum() == 1


# --- equipment ----------------------------------------------------------------------------


def test_equipment_ranking_explains_its_score(event: EventFactory) -> None:
    busy = [event(i * 60, 5, tag="P-1.VIB", priority=Priority.CRITICAL) for i in range(10)]
    quiet = [event(i * 60, 5, tag="P-2.VIB", priority=Priority.LOW) for i in range(5)]
    chatter = found(DetectionAlgorithm.CHATTERING, 0, 50, equipment_id=busy[0].equipment_id)
    ranking = rank_equipment(
        frame([*busy, *quiet]), detections_frame([chatter]), Period(T0, at(DAY))
    )
    assert ranking["equipment"].tolist() == ["P-1", "P-2"]
    first, second = ranking.iloc[0], ranking.iloc[1]
    assert first["score"] == pytest.approx(100)
    assert (first["alarms"], first["critical"], first["chattering"]) == (10, 10, 1)
    # half the alarms (0.5 x 40), priority load 5x1 against 10x4 (0.125 x 30), no detections
    assert second["score"] == pytest.approx(0.5 * 40 + 0.125 * 30)
