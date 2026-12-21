"""What a detector returns, and helpers shared by the detectors."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from otpulse.domain.enums import DetectionAlgorithm, Priority
from otpulse.domain.events import EventView


@dataclass(frozen=True, slots=True)
class Evidence:
    """An alarm event supporting a finding, and what it contributed."""

    event_id: int
    occurred_at: datetime
    note: str


@dataclass(frozen=True, slots=True)
class Finding:
    algorithm: DetectionAlgorithm
    severity: Priority
    subject: str
    window_start: datetime
    window_end: datetime
    triggered_at: datetime
    thresholds: dict[str, Any]
    metrics: dict[str, Any]
    explanation: str
    evidence: tuple[Evidence, ...]
    ongoing: bool = False
    definition_id: int | None = None
    equipment_id: int | None = None
    area_id: int | None = None
    rule_id: int | None = None

    @property
    def fingerprint(self) -> str:
        parts = (
            self.algorithm.value,
            self.rule_id,
            self.definition_id,
            self.area_id,
            self.window_start.isoformat(),
            self.triggered_at.isoformat(),
        )
        return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Episode:
    """A maximal run of items in which qualifying windows overlap (inclusive indexes)."""

    first: int
    last: int
    trigger: int
    peak: int


def find_episodes(
    times: Sequence[datetime],
    window: timedelta,
    count: int,
    *,
    kinds: Sequence[Hashable] | None = None,
    min_kinds: int = 1,
) -> list[Episode]:
    """Find every stretch where ``count`` or more ``times`` fall within ``window``.

    ``times`` must be ascending. The window includes both ends. With ``kinds``, one per time,
    the same window must also hold at least ``min_kinds`` different ones. Overlapping
    qualifying windows merge into one episode, whose trigger is the item that completed the
    first of them.
    """
    episodes: list[Episode] = []
    start = 0
    inside: Counter[Hashable] = Counter()
    for index, moment in enumerate(times):
        if kinds is not None:
            inside[kinds[index]] += 1
        while moment - times[start] > window:
            if kinds is not None:
                inside[kinds[start]] -= 1
                if not inside[kinds[start]]:
                    del inside[kinds[start]]
            start += 1
        size = index - start + 1
        if size < count or (kinds is not None and len(inside) < min_kinds):
            continue
        if episodes and start <= episodes[-1].last:
            previous = episodes[-1]
            episodes[-1] = Episode(
                previous.first, index, previous.trigger, max(previous.peak, size)
            )
        else:
            episodes.append(Episode(start, index, index, size))
    return episodes


def by_definition(events: Iterable[EventView]) -> dict[int, list[EventView]]:
    groups: dict[int, list[EventView]] = defaultdict(list)
    for event in events:
        groups[event.definition_id].append(event)
    return groups


def highest_priority(events: Iterable[EventView]) -> Priority:
    """Severity of a finding: the most urgent priority among the alarms involved."""
    return min((event.priority for event in events), key=lambda priority: priority.rank)


def format_span(seconds: float) -> str:
    """Readable duration: 4.5 s, 45 s, 12 min, 3.5 h, 2.1 days."""
    if seconds < 10 and seconds != int(seconds):
        return f"{seconds:.1f} s"
    if seconds < 120:
        return f"{seconds:.0f} s"
    if seconds < 7200:
        return f"{seconds / 60:.0f} min"
    if seconds < 172_800:
        return f"{seconds / 3600:.1f} h"
    return f"{seconds / 86_400:.1f} days"
