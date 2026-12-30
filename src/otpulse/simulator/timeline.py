"""Compose a scenario from alarm occurrences and turn it into log records."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from otpulse.domain.enums import AlarmAction
from otpulse.domain.inhibits import NOT_STATED, Inhibits
from otpulse.domain.records import CanonicalRecord
from otpulse.simulator.plant import POINTS, ROUTINE_POINTS, AlarmPoint

MINUTE, HOUR = 60.0, 3600.0
OPERATORS = ("operator-a", "operator-b", "operator-c")


@dataclass(frozen=True, slots=True)
class _Occurrence:
    point: AlarmPoint
    start: float
    end: float | None
    acknowledged: float | None
    operator: str
    inhibits: Inhibits


class Timeline:
    """Alarm occurrences over ``hours`` of plant time, in seconds from the start.

    Randomness comes only from the generator passed in, so a seed fixes every event. An alarm
    cannot activate while it is already active; such requests are skipped, as in a real plant.
    """

    def __init__(self, rng: random.Random, hours: float) -> None:
        self.rng = rng
        self.length = hours * HOUR
        self._occurrences: list[_Occurrence] = []
        self._busy: dict[str, list[tuple[float, float]]] = {}

    def alarm(
        self,
        key: str,
        start: float,
        duration: float | None,
        *,
        ack_after: float | None = None,
        unattended: bool = False,
        inhibits: Inhibits = NOT_STATED,
    ) -> bool:
        """Raise an alarm. ``duration`` None leaves it active until the end of the data.

        The operator acknowledges after ``ack_after`` seconds, or after a typical delay for the
        alarm's priority. ``unattended`` alarms are never acknowledged. ``inhibits``
        is what the log says about suppression; by default it says nothing.
        """
        point = POINTS[key]
        end = float("inf") if duration is None else start + duration
        busy = self._busy.setdefault(key, [])
        if not 0 <= start < self.length or any(
            start <= until and end >= since for since, until in busy
        ):
            return False
        busy.append((start, end))
        delay = ack_after if ack_after is not None else self._reaction(point)
        self._occurrences.append(
            _Occurrence(
                point,
                start,
                None if duration is None else end,
                None if unattended else start + delay,
                self.rng.choice(OPERATORS),
                inhibits,
            )
        )
        return True

    def _reaction(self, point: AlarmPoint) -> float:
        """Operators respond to urgent alarms first."""
        typical = {1: 35.0, 2: 80.0, 3: 180.0, 4: 420.0}[point.priority.rank]
        return max(4.0, self.rng.lognormvariate(0, 0.45) * typical)

    def routine(self, per_hour: float, start: float = 0.0, end: float | None = None) -> None:
        """Unrelated everyday alarms at a low average rate."""
        moment = start
        until = self.length if end is None else end
        while True:
            moment += self.rng.expovariate(per_hour / HOUR)
            if moment >= until:
                return
            key = self.rng.choice(ROUTINE_POINTS)
            self.alarm(key, moment, self.rng.uniform(2, 18) * MINUTE)

    def jitter(self, seconds: float, share: float = 0.2) -> float:
        """``seconds`` varied by up to ``share`` in either direction."""
        return seconds * self.rng.uniform(1 - share, 1 + share)

    def records(self, start: datetime) -> list[CanonicalRecord]:
        """The log a SCADA system would have written, in time order."""
        steps: list[tuple[float, int, AlarmAction, _Occurrence]] = []
        for number, item in enumerate(self._occurrences):
            steps.append((item.start, number, AlarmAction.ACTIVATE, item))
            if item.acknowledged is not None:
                steps.append((item.acknowledged, number, AlarmAction.ACKNOWLEDGE, item))
            if item.end is not None:
                steps.append((item.end, number, AlarmAction.CLEAR, item))
        order = {AlarmAction.ACTIVATE: 0, AlarmAction.ACKNOWLEDGE: 1, AlarmAction.CLEAR: 2}
        steps = [step for step in steps if step[0] <= self.length]
        steps.sort(key=lambda step: (step[0], step[1], order[step[2]]))
        return [
            self._record(action, item, start + timedelta(milliseconds=round(moment * 1000)), index)
            for index, (moment, _, action, item) in enumerate(steps)
        ]

    def _record(
        self, action: AlarmAction, item: _Occurrence, moment: datetime, index: int
    ) -> CanonicalRecord:
        point = item.point
        return CanonicalRecord(
            occurred_at=moment,
            tag=point.tag,
            condition=point.condition,
            action=action,
            priority=point.priority,
            equipment=point.asset.tag,
            equipment_name=point.asset.name,
            equipment_type=point.asset.type,
            parent_equipment=point.asset.parent,
            area=point.asset.area,
            message=point.message,
            value=self._value(action, point),
            setpoint=point.setpoint,
            unit=point.unit,
            operator=item.operator if action is AlarmAction.ACKNOWLEDGE else None,
            sequence=index,
            inhibits=item.inhibits,
        )

    def _value(self, action: AlarmAction, point: AlarmPoint) -> float | None:
        """A process value just past the limit, or just back inside it for a clear."""
        if point.setpoint is None:
            return None
        beyond = self.rng.uniform(0.005, 0.06)
        if action is AlarmAction.CLEAR:
            beyond = -beyond
        if point.condition.startswith("LO"):
            beyond = -beyond
        return round(point.setpoint * (1 + beyond), 2)
