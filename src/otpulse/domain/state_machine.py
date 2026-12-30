"""Derive alarm occurrences from activate/acknowledge/clear records.

Rules, applied to one alarm definition's records in time order:

* Every ACTIVATE record starts exactly one occurrence.
* ACKNOWLEDGE and CLEAR apply to the latest occurrence, or to the one the record names
  through ``occurrence_at`` when the source states it (one-row-per-alarm exports do).
* An ACTIVATE while the previous occurrence is still active means its clear was never
  logged. That occurrence ends as ENDED_UNKNOWN with no clear time, because none is known.
* What any record of an occurrence says about suppression or maintenance belongs to it.
* Records that fit nowhere are kept and flagged. They never change an occurrence.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from otpulse.domain.enums import AlarmAction, AlarmState, TransitionAnomaly
from otpulse.domain.inhibits import NOT_STATED, Inhibits


@dataclass(frozen=True, slots=True)
class StateRecord:
    """One log record, reduced to what the state machine needs."""

    key: str
    action: AlarmAction
    occurred_at: datetime
    occurrence_at: datetime | None = None
    operator: str | None = None
    inhibits: Inhibits = NOT_STATED


@dataclass(slots=True, eq=False)
class Occurrence:
    """One occurrence of an alarm. ``key`` is the key of its activating record."""

    key: str
    activated_at: datetime
    state: AlarmState = AlarmState.ACTIVE_UNACK
    acknowledged_at: datetime | None = None
    acknowledged_by: str | None = None
    cleared_at: datetime | None = None
    inhibits: Inhibits = NOT_STATED


@dataclass(frozen=True, slots=True)
class Step:
    """What one record did."""

    record: StateRecord
    occurrence: Occurrence | None
    from_state: AlarmState | None
    to_state: AlarmState | None
    anomaly: TransitionAnomaly | None = None


_AFTER_ACK = {
    AlarmState.ACTIVE_UNACK: AlarmState.ACTIVE_ACK,
    AlarmState.CLEARED_UNACK: AlarmState.CLEARED_ACK,
}
_AFTER_CLEAR = {
    AlarmState.ACTIVE_UNACK: AlarmState.CLEARED_UNACK,
    AlarmState.ACTIVE_ACK: AlarmState.CLEARED_ACK,
}


def replay(
    records: Iterable[StateRecord], current: Occurrence | None = None
) -> tuple[list[Occurrence], list[Step]]:
    """Apply time-ordered ``records``, optionally continuing from the latest occurrence.

    Returns the occurrences that exist afterwards (starting with ``current``) and one step
    per record.
    """
    occurrences: list[Occurrence] = [] if current is None else [current]
    by_start = {item.activated_at: item for item in occurrences}
    steps: list[Step] = []

    for record in records:
        if record.action is AlarmAction.ACTIVATE:
            anomaly = None
            if current is not None and current.state.is_active and record.occurrence_at is None:
                current.state = AlarmState.ENDED_UNKNOWN
                anomaly = TransitionAnomaly.MISSING_CLEAR
            current = Occurrence(record.key, record.occurred_at, inhibits=record.inhibits)
            occurrences.append(current)
            by_start[current.activated_at] = current
            steps.append(Step(record, current, AlarmState.NORMAL, current.state, anomaly))
            continue

        target = current if record.occurrence_at is None else by_start.get(record.occurrence_at)
        if target is None or target.state is AlarmState.ENDED_UNKNOWN:
            orphan = (
                TransitionAnomaly.ORPHAN_ACK
                if record.action is AlarmAction.ACKNOWLEDGE
                else TransitionAnomaly.ORPHAN_CLEAR
            )
            steps.append(Step(record, None, None, None, orphan))
            continue
        steps.append(_advance(target, record))

    return occurrences, steps


def _advance(target: Occurrence, record: StateRecord) -> Step:
    target.inhibits = target.inhibits.merged(record.inhibits)
    before = target.state
    acknowledging = record.action is AlarmAction.ACKNOWLEDGE
    after = (_AFTER_ACK if acknowledging else _AFTER_CLEAR).get(before)
    if after is None:
        redundant = (
            TransitionAnomaly.REDUNDANT_ACK if acknowledging else TransitionAnomaly.REDUNDANT_CLEAR
        )
        return Step(record, target, before, before, redundant)
    target.state = after
    if acknowledging:
        target.acknowledged_at = record.occurred_at
        target.acknowledged_by = record.operator
    else:
        target.cleared_at = record.occurred_at
    return Step(record, target, before, after)
