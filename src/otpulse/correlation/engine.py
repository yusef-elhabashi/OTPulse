"""Find related alarm events.

Methods:

* EQUIPMENT: different alarms on one asset, or on an asset and its parent or siblings.
* AREA: alarms on different assets of one area.
* TIME: alarms in different areas that share nothing but the moment.
* SEQUENCE: a first alarm that the same followers keep following, more often than chance.
* CAUSAL_CANDIDATE: the first alarm of a strong equipment or area group.

Groups chain alarms whose activations are at most one gap apart. Each alarm is listed once
per group, at its first activation there, so a chattering alarm does not fill the evidence.
The strength score describes how closely events are associated. It is not a probability of
cause.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import mean, median
from typing import Any

from otpulse.correlation.params import CorrelationParams
from otpulse.correlation.statistics import FollowStatistics
from otpulse.detection.findings import format_span
from otpulse.domain.enums import CorrelationMethod
from otpulse.domain.events import EventView

CANDIDATE_ROLE = "Potential root cause candidate"
MAX_FOLLOWERS_EXAMINED = 40
"""Different followers examined per activation when searching for sequences."""
MAX_EVENTS_EXAMINED = 400
"""Events examined per activation, which bounds the work during a flood."""
MAX_SEQUENCE_LENGTH = 6
SAME_EQUIPMENT, RELATED_EQUIPMENT, SAME_AREA, UNRELATED = 1.0, 0.8, 0.5, 0.0


@dataclass(frozen=True, slots=True)
class Member:
    event_id: int
    offset_seconds: float
    role: str
    group_index: int = 0


@dataclass(frozen=True, slots=True)
class Correlation:
    method: CorrelationMethod
    title: str
    window_start: datetime
    window_end: datetime
    members: tuple[Member, ...]
    strength: float
    strength_parts: dict[str, float]
    metrics: dict[str, Any]
    explanation: str
    shared_equipment_id: int | None = None
    shared_area_id: int | None = None
    key: str = ""

    @property
    def fingerprint(self) -> str:
        text = f"{self.method.value}|{self.key}|{self.window_start.isoformat()}"
        return hashlib.sha256(text.encode()).hexdigest()


def correlate(
    events: Sequence[EventView], as_of: datetime, params: CorrelationParams
) -> list[Correlation]:
    """Return every correlation. ``events`` must be ordered by activation time."""
    if not params.enabled or not events:
        return []
    return _Correlator(events, as_of, params).run()


def _family(event: EventView) -> int:
    """The asset an event belongs to for grouping: its parent asset, or itself."""
    return event.parent_equipment_id or event.equipment_id


def _first_per_alarm(group: Sequence[EventView]) -> list[EventView]:
    firsts: dict[int, EventView] = {}
    for event in group:
        firsts.setdefault(event.definition_id, event)
    return list(firsts.values())


class _Correlator:
    def __init__(
        self, events: Sequence[EventView], as_of: datetime, params: CorrelationParams
    ) -> None:
        self.events = events
        self.params = params
        self.window = timedelta(seconds=params.window_seconds)
        self.follow = FollowStatistics(events, as_of, self.window)
        self.names = {event.equipment_id: event.equipment for event in events}

    def run(self) -> list[Correlation]:
        found: list[Correlation] = []
        groups: list[tuple[list[EventView], Correlation]] = []
        for group in self._groups(_family, self.window):
            alarms = _first_per_alarm(group)
            if len(alarms) >= 2:
                groups.append((alarms, self._group(CorrelationMethod.EQUIPMENT, group, alarms)))
        for group in self._groups(lambda event: event.area_id, self.window):
            alarms = _first_per_alarm(group)
            if len(alarms) >= 3 and len({_family(event) for event in alarms}) >= 2:
                groups.append((alarms, self._group(CorrelationMethod.AREA, group, alarms)))
        found += [correlation for _, correlation in groups]
        short = timedelta(seconds=self.params.time_window_seconds)
        for group in self._groups(lambda _event: 0, short):
            alarms = _first_per_alarm(group)
            if len(alarms) >= 3 and len({event.area_id for event in alarms}) >= 2:
                found.append(self._group(CorrelationMethod.TIME, group, alarms))
        found += self._sequences()
        found += self._candidates(groups)
        return sorted(found, key=lambda item: (item.window_start, item.method, item.title))

    # --- groups ---------------------------------------------------------------------------

    def _groups(
        self, key: Callable[[EventView], Hashable], gap: timedelta
    ) -> list[list[EventView]]:
        span = timedelta(minutes=self.params.max_span_minutes)
        latest: dict[Hashable, list[EventView]] = {}
        groups: list[list[EventView]] = []
        for event in self.events:
            group = latest.get(key(event))
            if (
                group is not None
                and event.activated_at - group[-1].activated_at <= gap
                and event.activated_at - group[0].activated_at <= span
            ):
                group.append(event)
            else:
                latest[key(event)] = [event]
                groups.append(latest[key(event)])
        return groups

    def _group(
        self, method: CorrelationMethod, group: list[EventView], alarms: list[EventView]
    ) -> Correlation:
        first = alarms[0]
        relation, shared = self._relation(alarms)
        gap = (
            self.params.time_window_seconds
            if method is CorrelationMethod.TIME
            else self.params.window_seconds
        )
        offsets = [(event.activated_at - first.activated_at).total_seconds() for event in alarms]
        mean_gap = offsets[-1] / (len(offsets) - 1)
        followers = [event.definition_id for event in alarms[1:]]
        parts = {
            "closeness": max(0.0, 1 - mean_gap / gap),
            "relation": relation,
            "recurrence": self.follow.recurrence(first.definition_id, followers),
        }
        areas = sorted({event.area for event in alarms})
        if method is CorrelationMethod.EQUIPMENT and shared:
            key, place = _family(first), shared[1]
            reason = (
                f"they are on the same equipment, {place}"
                if relation == SAME_EQUIPMENT
                else f"their equipment is connected through {place}"
            )
        elif method is CorrelationMethod.AREA:
            key, place = first.area_id, first.area
            reason = f"their equipment is in the same area, {place}"
        else:
            key, place = 0, f"{len(areas)} areas"
            reason = f"they activated almost together, in different areas ({', '.join(areas)})"
        return Correlation(
            method=method,
            title=f"{place}: {len(alarms)} alarms, first {first.alarm}",
            window_start=first.activated_at,
            window_end=alarms[-1].activated_at,
            members=tuple(
                Member(event.event_id, offset, "First" if index == 0 else "Followed")
                for index, (event, offset) in enumerate(zip(alarms, offsets, strict=True))
            ),
            strength=self._strength(parts),
            strength_parts=_rounded(parts),
            metrics={
                "distinct_alarms": len(alarms),
                "activations": len(group),
                "span_seconds": offsets[-1],
                "mean_gap_seconds": round(mean_gap, 1),
                "equipment_count": len({event.equipment_id for event in alarms}),
            },
            explanation=(
                f"{len(alarms)} different alarms activated within {format_span(offsets[-1])}. "
                f"They are associated because {reason}. {first.alarm} came first. "
                f"{self._recurrence_text(first, parts['recurrence'])}"
            ),
            shared_equipment_id=shared[0] if shared else None,
            shared_area_id=first.area_id if len(areas) == 1 else None,
            key=str(key),
        )

    def _relation(self, alarms: Sequence[EventView]) -> tuple[float, tuple[int, str] | None]:
        """How closely the assets are related, and the shared asset when there is one."""
        if len({event.equipment_id for event in alarms}) == 1:
            return SAME_EQUIPMENT, (alarms[0].equipment_id, alarms[0].equipment)
        families = {_family(event) for event in alarms}
        if len(families) == 1:
            parent = families.pop()
            return RELATED_EQUIPMENT, (parent, self.names.get(parent, alarms[0].equipment))
        if len({event.area_id for event in alarms}) == 1:
            return SAME_AREA, None
        return UNRELATED, None

    def _strength(self, parts: dict[str, float]) -> float:
        total = (
            self.params.weight_closeness * parts["closeness"]
            + self.params.weight_relation * parts["relation"]
            + self.params.weight_recurrence * parts["recurrence"]
        )
        return round(total, 3)

    def _recurrence_text(self, first: EventView, recurrence: float) -> str:
        count = len(self.follow.activations(first.definition_id))
        if recurrence == 0:
            return f"No recurring pattern is established ({first.alarm} activated {count}×)."
        return (
            f"At least one of these alarms followed within {self.params.window_seconds:g} s in "
            f"{recurrence:.0%} of the {count} activations of {first.alarm}."
        )

    # --- sequences ------------------------------------------------------------------------

    def _sequences(self) -> list[Correlation]:
        followers = self._consistent_followers()
        led = {other for others in followers.values() for other in others}
        return [
            self._sequence(leader_id, others)
            for leader_id, others in followers.items()
            if leader_id not in led  # otherwise a longer sequence already contains it
        ]

    def _consistent_followers(self) -> dict[int, list[int]]:
        """Followers of each alarm that pass the occurrence, consistency and chance tests."""
        pairs: dict[tuple[int, int], int] = defaultdict(int)
        for index, event in enumerate(self.events):
            for follower in self._followers_of(index):
                pairs[event.definition_id, follower] += 1
        result: dict[int, list[int]] = defaultdict(list)
        for (leader, follower), count in pairs.items():
            if count < self.params.min_occurrences or count <= pairs.get((follower, leader), 0):
                continue
            share = self.follow.follow_share(leader, follower)
            if (
                share >= self.params.min_consistency
                and share >= self.params.min_lift * self.follow.chance(follower)
            ):
                result[leader].append(follower)
        return result

    def _followers_of(self, index: int) -> set[int]:
        """Related alarms that activate after event ``index`` and within the window."""
        event = self.events[index]
        limit = event.activated_at + self.window
        followers: set[int] = set()
        for later in self.events[index + 1 : index + 1 + MAX_EVENTS_EXAMINED]:
            if later.activated_at > limit or len(followers) >= MAX_FOLLOWERS_EXAMINED:
                break
            if later.activated_at == event.activated_at:
                continue
            if later.definition_id == event.definition_id:
                continue
            if later.area_id == event.area_id or _family(later) == _family(event):
                followers.add(later.definition_id)
        return followers

    def _sequence(self, leader_id: int, follower_ids: list[int]) -> Correlation:
        leaders = self.follow.activations(leader_id)
        lags: dict[int, list[float]] = defaultdict(list)
        occurrences: list[list[EventView]] = []
        for event in leaders:
            chain = [event]
            for follower_id in follower_ids:
                follower = self.follow.first_follower(event, follower_id)
                if follower is not None:
                    chain.append(follower)
                    lag = (follower.activated_at - event.activated_at).total_seconds()
                    lags[follower_id].append(lag)
            if len(chain) > 1:
                occurrences.append(chain)
        ordered = sorted(follower_ids, key=lambda item: median(lags[item]))
        ordered = ordered[: MAX_SEQUENCE_LENGTH - 1]
        position = {leader_id: 0} | {item: n for n, item in enumerate(ordered, start=1)}
        alarms = [self.follow.activations(item)[0] for item in position]
        names = [event.alarm for event in alarms]
        medians = [round(median(lags[item]), 1) for item in ordered]
        shares = [self.follow.follow_share(leader_id, item) for item in ordered]
        chances = [self.follow.chance(item) for item in ordered]
        relation, shared = self._relation(alarms)
        parts = {
            "closeness": max(0.0, 1 - medians[0] / self.params.window_seconds),
            "relation": relation,
            "recurrence": mean(shares),
        }
        members = [
            Member(
                event.event_id,
                (event.activated_at - chain[0].activated_at).total_seconds(),
                f"Step {position[event.definition_id] + 1}",
                number,
            )
            for number, chain in enumerate(occurrences)
            for event in sorted(chain, key=lambda item: item.activated_at)
            if event.definition_id in position
        ]
        return Correlation(
            method=CorrelationMethod.SEQUENCE,
            title=" → ".join(names),
            window_start=occurrences[0][0].activated_at,
            window_end=max(event.activated_at for event in occurrences[-1]),
            members=tuple(members),
            strength=self._strength(parts),
            strength_parts=_rounded(parts),
            metrics={
                "sequence": names,
                "occurrences": len(occurrences),
                "leader_activations": len(leaders),
                "median_lags_seconds": medians,
                "follow_shares": [round(share, 3) for share in shares],
                "chance_shares": [round(chance, 3) for chance in chances],
            },
            explanation=(
                f"{names[0]} was followed by {', then '.join(names[1:])} within "
                f"{self.params.window_seconds:g} s in {len(occurrences)} of its {len(leaders)} "
                f"activations. {names[1]} came {format_span(medians[0])} later (median). It "
                f"followed in {shares[0]:.0%} of cases; chance alone would give about "
                f"{chances[0]:.1%}."
            ),
            shared_equipment_id=shared[0] if shared else None,
            shared_area_id=(
                alarms[0].area_id if len({event.area_id for event in alarms}) == 1 else None
            ),
            key=str(leader_id),
        )

    # --- candidates -----------------------------------------------------------------------

    def _candidates(self, groups: list[tuple[list[EventView], Correlation]]) -> list[Correlation]:
        """One candidate per upset: the group that covers more alarms is preferred."""
        results: list[Correlation] = []
        used: set[int] = set()
        for alarms, group in sorted(groups, key=lambda item: -len(item[0])):
            first = alarms[0]
            lead = (alarms[1].activated_at - first.activated_at).total_seconds()
            if (
                lead <= 0
                or group.strength < self.params.candidate_strength
                or any(event.event_id in used for event in alarms)
            ):
                continue
            used.update(event.event_id for event in alarms)
            basis = "equipment" if group.method is CorrelationMethod.EQUIPMENT else "area"
            results.append(
                Correlation(
                    method=CorrelationMethod.CAUSAL_CANDIDATE,
                    title=f"{first.alarm} came before {_count(len(alarms) - 1, 'related alarm')}",
                    window_start=group.window_start,
                    window_end=group.window_end,
                    members=tuple(
                        Member(
                            member.event_id,
                            member.offset_seconds,
                            CANDIDATE_ROLE if index == 0 else "Followed",
                        )
                        for index, member in enumerate(group.members)
                    ),
                    strength=group.strength,
                    strength_parts=group.strength_parts,
                    metrics={**group.metrics, "lead_seconds": lead, "based_on": basis},
                    explanation=(
                        f"{first.alarm} activated {format_span(lead)} before the first of "
                        f"{_count(len(alarms) - 1, 'alarm')} on the same {basis}. "
                        f"{self._recurrence_text(first, group.strength_parts['recurrence'])} "
                        "Being first is not proof of cause. Check it against the process."
                    ),
                    shared_equipment_id=group.shared_equipment_id,
                    shared_area_id=group.shared_area_id,
                    key=f"{basis}:{first.definition_id}",
                )
            )
        return results


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _rounded(parts: dict[str, float]) -> dict[str, float]:
    return {name: round(value, 3) for name, value in parts.items()}
