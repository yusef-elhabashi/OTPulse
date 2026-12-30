"""Alarm occurrences are derived from activate/acknowledge/clear records."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from otpulse.domain.enums import AlarmAction, AlarmState, TransitionAnomaly
from otpulse.domain.inhibits import Inhibits
from otpulse.domain.state_machine import Occurrence, StateRecord, replay

T0 = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
ON, ACK, OFF = AlarmAction.ACTIVATE, AlarmAction.ACKNOWLEDGE, AlarmAction.CLEAR


def record(action: AlarmAction, second: float, *, of: float | None = None) -> StateRecord:
    return StateRecord(
        key=f"{action}-{second}-{of}",
        action=action,
        occurred_at=T0 + timedelta(seconds=second),
        occurrence_at=None if of is None else T0 + timedelta(seconds=of),
    )


@pytest.mark.parametrize(
    ("records", "state"),
    [
        ([(ON, 0)], AlarmState.ACTIVE_UNACK),
        ([(ON, 0), (ACK, 5)], AlarmState.ACTIVE_ACK),
        ([(ON, 0), (OFF, 5)], AlarmState.CLEARED_UNACK),
        ([(ON, 0), (ACK, 5), (OFF, 9)], AlarmState.CLEARED_ACK),
        ([(ON, 0), (OFF, 5), (ACK, 9)], AlarmState.CLEARED_ACK),
    ],
)
def test_state_follows_the_records(records: list, state: AlarmState) -> None:
    occurrences, steps = replay([record(action, second) for action, second in records])
    assert [item.state for item in occurrences] == [state]
    assert all(step.anomaly is None for step in steps)


def test_transitions_record_both_states() -> None:
    _, steps = replay([record(ON, 0), record(ACK, 5), record(OFF, 9)])
    assert [(step.from_state, step.to_state) for step in steps] == [
        (AlarmState.NORMAL, AlarmState.ACTIVE_UNACK),
        (AlarmState.ACTIVE_UNACK, AlarmState.ACTIVE_ACK),
        (AlarmState.ACTIVE_ACK, AlarmState.CLEARED_ACK),
    ]


def test_times_of_each_stage_are_kept() -> None:
    (occurrence,), _ = replay([record(ON, 0), record(ACK, 5), record(OFF, 9)])
    assert occurrence.activated_at == T0
    assert occurrence.acknowledged_at == T0 + timedelta(seconds=5)
    assert occurrence.cleared_at == T0 + timedelta(seconds=9)


def test_every_activation_is_its_own_occurrence() -> None:
    occurrences, _ = replay([record(ON, 0), record(OFF, 5), record(ON, 10), record(OFF, 12)])
    assert len(occurrences) == 2


def test_reactivation_without_a_clear_leaves_the_end_unknown() -> None:
    occurrences, steps = replay([record(ON, 0), record(ON, 60)])
    assert [item.state for item in occurrences] == [
        AlarmState.ENDED_UNKNOWN,
        AlarmState.ACTIVE_UNACK,
    ]
    assert occurrences[0].cleared_at is None, "an unknown clear time must not be invented"
    assert steps[1].anomaly is TransitionAnomaly.MISSING_CLEAR


@pytest.mark.parametrize(
    ("action", "anomaly"),
    [(ACK, TransitionAnomaly.ORPHAN_ACK), (OFF, TransitionAnomaly.ORPHAN_CLEAR)],
)
def test_records_without_an_activation_are_flagged(
    action: AlarmAction, anomaly: TransitionAnomaly
) -> None:
    occurrences, (step,) = replay([record(action, 0)])
    assert occurrences == []
    assert (step.anomaly, step.occurrence) == (anomaly, None)


def test_redundant_records_change_nothing() -> None:
    (occurrence,), steps = replay(
        [record(ON, 0), record(ACK, 5), record(ACK, 6), record(OFF, 9), record(OFF, 10)]
    )
    assert occurrence.acknowledged_at == T0 + timedelta(seconds=5)
    assert occurrence.cleared_at == T0 + timedelta(seconds=9)
    assert [step.anomaly for step in steps if step.anomaly] == [
        TransitionAnomaly.REDUNDANT_ACK,
        TransitionAnomaly.REDUNDANT_CLEAR,
    ]


def test_explicit_occurrence_times_link_late_records_to_the_right_occurrence() -> None:
    occurrences, steps = replay(
        [
            record(ON, 0, of=0),
            record(OFF, 5, of=0),
            record(ON, 10, of=10),
            record(OFF, 15, of=10),
            record(ACK, 60, of=0),
            record(ACK, 60, of=10),
        ]
    )
    assert [item.state for item in occurrences] == [AlarmState.CLEARED_ACK] * 2
    assert all(step.anomaly is None for step in steps)


def test_replay_continues_from_an_open_occurrence() -> None:
    (first,), _ = replay([record(ON, 0)])
    occurrences, steps = replay([record(OFF, 30)], current=first)
    assert occurrences == [first], "the same occurrence is updated, not duplicated"
    assert isinstance(occurrences[0], Occurrence)
    assert occurrences[0].state is AlarmState.CLEARED_UNACK
    assert steps[0].occurrence is first


def flagged(action: AlarmAction, second: float, **flags: bool) -> StateRecord:
    return StateRecord(
        f"{action}-{second}", action, T0 + timedelta(seconds=second), inhibits=Inhibits(**flags)
    )


def test_a_flag_on_any_record_of_an_occurrence_belongs_to_it() -> None:
    records = [flagged(ON, 0, suppressed=False), flagged(ACK, 5, suppressed=True), flagged(OFF, 9)]
    (occurrence,), _ = replay(records)
    assert occurrence.inhibits == Inhibits(suppressed=True)


def test_a_flag_does_not_carry_over_to_the_next_occurrence() -> None:
    records = [flagged(ON, 0, maintenance=True), flagged(OFF, 5), flagged(ON, 9)]
    occurrences, _ = replay(records)
    assert [item.inhibits.maintenance for item in occurrences] == [True, None]
