"""Correlations carry evidence, time differences and a defined strength. They never prove cause."""

from __future__ import annotations

import pytest

from otpulse.correlation.engine import Correlation, correlate
from otpulse.correlation.params import CorrelationParams
from otpulse.domain.enums import CorrelationMethod as Method
from otpulse.domain.events import EventView
from tests.factories import EventFactory, at

HOUR = 3600


@pytest.fixture
def event() -> EventFactory:
    return EventFactory()


def run(events: list[EventView], **params: object) -> list[Correlation]:
    events.sort(key=lambda item: item.activated_at)
    return correlate(events, at(48 * HOUR), CorrelationParams(**params))


def of(found: list[Correlation], method: Method) -> list[Correlation]:
    return [item for item in found if item.method is method]


def pump_failure(event: EventFactory, start: float) -> list[EventView]:
    """Suction pressure drops, then vibration rises, then flow is lost."""
    return [
        event(start, 300, tag="P-101.SUCTION", equipment="P-101"),
        event(start + 12, 300, tag="P-101.VIB", equipment="P-101"),
        event(start + 30, 300, tag="P-101.FLOW", equipment="P-101"),
    ]


def test_alarms_on_the_same_equipment_are_correlated(event: EventFactory) -> None:
    events = pump_failure(event, 0)
    (found,) = of(run(events), Method.EQUIPMENT)
    assert [member.event_id for member in found.members] == [item.event_id for item in events]
    assert [member.offset_seconds for member in found.members] == [0, 12, 30]
    assert found.shared_equipment_id == events[0].equipment_id
    assert found.shared_area_id == events[0].area_id
    assert "P-101" in found.explanation
    assert 0 < found.strength <= 1
    assert set(found.strength_parts) == {"closeness", "relation", "recurrence"}


def test_unrelated_events_are_not_correlated(event: EventFactory) -> None:
    events = [
        event(i * HOUR, 60, tag=f"T{i}.X", equipment=f"E{i}", area=f"Area {i}") for i in range(8)
    ]
    assert run(events) == []


def test_simultaneous_alarms_in_different_areas_share_only_time(event: EventFactory) -> None:
    events = [event(i * 3, 60, tag=f"T{i}.X", area=f"Area {i}") for i in range(4)]
    found = run(events)
    assert {item.method for item in found} == {Method.TIME}
    assert found[0].shared_area_id is None
    assert found[0].strength_parts["relation"] == 0


def test_two_alarms_close_in_time_but_unrelated_are_not_enough(event: EventFactory) -> None:
    events = [event(0, 60, tag="A.X", area="North"), event(5, 60, tag="B.X", area="South")]
    assert run(events) == []


def test_alarms_on_different_equipment_in_one_area_are_correlated_by_area(
    event: EventFactory,
) -> None:
    events = [event(i * 20, 60, tag=f"T-{i}.LVL", area="Storage") for i in range(3)]
    (found,) = of(run(events), Method.AREA)
    assert found.shared_area_id == events[0].area_id
    assert found.shared_equipment_id is None


def test_a_motor_and_the_pump_it_drives_count_as_related_equipment(event: EventFactory) -> None:
    motor = event(0, 60, tag="M-101.TEMP", parent="P-101")
    pump = event(20, 60, tag="P-101.VIB")
    (found,) = of(run([motor, pump]), Method.EQUIPMENT)
    assert found.shared_equipment_id == pump.equipment_id
    assert found.strength_parts["relation"] == 0.8


def test_closer_alarms_score_higher(event: EventFactory) -> None:
    near = run([event(0, 5, tag="P-1.A"), event(5, 5, tag="P-1.B")])
    far = run([event(0, 5, tag="P-2.A"), event(100, 5, tag="P-2.B")])
    assert of(near, Method.EQUIPMENT)[0].strength > of(far, Method.EQUIPMENT)[0].strength


def test_a_repeated_alarm_does_not_correlate_with_itself(event: EventFactory) -> None:
    assert run([event(i * 10, 4) for i in range(20)]) == []


def test_a_recurring_sequence_is_found_with_all_its_occurrences(event: EventFactory) -> None:
    events = [item for hour in range(5) for item in pump_failure(event, hour * HOUR)]
    (found,) = of(run(events), Method.SEQUENCE)
    assert found.metrics["occurrences"] == 5
    assert found.metrics["sequence"] == ["P-101.SUCTION", "P-101.VIB", "P-101.FLOW"]
    assert len(found.members) == 15
    assert {member.group_index for member in found.members} == set(range(5))
    assert found.metrics["median_lags_seconds"] == [12.0, 30.0]


def test_a_sequence_seen_once_or_twice_is_not_recurring(event: EventFactory) -> None:
    events = [item for hour in range(2) for item in pump_failure(event, hour * HOUR)]
    assert of(run(events), Method.SEQUENCE) == []


def test_a_frequent_alarm_is_not_called_a_follower_of_everything(event: EventFactory) -> None:
    noisy = [event(i * 60, 10, tag="T-9.NOISE", area="Pumping") for i in range(48 * 60)]
    rare = [event(h * HOUR + 7, 10, tag="P-101.VIB") for h in range(1, 20)]
    assert of(run(noisy + rare), Method.SEQUENCE) == []


def test_recurrence_raises_the_strength(event: EventFactory) -> None:
    once = of(run(pump_failure(event, 0)), Method.EQUIPMENT)[0]
    often = of(
        run([item for hour in range(5) for item in pump_failure(event, hour * HOUR)]),
        Method.EQUIPMENT,
    )[0]
    assert often.strength_parts["recurrence"] == 1
    assert once.strength_parts["recurrence"] == 0
    assert often.strength > once.strength


def test_the_first_alarm_becomes_a_potential_root_cause_candidate(event: EventFactory) -> None:
    events = [item for hour in range(4) for item in pump_failure(event, hour * HOUR)]
    candidates = of(run(events), Method.CAUSAL_CANDIDATE)
    assert len(candidates) == 4
    first = candidates[0]
    assert first.members[0].event_id == events[0].event_id
    assert first.members[0].role == "Potential root cause candidate"
    assert "not proof" in first.explanation
    assert "confirmed" not in (first.title + first.explanation).lower()


def test_simultaneous_alarms_have_no_candidate(event: EventFactory) -> None:
    events = [event(0, 60, tag=f"P-101.{name}") for name in ("A", "B", "C")]
    assert of(run(events), Method.CAUSAL_CANDIDATE) == []


def test_results_are_repeatable_and_uniquely_identified(event: EventFactory) -> None:
    events = [item for hour in range(4) for item in pump_failure(event, hour * HOUR)]
    first, second = run(events), run(events)
    assert first == second
    assert len({item.fingerprint for item in first}) == len(first)


def test_a_long_running_upset_is_split_at_the_maximum_span(event: EventFactory) -> None:
    events = [event(i * 60, 10, tag=f"P-101.S{i}", equipment="P-101") for i in range(30)]
    groups = of(run(events, max_span_minutes=10), Method.EQUIPMENT)
    assert len(groups) == 3
    assert all((g.window_end - g.window_start).total_seconds() <= 600 for g in groups)
