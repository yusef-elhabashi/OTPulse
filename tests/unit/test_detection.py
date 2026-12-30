"""Every algorithm has a scenario that must be detected and one that must not be."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from otpulse.detection.burst import detect_bursts
from otpulse.detection.chattering import detect_chattering
from otpulse.detection.engine import run_detectors
from otpulse.detection.flood import detect_floods
from otpulse.detection.params import (
    BurstParams,
    ChatteringParams,
    DetectionParams,
    FloodParams,
    RepeatedParams,
    StandingParams,
    ThresholdRuleSpec,
)
from otpulse.detection.repeated import detect_repeated
from otpulse.detection.standing import detect_standing
from otpulse.detection.threshold import detect_threshold
from otpulse.domain.enums import AlarmState, DetectionAlgorithm, Priority, ThresholdMetric
from tests.factories import EventFactory, at

MINUTE, HOUR = 60, 3600


@pytest.fixture
def event() -> EventFactory:
    return EventFactory()


def ids(events) -> list[int]:
    return [item.event_id for item in events]


# --- alarm flood --------------------------------------------------------------------------


def test_flood_is_detected_when_the_rate_exceeds_the_threshold(event: EventFactory) -> None:
    events = [event(i * 20, 5, tag=f"T{i}.X") for i in range(15)]
    (finding,) = detect_floods(events, at(HOUR), FloodParams())
    assert finding.algorithm is DetectionAlgorithm.ALARM_FLOOD
    assert finding.triggered_at == at(9 * 20), "the tenth alarm within ten minutes"
    assert (finding.window_start, finding.window_end) == (at(0), at(14 * 20))
    assert finding.metrics["peak_count"] == 15
    assert finding.thresholds == {"window_minutes": 10.0, "start_count": 10, "end_count": 5}
    assert [item.event_id for item in finding.evidence] == ids(events)
    assert not finding.ongoing
    assert "15" in finding.explanation


def test_normal_alarm_rate_is_not_a_flood(event: EventFactory) -> None:
    events = [event(i * 2 * MINUTE, 5, tag=f"T{i}.X") for i in range(60)]
    assert detect_floods(events, at(3 * HOUR), FloodParams()) == []


def test_flood_continues_until_the_rate_drops_below_the_end_threshold(event: EventFactory) -> None:
    fast = [event(i * 10, 5) for i in range(12)]
    simmering = [event(120 + i * 100, 5) for i in range(1, 10)]
    later = [event(2 * HOUR + i * 10, 5) for i in range(12)]
    first, second = detect_floods([*fast, *simmering, *later], at(3 * HOUR), FloodParams())
    assert first.window_end == simmering[-1].activated_at
    assert second.window_start == later[0].activated_at


def test_flood_still_running_at_the_end_of_the_data_is_marked_ongoing(event: EventFactory) -> None:
    events = [event(i * 10) for i in range(12)]
    (finding,) = detect_floods(events, at(130), FloodParams())
    assert finding.ongoing


def test_flood_can_be_evaluated_per_area(event: EventFactory) -> None:
    events = [event(i * 10, 5, tag=f"T{i}.X", area=("North", "South")[i % 2]) for i in range(12)]
    assert len(detect_floods(events, at(HOUR), FloodParams())) == 1
    assert detect_floods(events, at(HOUR), FloodParams(per_area=True)) == []


def test_flood_thresholds_are_configurable(event: EventFactory) -> None:
    events = [event(i * 20, 5) for i in range(6)]
    assert detect_floods(events, at(HOUR), FloodParams()) == []
    assert detect_floods(events, at(HOUR), FloodParams(start_count=6, end_count=3))
    with pytest.raises(ValidationError, match="end"):
        FloodParams(start_count=5, end_count=6)


def _chatter_with(event: EventFactory, *others) -> list:
    chatter = [event(i * 10, 4, tag="T-301.LVL") for i in range(30)]
    return sorted([*chatter, *others], key=lambda item: item.activated_at)


def _flood(events: list, hours: float = 1, **flood: object):
    params = DetectionParams(flood=FloodParams(**flood))
    found = run_detectors(events, at(hours * HOUR), params, [])
    (finding,) = [f for f in found if f.algorithm is DetectionAlgorithm.ALARM_FLOOD]
    return finding


def test_flood_names_the_first_alarm_that_is_not_chattering(event: EventFactory) -> None:
    genuine = event(35, 60, tag="M-401.WIND")
    later = event(47, 60, tag="V-301.POS")
    finding = _flood(_chatter_with(event, later, genuine))
    assert finding.metrics["first_out"] == "M-401.WIND"
    assert "First-out: M-401.WIND" in finding.explanation
    assert finding.evidence[0].event_id == genuine.event_id
    assert "First-out" in finding.evidence[0].note
    rest = [item.occurred_at for item in finding.evidence[1:]]
    assert rest == sorted(rest)
    assert len(finding.evidence) == finding.metrics["activations"] == 32


def test_flood_skips_a_standing_alarm_when_it_looks_for_the_first_out(event: EventFactory) -> None:
    standing = event(1, tag="P-402.SEAL")
    genuine = event(35, 60, tag="M-401.WIND")
    finding = _flood(_chatter_with(event, standing, genuine), hours=30)
    assert finding.metrics["first_out"] == "M-401.WIND"


def test_flood_of_one_chattering_alarm_has_no_first_out(event: EventFactory) -> None:
    finding = _flood(_chatter_with(event))
    assert finding.metrics["first_out"] is None
    assert "First-out: none" in finding.explanation
    assert finding.metrics["distinct_alarms"] == 1
    assert finding.metrics["activations_without_chattering"] == 0


def test_a_stray_alarm_late_in_a_chattering_flood_is_not_its_first_out(
    event: EventFactory,
) -> None:
    """The threshold was reached after 90 s by chattering alone."""
    stray = event(250, 60, tag="P-101.VIB")
    finding = _flood(_chatter_with(event, stray))
    assert finding.metrics["first_out"] is None
    assert finding.metrics["first_other_alarm"] == "P-101.VIB"
    assert finding.metrics["first_other_seconds"] == 250
    assert "First-out: none, because chattering" in finding.explanation
    assert "First other alarm: P-101.VIB, 4 min after the flood began." in finding.explanation
    times = [item.occurred_at for item in finding.evidence]
    assert times == sorted(times)
    assert not any(item.note.startswith("First-out") for item in finding.evidence)


def test_an_alarm_at_the_moment_of_the_threshold_can_be_the_first_out(event: EventFactory) -> None:
    on_time = _flood(_chatter_with(event, event(80, 60, tag="P-101.VIB")))
    assert on_time.triggered_at == at(80)
    assert on_time.metrics["first_out"] == "P-101.VIB"
    assert on_time.metrics["first_other_alarm"] is None


@pytest.mark.parametrize("stray", [None, 5])
def test_a_real_upset_during_chattering_names_its_own_first_alarm(
    event: EventFactory, stray: int | None
) -> None:
    """It begins after the threshold was reached, but is a flood by itself."""
    chatter = [event(i * 10, 4, tag="T-301.LVL") for i in range(150)]
    upset = [event(900 + i * 7, 60, tag=f"X-{i}.Y") for i in range(12)]
    others = [] if stray is None else [event(stray, 60, tag="Z.STRAY")]
    events = sorted([*chatter, *upset, *others], key=lambda item: item.activated_at)
    finding = _flood(events)
    assert finding.metrics["first_out"] == "X-0.Y"
    assert finding.evidence[0].event_id == upset[0].event_id
    too_few = [item for item in events if item.tag not in ("X-9.Y", "X-10.Y", "X-11.Y")]
    assert _flood(too_few).metrics["first_out"] == ("Z.STRAY" if stray else None)


def test_flood_counts_with_and_without_chattering(event: EventFactory) -> None:
    others = [event(35, 60, tag="A.X"), event(47, 60, tag="B.X")]
    finding = _flood(_chatter_with(event, *others))
    assert finding.metrics["activations"] == 32
    assert finding.metrics["distinct_alarms"] == 3
    assert finding.metrics["activations_without_chattering"] == 2


def test_an_alarm_that_chatters_outside_the_flood_can_be_its_first_out(
    event: EventFactory,
) -> None:
    earlier = [event(i * 10, 4, tag="P-101.VIB") for i in range(5)]
    flood = [event(5 * HOUR + i * 20, 5, tag=f"{'P-101' if not i else f'T{i}'}.VIB")
             for i in range(15)]  # fmt: skip
    assert _flood([*earlier, *flood], hours=6).metrics["first_out"] == "P-101.VIB"


def test_flood_counts_an_alarm_once_per_configured_window(event: EventFactory) -> None:
    events = _chatter_with(event, event(35, 60, tag="A.X"))  # 300 s of chattering
    assert _flood(events).metrics["deduplicated_activations"] == 2
    assert _flood(events, dedup_minutes=2).metrics["deduplicated_activations"] == 4
    assert _flood(events, dedup_minutes=0).metrics["deduplicated_activations"] == 31
    assert _flood(events, dedup_minutes=2).metrics["activations"] == 31, "the raw count is kept"


def test_first_out_does_not_depend_on_chattering_being_reported(event: EventFactory) -> None:
    events = _chatter_with(event, event(35, 60, tag="A.X"))
    params = DetectionParams(chattering=ChatteringParams(enabled=False))
    (finding,) = run_detectors(events, at(HOUR), params, [])
    assert finding.metrics["first_out"] == "A.X"


# --- chattering ---------------------------------------------------------------------------


def test_chattering_is_detected_for_rapid_cycles(event: EventFactory) -> None:
    events = [event(i * 12, 5) for i in range(6)]
    (finding,) = detect_chattering(events, at(HOUR), ChatteringParams())
    assert finding.metrics["activations"] == 6
    assert finding.triggered_at == at(24), "the third activation"
    assert [item.event_id for item in finding.evidence] == ids(events)
    assert finding.definition_id == events[0].definition_id


def test_stable_transitions_are_not_chattering(event: EventFactory) -> None:
    events = [event(i * 10 * MINUTE, 4 * MINUTE) for i in range(12)]
    assert detect_chattering(events, at(3 * HOUR), ChatteringParams()) == []


def test_different_alarms_do_not_add_up_to_chattering(event: EventFactory) -> None:
    events = [event(i * 5, 2, tag=f"T{i}.X") for i in range(6)]
    assert detect_chattering(events, at(HOUR), ChatteringParams()) == []


def test_activations_without_recorded_clears_are_not_called_chattering(
    event: EventFactory,
) -> None:
    events = [event(i * 12, state=AlarmState.ENDED_UNKNOWN) for i in range(6)]
    assert detect_chattering(events, at(HOUR), ChatteringParams()) == []


def test_separate_chattering_episodes_are_reported_separately(event: EventFactory) -> None:
    events = [event(start + i * 10, 4) for start in (0, HOUR) for i in range(4)]
    assert len(detect_chattering(events, at(2 * HOUR), ChatteringParams())) == 2


# --- standing -----------------------------------------------------------------------------


def test_an_alarm_active_past_the_limit_is_standing(event: EventFactory) -> None:
    stale = event(0)
    (finding,) = detect_standing([stale], at(30 * HOUR), StandingParams())
    assert finding.metrics["active_hours"] == 30.0
    assert finding.triggered_at == at(24 * HOUR)
    assert finding.ongoing


def test_a_cleared_alarm_is_judged_by_its_real_duration(event: EventFactory) -> None:
    long, short = event(0, 25 * HOUR), event(0, 2 * HOUR, tag="T2.X")
    (finding,) = detect_standing([long, short], at(90 * HOUR), StandingParams())
    assert [item.event_id for item in finding.evidence] == [long.event_id]
    assert not finding.ongoing


def test_an_alarm_with_an_unknown_end_is_never_called_standing(event: EventFactory) -> None:
    unknown = event(0, state=AlarmState.ENDED_UNKNOWN)
    assert detect_standing([unknown], at(90 * HOUR), StandingParams()) == []


def test_standing_is_judged_at_the_end_of_the_data_not_today(event: EventFactory) -> None:
    assert detect_standing([event(0)], at(2 * HOUR), StandingParams()) == []


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ({}, "UNKNOWN"),
        ({"suppressed": True}, "MAINTENANCE"),
        ({"bypassed": True}, "MAINTENANCE"),
        ({"maintenance": True, "suppressed": False}, "MAINTENANCE"),
        ({"out_of_service": True}, "MAINTENANCE"),
        ({"suppressed": False}, "OPERATIONAL"),
    ],
)
def test_a_standing_alarm_is_classified_by_what_the_log_says(
    event: EventFactory, flags: dict[str, bool], expected: str
) -> None:
    (finding,) = detect_standing([event(0, **flags)], at(30 * HOUR), StandingParams())
    assert finding.metrics["classification"] == expected
    assert f"Classification: {expected.split('_')[0].lower()}" in finding.explanation


@pytest.mark.parametrize("priority", list(Priority))
@pytest.mark.parametrize("hours", [25, 24 * 300])
def test_duration_and_priority_never_decide_the_classification(
    event: EventFactory, priority: Priority, hours: int
) -> None:
    alarm = event(0, priority=priority)
    (finding,) = detect_standing([alarm], at(hours * HOUR), StandingParams())
    assert finding.metrics["classification"] == "UNKNOWN"


# --- repeated -----------------------------------------------------------------------------


def test_an_alarm_returning_many_times_is_repeated(event: EventFactory) -> None:
    events = [event(i * 8 * MINUTE, 2 * MINUTE) for i in range(6)]
    (finding,) = detect_repeated(events, at(3 * HOUR), RepeatedParams())
    assert finding.metrics["occurrences"] == 6


def test_occasional_activations_are_not_repeated(event: EventFactory) -> None:
    events = [event(i * HOUR, 2 * MINUTE) for i in range(10)]
    assert detect_repeated(events, at(12 * HOUR), RepeatedParams()) == []


def test_one_chattering_episode_counts_as_one_occurrence(event: EventFactory) -> None:
    events = [event(i * 10, 4) for i in range(20)]
    assert detect_repeated(events, at(HOUR), RepeatedParams()) == []


# --- burst --------------------------------------------------------------------------------


def test_many_different_alarms_at_once_are_a_burst(event: EventFactory) -> None:
    events = [event(i * 4, 60, tag=f"T{i}.X") for i in range(8)]
    (finding,) = detect_bursts(events, at(HOUR), BurstParams())
    assert finding.metrics["distinct_alarms"] == 8
    assert [item.event_id for item in finding.evidence] == ids(events)


def test_spread_out_alarms_are_not_a_burst(event: EventFactory) -> None:
    events = [event(i * 45, 30, tag=f"T{i}.X") for i in range(20)]
    assert detect_bursts(events, at(HOUR), BurstParams()) == []


def test_one_chattering_alarm_is_not_a_burst(event: EventFactory) -> None:
    events = [event(i * 5, 2) for i in range(20)]
    assert detect_bursts(events, at(HOUR), BurstParams()) == []


def test_different_alarms_count_only_within_the_burst_window(event: EventFactory) -> None:
    """Three unrelated alarms minutes apart do not turn one chattering alarm into a burst."""
    chattering = [event(i * 8, 4) for i in range(75)]
    others = [event(minute * 60 + 1, 5, tag=f"X{minute}.Y") for minute in (2, 5, 8)]
    events = sorted([*chattering, *others], key=lambda item: item.activated_at)
    assert detect_bursts(events, at(HOUR), BurstParams()) == []


def test_a_burst_inside_a_chattering_episode_is_still_found(event: EventFactory) -> None:
    chattering = [event(i * 8, 4) for i in range(75)]
    upset = [event(300 + i, 60, tag=f"X{i}.Y") for i in range(5)]
    events = sorted([*chattering, *upset], key=lambda item: item.activated_at)
    (finding,) = detect_bursts(events, at(HOUR), BurstParams())
    assert finding.metrics["distinct_alarms"] == 6
    assert at(240) <= finding.window_start <= at(300)
    assert finding.window_end <= at(365)


# --- threshold rules ----------------------------------------------------------------------


def rule(metric: ThresholdMetric, threshold: float, **extra) -> ThresholdRuleSpec:
    return ThresholdRuleSpec(rule_id=7, name="Rule", metric=metric, threshold=threshold, **extra)


def test_count_rule_applies_only_to_matching_alarms(event: EventFactory) -> None:
    critical = [event(i * 30, 5, tag=f"C{i}.X", priority=Priority.CRITICAL) for i in range(3)]
    noise = [event(i * 30, 5, tag=f"L{i}.X", priority=Priority.LOW) for i in range(9)]
    spec = rule(ThresholdMetric.ALARM_COUNT, 3, window_minutes=10, priority=Priority.CRITICAL)
    (finding,) = detect_threshold([*critical, *noise], at(HOUR), spec)
    assert {item.event_id for item in finding.evidence} == set(ids(critical))
    assert detect_threshold([*critical[:2], *noise], at(HOUR), spec) == []


def test_count_rule_can_be_limited_to_equipment_area_and_tag(event: EventFactory) -> None:
    events = [event(i, 5, tag="P-1.VIB", area="North") for i in range(3)]
    for matching in ({"equipment": "P-1"}, {"area": "North"}, {"tag_contains": "vib"}):
        spec = rule(ThresholdMetric.ALARM_COUNT, 3, window_minutes=1, **matching)
        assert detect_threshold(events, at(HOUR), spec), matching
    for other in ({"equipment": "P-2"}, {"area": "South"}, {"tag_contains": "temp"}):
        spec = rule(ThresholdMetric.ALARM_COUNT, 3, window_minutes=1, **other)
        assert detect_threshold(events, at(HOUR), spec) == [], other


def test_concurrency_rule_counts_alarms_active_together(event: EventFactory) -> None:
    together = [event(i * 10, 10 * MINUTE, tag=f"T{i}.X") for i in range(4)]
    spec = rule(ThresholdMetric.CONCURRENT_ACTIVE, 4)
    (finding,) = detect_threshold(together, at(HOUR), spec)
    assert finding.metrics["peak_active"] == 4
    in_turn = [event(i * 100, 50, tag=f"S{i}.X") for i in range(8)]
    assert detect_threshold(in_turn, at(HOUR), spec) == []


def test_duration_rule(event: EventFactory) -> None:
    spec = rule(ThresholdMetric.ALARM_DURATION, 30)
    slow, quick = event(0, 45 * MINUTE), event(0, 5 * MINUTE, tag="T2.X")
    (finding,) = detect_threshold([slow, quick], at(HOUR), spec)
    assert [item.event_id for item in finding.evidence] == [slow.event_id]


def test_acknowledgement_rule_includes_alarms_still_waiting(event: EventFactory) -> None:
    spec = rule(ThresholdMetric.ACK_TIME, 10)
    prompt = event(0, 900, tag="A.X", ack_after=60)
    late = event(0, 3000, tag="B.X", ack_after=20 * MINUTE)
    waiting = event(0, tag="C.X")
    found = detect_threshold([prompt, late, waiting], at(HOUR), spec)
    assert {item.event_id for f in found for item in f.evidence} == {
        late.event_id,
        waiting.event_id,
    }


def test_acknowledgement_rule_needs_a_source_that_records_acknowledgements(
    event: EventFactory,
) -> None:
    spec = rule(ThresholdMetric.ACK_TIME, 10)
    assert detect_threshold([event(0), event(5, tag="B.X")], at(HOUR), spec) == []


def test_window_rules_require_a_window() -> None:
    with pytest.raises(ValidationError, match="window"):
        rule(ThresholdMetric.ALARM_COUNT, 3)


# --- engine -------------------------------------------------------------------------------


def test_every_finding_is_explained_and_backed_by_evidence(event: EventFactory) -> None:
    events = [event(i * 4, 2, tag=f"T{i % 6}.X") for i in range(60)] + [event(0, tag="S.X")]
    events.sort(key=lambda item: item.activated_at)
    spec = rule(ThresholdMetric.ALARM_COUNT, 5, window_minutes=1)
    findings = run_detectors(events, at(30 * HOUR), DetectionParams(), [spec])
    assert {finding.algorithm for finding in findings} >= {
        DetectionAlgorithm.ALARM_FLOOD,
        DetectionAlgorithm.CHATTERING,
        DetectionAlgorithm.STANDING,
        DetectionAlgorithm.BURST,
        DetectionAlgorithm.THRESHOLD,
    }
    for finding in findings:
        assert finding.evidence
        assert finding.thresholds
        assert finding.explanation
        assert finding.window_start <= finding.triggered_at
    assert len({finding.fingerprint for finding in findings}) == len(findings)


def test_detection_is_repeatable_and_can_be_switched_off(event: EventFactory) -> None:
    events = [event(i * 4, 2) for i in range(30)]
    first = run_detectors(events, at(HOUR), DetectionParams(), [])
    assert first == run_detectors(events, at(HOUR), DetectionParams(), [])
    off = DetectionParams(
        flood=FloodParams(enabled=False), chattering=ChatteringParams(enabled=False)
    )
    assert run_detectors(events, at(HOUR), off, []) == []


def test_no_events_means_no_findings() -> None:
    assert run_detectors([], at(0), DetectionParams(), []) == []
