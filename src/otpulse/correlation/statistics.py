"""How often one alarm follows another, and how often that would happen by chance."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from datetime import datetime, timedelta

from otpulse.detection.findings import by_definition
from otpulse.domain.events import EventView

MIN_ACTIVATIONS_FOR_RECURRENCE = 3
"""With fewer activations of the first alarm, recurrence counts as unknown and scores 0."""


class FollowStatistics:
    """Answers "how often does B activate within the window after A?" with caching."""

    def __init__(self, events: Sequence[EventView], as_of: datetime, window: timedelta) -> None:
        self._window = window
        self._events = by_definition(events)
        self._times = {key: [e.activated_at for e in group] for key, group in self._events.items()}
        self._period = (as_of - events[0].activated_at).total_seconds() if events else 0.0
        self._share: dict[tuple[int, int], float] = {}
        self._chance: dict[int, float] = {}

    def activations(self, definition_id: int) -> Sequence[EventView]:
        return self._events[definition_id]

    def first_follower(self, event: EventView, follower_id: int) -> EventView | None:
        """The follower's first activation strictly after ``event`` and within the window."""
        times = self._times[follower_id]
        index = bisect_right(times, event.activated_at)
        if index < len(times) and times[index] - event.activated_at <= self._window:
            return self._events[follower_id][index]
        return None

    def follow_share(self, leader_id: int, follower_id: int) -> float:
        """Share of the leader's activations that the follower followed."""
        key = (leader_id, follower_id)
        if key not in self._share:
            leaders = self._events[leader_id]
            followed = sum(self.first_follower(e, follower_id) is not None for e in leaders)
            self._share[key] = followed / len(leaders)
        return self._share[key]

    def recurrence(self, leader_id: int, follower_ids: Sequence[int]) -> float:
        """Follow share of the most consistent follower, or 0 with too few activations."""
        if len(self._events[leader_id]) < MIN_ACTIVATIONS_FOR_RECURRENCE:
            return 0.0
        return max((self.follow_share(leader_id, other) for other in follower_ids), default=0.0)

    def chance(self, follower_id: int) -> float:
        """Probability that a random moment is followed by the alarm within the window."""
        if follower_id not in self._chance:
            covered = 0.0
            previous: datetime | None = None
            for moment in self._times[follower_id]:
                gap = self._window if previous is None else min(self._window, moment - previous)
                covered += gap.total_seconds()
                previous = moment
            self._chance[follower_id] = min(1.0, covered / self._period) if self._period else 1.0
        return self._chance[follower_id]


def chance_of_at_least(count: int, expected: float) -> float:
    """Probability of ``count`` or more independent events when ``expected`` are usual (Poisson)."""
    if count <= 0:
        return 1.0
    if expected <= 0:
        return 0.0

    def term(number: int) -> float:
        return math.exp(number * math.log(expected) - expected - math.lgamma(number + 1))

    if count <= expected:
        return max(0.0, 1 - math.fsum(term(number) for number in range(count)))
    # Added up from ``count``, because 1 minus the sum below it loses very small values.
    total, number = 0.0, count
    while (part := term(number)) > total * 1e-12:
        total += part
        number += 1
    return total
