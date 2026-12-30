"""Correlations carry evidence, time differences and a defined strength. They never prove cause."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from otpulse.correlation.engine import EARLIER_ROLE, Correlation, correlate, how_often
from otpulse.correlation.params import CorrelationParams
from otpulse.correlation.statistics import chance_of_at_least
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


def test_simultaneous_alarms_in_different_areas_are_not_grouped(event: EventFactory) -> None:
    assert run([event(i * 3, 60, tag=f"T{i}.X", area=f"Area {i}") for i in range(4)]) == []


def test_time_groups_stay_within_one_area(event: EventFactory) -> None:
    """Two upsets at the same moment, each with one more alarm a minute later."""
    events = [
        event(start, 60, tag=f"{area[0]}{number}.X", area=area)
        for area in ("North", "South")
        for number, start in enumerate((0, 5, 10, 80))
    ]
    found = of(run(events), Method.TIME)
    assert [item.metrics["distinct_alarms"] for item in found] == [3, 3]
    assert all(item.shared_area_id is not None for item in found)
    assert all(item.strength_parts["relation"] == 0.5 for item in found)


def test_a_time_group_that_repeats_an_area_group_is_left_out(event: EventFactory) -> None:
    found = run([event(i * 5, 60, tag=f"T-{i}.LVL") for i in range(4)])
    assert [item.method for item in found] == [Method.AREA]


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


def test_no_group_exceeds_the_cap(event: EventFactory) -> None:
    events = [event(i * 5, 60, tag=f"T-{i}.LVL") for i in range(25)]
    events += [event(1000 + i * 5, 60, tag=f"P-9.S{i}") for i in range(25)]
    found = run(events, max_group_size=8)
    assert {item.method for item in found} >= {Method.AREA, Method.EQUIPMENT}
    assert max(len(item.members) for item in found) == 8
    first = of(found, Method.AREA)[0]
    assert first.metrics["split"]
    assert "split" in first.explanation


def test_a_returning_alarm_does_not_count_towards_the_cap(event: EventFactory) -> None:
    events = [event(i * 5, 2, tag=f"T-{i % 4}.LVL") for i in range(40)]
    (found,) = of(run(events, max_group_size=4), Method.AREA)
    assert found.metrics["activations"] == 40
    assert not found.metrics["split"]


def test_groups_split_at_one_moment_keep_different_identities(event: EventFactory) -> None:
    found = run([event(0, 60, tag=f"P-101.S{i}") for i in range(9)], max_group_size=3)
    assert len(found) == 3
    assert len({item.fingerprint for item in found}) == 3


def test_every_finding_says_how_it_was_grouped(event: EventFactory) -> None:
    events = [item for hour in range(4) for item in pump_failure(event, hour * HOUR)]
    events += [event(9 * HOUR + offset, 60, tag=f"T-{offset}.LVL") for offset in (0, 5, 10, 90)]
    found = run(events)
    labels = {(item.method, item.metrics["grouped_by"]) for item in found}
    assert labels == {
        (Method.EQUIPMENT, "equipment"),
        (Method.AREA, "area"),
        (Method.TIME, "time"),
        (Method.SEQUENCE, "sequence"),
        (Method.CAUSAL_CANDIDATE, "equipment"),
    }
    for item in found:
        assert f"Grouped by {item.metrics['grouped_by']}." in item.explanation


# --- candidates ---------------------------------------------------------------------------


def precursors(event: EventFactory, hours: range) -> list[EventView]:
    return [
        event(hour * HOUR + offset, 300, tag=f"P-101.{name}")
        for hour in hours
        for offset, name in ((0, "SUCTION"), (6, "VIB"))
    ]


def test_an_isolated_pair_has_no_candidate(event: EventFactory) -> None:
    assert of(run(precursors(event, range(4))), Method.EQUIPMENT)
    assert of(run(precursors(event, range(4))), Method.CAUSAL_CANDIDATE) == []


def test_the_minimum_size_is_configurable(event: EventFactory) -> None:
    events = precursors(event, range(4))
    assert len(of(run(events, candidate_min_alarms=2), Method.CAUSAL_CANDIDATE)) == 4
    trip = pump_failure(event, 9 * HOUR)
    assert of(run(events + trip, candidate_min_alarms=4), Method.CAUSAL_CANDIDATE) == []


def test_a_pair_never_outranks_a_larger_incident(event: EventFactory) -> None:
    """The pairs are stronger, because they are closer in time and nothing dilutes them."""
    trip = [event(9 * HOUR + i * 60, 300, tag=f"P-101.{name}")
            for i, name in enumerate(("SUCTION", "VIB", "TRIP"))]  # fmt: skip
    events = precursors(event, range(6)) + trip
    found = of(run(events, candidate_min_alarms=2, candidate_strength=0.1), Method.CAUSAL_CANDIDATE)
    found.sort(key=lambda item: item.metrics["rank"])
    assert [item.metrics["rank"] for item in found] == list(range(1, 8))
    assert found[0].window_start == trip[0].activated_at
    assert found[0].strength < found[1].strength


def test_two_alarms_cannot_outrank_seven(event: EventFactory) -> None:
    """As in SC-02: strong pairs of early warnings, then a slower trip with seven alarms."""
    names = ("SUCTION", "VIB", "TRIP", "FLOW", "TEMP", "CURR", "SEAL")
    trip = [event(9 * HOUR + i * 80, 600, tag=f"P-101.{name}") for i, name in enumerate(names)]
    events = precursors(event, range(6)) + trip
    ranked = of(run(events, candidate_min_alarms=2), Method.CAUSAL_CANDIDATE)
    ranked.sort(key=lambda item: item.metrics["rank"])
    assert [len(item.members) for item in ranked] == [7, 2, 2, 2, 2, 2, 2]
    assert ranked[0].strength < min(item.strength for item in ranked[1:])
    (only,) = of(run(events), Method.CAUSAL_CANDIDATE)
    assert [item.event_id for item in only.members] == [item.event_id for item in trip]


def test_a_calm_day_has_no_candidate(event: EventFactory) -> None:
    """Now and then two alarms of one pump come close together. That is not an incident."""
    events = [event(hour * HOUR, 300, tag=f"T-{hour}.LVL") for hour in range(24)]
    events += [event(hour * HOUR + 1800 + offset, 300, tag=f"P-{hour}.{name}")
               for hour in (3, 11, 19) for offset, name in ((0, "VIB"), (9, "SEAL"))]  # fmt: skip
    assert len(of(run(events, candidate_min_alarms=2), Method.CAUSAL_CANDIDATE)) == 3
    assert of(run(events), Method.CAUSAL_CANDIDATE) == []


def test_a_shared_area_alone_never_names_a_candidate(event: EventFactory) -> None:
    events = [event(i * 6, 60, tag=f"T-{i}.LVL") for i in range(5)]
    found = run(events, candidate_strength=0)
    assert of(found, Method.AREA)
    assert of(found, Method.CAUSAL_CANDIDATE) == []


def test_a_repeated_sequence_across_assets_can_name_a_candidate(event: EventFactory) -> None:
    events = [
        event(hour * HOUR + offset, 300, tag=tag)
        for hour in range(4)
        for offset, tag in ((0, "V-1.POS"), (20, "FT-1.LOW"), (50, "P-1.SUCTION"))
    ]
    found = of(run(events), Method.CAUSAL_CANDIDATE)
    assert len(found) == 4
    assert {item.metrics["grouped_by"] for item in found} == {"sequence"}
    assert found[0].members[0].event_id == events[0].event_id


def test_a_group_lost_among_unrelated_alarms_has_no_candidate(event: EventFactory) -> None:
    """During a plant-wide upset, three alarms of one pump follow each other by coincidence."""
    pump = pump_failure(event, 60)
    alone = of(run(list(pump), candidate_strength=0.1), Method.CAUSAL_CANDIDATE)
    assert len(alone) == 1
    others = [event(i * 10, 60, tag=f"X-{i}.Y", area=f"Area {i % 4}") for i in range(12)]
    found = run(pump + others, candidate_strength=0.1)
    assert of(found, Method.CAUSAL_CANDIDATE) == []
    switched_off = {"candidate_max_unrelated": 1, "candidate_chance_weeks": 0}
    lenient = run(pump + others, candidate_strength=0.1, **switched_off)
    assert len(of(lenient, Method.CAUSAL_CANDIDATE)) == 1


def test_the_later_part_of_a_split_upset_has_no_candidate(event: EventFactory) -> None:
    """Its first alarm was not the first of the upset."""
    events = [event(i * 10, 60, tag=f"P-101.S{i}") for i in range(12)]
    found = of(run(events, max_group_size=4, candidate_strength=0), Method.CAUSAL_CANDIDATE)
    assert [item.members[0].event_id for item in found] == [events[0].event_id]


def test_the_smallest_candidate_must_fit_into_the_largest_group() -> None:
    with pytest.raises(ValidationError, match="largest group"):
        CorrelationParams(max_group_size=4, candidate_min_alarms=5)


# --- coincidence --------------------------------------------------------------------------


def test_the_chance_of_many_events() -> None:
    assert chance_of_at_least(0, 0.1) == 1
    assert chance_of_at_least(3, 0) == 0
    assert chance_of_at_least(1, 0.1) == pytest.approx(1 - math.exp(-0.1))
    assert chance_of_at_least(4, 0.001) == pytest.approx(0.001**4 / 24, rel=0.01), (
        "no rounding to 0"
    )
    assert chance_of_at_least(3, 2.5) == pytest.approx(0.4562, abs=1e-4)
    assert chance_of_at_least(5, 5_000) == 1
    assert chance_of_at_least(5_000, 10) == 0


def everyday(event: EventFactory, tags: tuple[str, ...], every: float) -> list[EventView]:
    """Alarms that return all through the 48 hours, each at its own times."""
    return [
        event(start * every * len(tags) + number * every, 30, tag=tag, area="Pumping")
        for number, tag in enumerate(tags)
        for start in range(int(48 * HOUR / (every * len(tags))))
    ]


COINCIDENCE = {"candidate_strength": 0.1, "candidate_max_unrelated": 1}


def test_three_alarms_on_a_busy_pump_are_a_coincidence(event: EventFactory) -> None:
    """The same three alarms say something on a quiet pump and nothing on one that never rests."""
    trip = pump_failure(event, 24 * HOUR + 100)
    (named,) = of(run(list(trip), **COINCIDENCE), Method.CAUSAL_CANDIDATE)
    assert named.metrics["recurring"] is False
    assert named.metrics["chance_weeks"] is None or named.metrics["chance_weeks"] > 100

    noise = everyday(event, ("P-101.SEAL", "P-101.TEMP", "P-101.CURR"), every=400)
    busy = [*trip, *noise]
    assert of(run(busy, **COINCIDENCE), Method.CAUSAL_CANDIDATE) == []
    unguarded = run(busy, **COINCIDENCE, candidate_chance_weeks=0)
    assert of(unguarded, Method.CAUSAL_CANDIDATE)


def upset(event: EventFactory, start: float) -> list[EventView]:
    """Thirty alarms in three other areas within five minutes."""
    return [
        event(start + i * 10, 60, tag=f"X-{i}.Y", equipment=f"X-{i}", area=f"Area {i % 3}")
        for i in range(30)
    ]


def test_an_upset_under_way_explains_a_group_but_a_later_one_does_not(event: EventFactory) -> None:
    trip = pump_failure(event, 10 * HOUR)
    after = run(trip + upset(event, 10 * HOUR + 240), **COINCIDENCE)
    assert len(of(after, Method.CAUSAL_CANDIDATE)) == 1, "the upset may be a consequence"
    before = run(trip + upset(event, 10 * HOUR - 420), **COINCIDENCE)
    assert of(before, Method.CAUSAL_CANDIDATE) == []


def test_the_chance_does_not_depend_on_the_length_of_the_log() -> None:
    weeks = []
    for days in (4, 40):
        event = EventFactory()
        events = [event(12 * HOUR * n, 30, tag="P-101.SEAL") for n in range(2 * days)]
        events += pump_failure(event, 30 * HOUR)
        events.sort(key=lambda item: item.activated_at)
        found = correlate(events, at(days * 24 * HOUR), CorrelationParams(candidate_strength=0.1))
        (named,) = of(found, Method.CAUSAL_CANDIDATE)
        weeks.append(named.metrics["chance_weeks"])
    assert 0.4 < weeks[0] / weeks[1] < 2.5


def test_every_candidate_says_why_it_is_more_than_a_coincidence(event: EventFactory) -> None:
    events = [item for hour in range(4) for item in pump_failure(event, hour * HOUR)]
    for item in of(run(events), Method.CAUSAL_CANDIDATE):
        assert item.metrics["recurring"] is True
        assert "starts a sequence that keeps returning" in item.explanation
    (once,) = of(run(pump_failure(EventFactory(), 0), **COINCIDENCE), Method.CAUSAL_CANDIDATE)
    assert "named because coincidence" in once.explanation


def test_the_estimate_is_not_stated_with_false_precision() -> None:
    assert how_often(823.4) == "about once in 820 weeks"
    assert how_often(82_522_270.4) == how_often(None) == "less than once in 10,000 weeks"


# --- the alarm that leads -----------------------------------------------------------------


def test_a_stray_alarm_before_the_incident_does_not_lead_it(event: EventFactory) -> None:
    """As in SC-02 with seed 190: a winding alarm of the same pump a minute before the trip."""
    events = [item for hour in range(4) for item in pump_failure(event, hour * HOUR)]
    stray = event(9 * HOUR - 75, 300, tag="M-101.WIND", parent="P-101")
    trip = pump_failure(event, 9 * HOUR)
    found = of(run([*events, stray, *trip]), Method.CAUSAL_CANDIDATE)
    (named,) = [item for item in found if item.window_start == trip[0].activated_at]
    assert [member.event_id for member in named.members[:3]] == [item.event_id for item in trip]
    last = named.members[-1]
    assert (last.event_id, last.role, last.offset_seconds) == (stray.event_id, EARLIER_ROLE, -75)
    assert named.metrics["earlier_alarms"] == ["M-101.WIND"]
    assert "M-101.WIND came earlier in the same group" in named.explanation


def test_an_earlier_alarm_leads_when_a_small_sequence_starts_after_it(event: EventFactory) -> None:
    """As in SC-10 with seed 68: the last two alarms are a sequence, but the incident is larger."""
    pair = [
        event(hour * HOUR + offset, 60, tag=f"P-101.{name}")
        for hour in range(3)
        for offset, name in ((0, "TRIP"), (9, "FLOW"), (18, "TEMP"))
    ]
    names = ("SUCTION", "VIB", "CURR", "TRIP", "FLOW", "TEMP")
    incident = [event(9 * HOUR + i * 9, 60, tag=f"P-101.{name}") for i, name in enumerate(names)]
    found = of(run(pair + incident), Method.CAUSAL_CANDIDATE)
    (named,) = [item for item in found if len(item.members) == 6]
    assert named.members[0].event_id == incident[0].event_id
    assert named.metrics["earlier_alarms"] == []
