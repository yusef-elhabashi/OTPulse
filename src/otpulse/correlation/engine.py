"""Find related alarm events.

Methods:

* EQUIPMENT: different alarms on one asset, or on an asset and its parent or siblings.
* AREA: alarms on different assets of one area.
* TIME: alarms on different assets of one area that activate almost together.
* SEQUENCE: a first alarm that the same followers keep following, more often than chance.
* CAUSAL_CANDIDATE: the first alarm of a strong equipment group or repeated sequence.

Groups chain alarms whose activations are at most one gap apart. Each alarm is listed once
per group, at its first activation there, so a chattering alarm does not fill the evidence.
A group with too many alarms, or over too long a time, is split.

Sharing an area or a moment does not make a candidate: during a plant-wide upset, unrelated
alarms share both. A candidate also needs several alarms, has to stand out from the unrelated
alarms around it, and cannot be the later part of a split group. Its first alarm must either
start a sequence that keeps returning, or the group must be too unlikely for a coincidence at
the rate at which alarms arrive.
The strength score describes how closely events are associated. It is not a probability of
cause.
"""

from __future__ import annotations

import hashlib
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import mean, median
from typing import Any

from otpulse.correlation.params import CorrelationParams
from otpulse.correlation.statistics import FollowStatistics, chance_of_at_least
from otpulse.detection.findings import format_span
from otpulse.domain.enums import CorrelationMethod
from otpulse.domain.events import EventView

CANDIDATE_ROLE = "Potential root cause candidate"
EARLIER_ROLE = "Earlier, no established relation"
WEEK_SECONDS = 7 * 86_400
MOST_WEEKS_STATED = 10_000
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


@dataclass(slots=True)
class _Run:
    """Consecutive activations that belong to one group."""

    events: list[EventView]
    firsts: dict[int, EventView] = field(default_factory=dict)
    """The first activation of each alarm, in time order."""
    continues: bool = False
    """The later part of a longer run that was split."""
    split: bool = False

    def __post_init__(self) -> None:
        self.firsts = {self.events[0].definition_id: self.events[0]}

    def add(self, event: EventView) -> None:
        self.events.append(event)
        self.firsts.setdefault(event.definition_id, event)

    @property
    def alarms(self) -> list[EventView]:
        return list(self.firsts.values())


@dataclass(frozen=True, slots=True)
class _Measure:
    """How closely a list of alarms is associated."""

    offsets: list[float]
    mean_gap: float
    relation: float
    shared: tuple[int, str] | None
    parts: dict[str, float]
    strength: float


@dataclass(frozen=True, slots=True)
class _Suspect:
    """A group whose first alarm may be named as a candidate."""

    alarms: list[EventView]
    measure: _Measure
    grouped_by: str
    earlier: tuple[EventView, ...] = ()
    """Alarms of the group before the one that starts a recurring sequence."""

    @property
    def score(self) -> float:
        """Strength times the number of alarms that followed."""
        return round(self.measure.strength * (len(self.alarms) - 1), 3)

    @property
    def order(self) -> tuple[bool, float, datetime]:
        """Best first. A pair comes after every larger group, however strong it is."""
        return len(self.alarms) <= 2, -self.score, self.alarms[0].activated_at


@dataclass(frozen=True, slots=True)
class _Reason:
    """Why a suspect is more than a coincidence."""

    recurring: bool
    unrelated: int
    weeks: float | None = None
    """Weeks until coincidence would produce such a group. None: not needed, or never."""


class _Correlator:
    def __init__(
        self, events: Sequence[EventView], as_of: datetime, params: CorrelationParams
    ) -> None:
        self.events = events
        self.params = params
        self.window = timedelta(seconds=params.window_seconds)
        self.follow = FollowStatistics(events, as_of, self.window)
        self.names = {event.equipment_id: event.equipment for event in events}
        self.times = [event.activated_at for event in events]
        self.followers = self._consistent_followers()
        self.period = max((as_of - events[0].activated_at).total_seconds(), 1.0)
        self.activations = Counter(event.definition_id for event in events)
        self.by_family: dict[int, set[int]] = defaultdict(set)
        self.by_area: dict[int, set[int]] = defaultdict(set)
        """The alarms that ever occurred, by asset family and by area."""
        for event in events:
            self.by_family[_family(event)].add(event.definition_id)
            self.by_area[event.area_id].add(event.definition_id)

    def run(self) -> list[Correlation]:
        found: list[Correlation] = []
        suspects: list[_Suspect] = []
        for run in self._runs(_family, self.window):
            if len(run.firsts) >= 2:
                found.append(self._group(CorrelationMethod.EQUIPMENT, run))
                if not run.continues:
                    suspects.append(self._suspect(run.alarms, CorrelationMethod.EQUIPMENT))
        by_area: set[tuple[int, ...]] = set()
        for run in self._runs(lambda event: event.area_id, self.window):
            if _spans_assets(run):
                found.append(self._group(CorrelationMethod.AREA, run))
                by_area.add(_event_ids(run))
        short = timedelta(seconds=self.params.time_window_seconds)
        for run in self._runs(lambda event: event.area_id, short):
            if _spans_assets(run) and _event_ids(run) not in by_area:
                found.append(self._group(CorrelationMethod.TIME, run))
        for sequence, occurrences in self._sequences():
            found.append(sequence)
            suspects += [self._suspect(chain, CorrelationMethod.SEQUENCE) for chain in occurrences]
        found += self._candidates(suspects)
        return sorted(found, key=lambda item: (item.window_start, item.method, item.title))

    # --- groups ---------------------------------------------------------------------------

    def _runs(self, key: Callable[[EventView], Hashable], gap: timedelta) -> list[_Run]:
        span = timedelta(minutes=self.params.max_span_minutes)
        latest: dict[Hashable, _Run] = {}
        runs: list[_Run] = []
        for event in self.events:
            run = latest.get(key(event))
            near = run is not None and event.activated_at - run.events[-1].activated_at <= gap
            if (
                run is not None
                and near
                and event.activated_at - run.events[0].activated_at <= span
                and (
                    event.definition_id in run.firsts
                    or len(run.firsts) < self.params.max_group_size
                )
            ):
                run.add(event)
                continue
            if run is not None and near:
                run.split = True
            latest[key(event)] = _Run([event], continues=near, split=near)
            runs.append(latest[key(event)])
        return runs

    def _measure(self, alarms: Sequence[EventView], gap: float) -> _Measure:
        first = alarms[0]
        relation, shared = self._relation(alarms)
        offsets = [(event.activated_at - first.activated_at).total_seconds() for event in alarms]
        mean_gap = offsets[-1] / (len(offsets) - 1)
        followers = [event.definition_id for event in alarms[1:]]
        parts = {
            "closeness": max(0.0, 1 - mean_gap / gap),
            "relation": relation,
            "recurrence": self.follow.recurrence(first.definition_id, followers),
        }
        return _Measure(offsets, mean_gap, relation, shared, parts, self._strength(parts))

    def _group(self, method: CorrelationMethod, run: _Run) -> Correlation:
        alarms = run.alarms
        first = alarms[0]
        params = self.params
        measure = self._measure(
            alarms,
            params.time_window_seconds
            if method is CorrelationMethod.TIME
            else params.window_seconds,
        )
        shared, offsets = measure.shared, measure.offsets
        if method is CorrelationMethod.EQUIPMENT and shared:
            key, place = str(_family(first)), shared[1]
            reason = (
                f"they are on the same equipment, {place}"
                if measure.relation == SAME_EQUIPMENT
                else f"their equipment is connected through {place}"
            )
        else:
            key, place = str(first.area_id), first.area
            reason = f"their equipment is in the same area, {place}"
            if method is CorrelationMethod.TIME:
                reason = f"they activated almost together in one area, {place}"
        if run.continues:  # parts of one run can start at the same moment
            key += f":{first.definition_id}"
        split = (
            f" A longer run of alarms was split: a group holds at most {params.max_group_size} "
            f"alarms and {params.max_span_minutes:g} minutes."
            if run.split
            else ""
        )
        return Correlation(
            method=method,
            title=f"{place}: {len(alarms)} alarms, first {first.alarm}",
            window_start=first.activated_at,
            window_end=alarms[-1].activated_at,
            members=tuple(
                Member(event.event_id, offset, "First" if index == 0 else "Followed")
                for index, (event, offset) in enumerate(zip(alarms, offsets, strict=True))
            ),
            strength=measure.strength,
            strength_parts=_rounded(measure.parts),
            metrics={
                "grouped_by": method.value.lower(),
                "distinct_alarms": len(alarms),
                "activations": len(run.events),
                "span_seconds": offsets[-1],
                "mean_gap_seconds": round(measure.mean_gap, 1),
                "equipment_count": len({event.equipment_id for event in alarms}),
                "split": run.split,
            },
            explanation=(
                f"Grouped by {method.value.lower()}. "
                f"{len(alarms)} different alarms activated within {format_span(offsets[-1])}. "
                f"They are associated because {reason}. {first.alarm} came first. "
                f"{self._recurrence_text(first, measure.parts['recurrence'])}{split}"
            ),
            shared_equipment_id=shared[0] if shared else None,
            shared_area_id=_shared_area(alarms),
            key=key,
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

    def _sequences(self) -> list[tuple[Correlation, list[list[EventView]]]]:
        """Every sequence, with the alarms of each time it occurred."""
        led = {other for others in self.followers.values() for other in others}
        return [
            self._sequence(leader_id, others)
            for leader_id, others in self.followers.items()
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

    def _sequence(
        self, leader_id: int, follower_ids: list[int]
    ) -> tuple[Correlation, list[list[EventView]]]:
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
        chains = [
            sorted(
                (event for event in chain if event.definition_id in position),
                key=lambda item: item.activated_at,
            )
            for chain in occurrences
        ]
        members = [
            Member(
                event.event_id,
                (event.activated_at - chain[0].activated_at).total_seconds(),
                f"Step {position[event.definition_id] + 1}",
                number,
            )
            for number, chain in enumerate(chains)
            for event in chain
        ]
        sequence = Correlation(
            method=CorrelationMethod.SEQUENCE,
            title=" → ".join(names),
            window_start=occurrences[0][0].activated_at,
            window_end=max(event.activated_at for event in occurrences[-1]),
            members=tuple(members),
            strength=self._strength(parts),
            strength_parts=_rounded(parts),
            metrics={
                "grouped_by": "sequence",
                "sequence": names,
                "occurrences": len(occurrences),
                "leader_activations": len(leaders),
                "median_lags_seconds": medians,
                "follow_shares": [round(share, 3) for share in shares],
                "chance_shares": [round(chance, 3) for chance in chances],
            },
            explanation=(
                f"Grouped by sequence. {names[0]} was followed by "
                f"{', then '.join(names[1:])} within "
                f"{self.params.window_seconds:g} s in {len(occurrences)} of its {len(leaders)} "
                f"activations. {names[1]} came {format_span(medians[0])} later (median). It "
                f"followed in {shares[0]:.0%} of cases; chance alone would give about "
                f"{chances[0]:.1%}."
            ),
            shared_equipment_id=shared[0] if shared else None,
            shared_area_id=_shared_area(alarms),
            key=str(leader_id),
        )
        return sequence, [chain for chain in chains if len(chain) > 1]

    # --- candidates -----------------------------------------------------------------------

    def _suspect(self, alarms: list[EventView], method: CorrelationMethod) -> _Suspect:
        """The first alarm leads, unless the group ranks higher from a later one.

        That needs a later alarm that starts a sequence which keeps returning. The alarms before
        it are then coincidences, which weaken the group, and are listed as such.
        """
        starts = [0, *(n for n in range(1, len(alarms) - 1) if self._recurs(alarms[n:]))]
        options = [
            _Suspect(
                alarms[start:],
                self._measure(alarms[start:], self.params.window_seconds),
                method.value.lower(),
                tuple(alarms[:start]),
            )
            for start in starts
        ]
        return max(options, key=lambda item: item.score)

    def _recurs(self, alarms: Sequence[EventView]) -> bool:
        """One of the later alarms keeps following the first one."""
        followers = self.followers.get(alarms[0].definition_id, ())
        return any(event.definition_id in followers for event in alarms[1:])

    def _candidates(self, suspects: list[_Suspect]) -> list[Correlation]:
        """One candidate per upset, ranked by size and strength together."""
        chosen: list[tuple[_Suspect, _Reason]] = []
        used: set[int] = set()
        for suspect in sorted(suspects, key=lambda item: item.order):
            alarms = suspect.alarms
            if (
                len(alarms) < self.params.candidate_min_alarms
                or suspect.measure.strength < self.params.candidate_strength
                or alarms[1].activated_at <= alarms[0].activated_at
                or any(event.event_id in used for event in alarms)
            ):
                continue
            reason = self._reason(alarms)
            if reason is None:
                continue
            used.update(event.event_id for event in (*suspect.earlier, *alarms))
            chosen.append((suspect, reason))
        return [
            self._candidate(suspect, reason, rank, len(chosen))
            for rank, (suspect, reason) in enumerate(chosen, start=1)
        ]

    def _reason(self, alarms: Sequence[EventView]) -> _Reason | None:
        """Why the group is more than a coincidence, or None when it may be one."""
        unrelated = self._unrelated_around(alarms)
        if unrelated / (unrelated + len(alarms)) > self.params.candidate_max_unrelated:
            return None
        if self._recurs(alarms):
            return _Reason(True, unrelated)
        per_week = self._chance_per_week(alarms)
        if per_week * self.params.candidate_chance_weeks > 1:
            return None
        return _Reason(False, unrelated, round(1 / per_week, 1) if per_week > 1e-9 else None)

    def _chance_per_week(self, alarms: Sequence[EventView]) -> float:
        """How many groups like this one coincidence would produce per week.

        The first alarm is given. The question is how often at least as many others of the same
        equipment follow within the same time, at the usual rate of that equipment plus the rate
        at which alarms arrive elsewhere in the plant at that moment.
        """
        first, last = alarms[0].activated_at, alarms[-1].activated_at
        span = max((last - first).total_seconds(), 1.0)
        own = {alarm for event in alarms for alarm in self.by_family[_family(event)]}
        # One activation is added, so that equipment without other alarms is not beyond chance.
        others = sum(self.activations[alarm] for alarm in own) - len(alarms) + 1
        usual = others / self.period * span
        now = len(own) * self._rate_elsewhere(alarms, first, last) * span
        chance = chance_of_at_least(len(alarms) - 1, usual + now)
        return chance * len(self.events) / self.period * WEEK_SECONDS

    def _rate_elsewhere(
        self, alarms: Sequence[EventView], first: datetime, last: datetime
    ) -> float:
        """Share of the alarms in other areas that activate per second at the time of the group.

        An upset that was under way before the group, or runs at the same time, raises it. One
        that begins later does not, because it can be a consequence.
        """
        areas = {event.area_id for event in alarms}
        known = {alarm for area, ids in self.by_area.items() if area not in areas for alarm in ids}
        if not known:
            return 0.0
        before = timedelta(minutes=self.params.max_span_minutes)
        rates = []
        for start, end in ((first - self.window, last + self.window), (first - before, last)):
            low, high = bisect_left(self.times, start), bisect_right(self.times, end)
            active = {event.definition_id for event in self.events[low:high]} & known
            rates.append(len(active) / len(known) / (end - start).total_seconds())
        return max(rates)

    def _unrelated_around(self, alarms: Sequence[EventView]) -> int:
        """Different alarms on other equipment, from one gap before the group to one after it."""
        families = {_family(event) for event in alarms}
        related = {event.definition_id for event in alarms}
        related.update(self.followers.get(alarms[0].definition_id, ()))
        start = bisect_left(self.times, alarms[0].activated_at - self.window)
        end = bisect_right(self.times, alarms[-1].activated_at + self.window)
        return len(
            {
                event.definition_id
                for event in self.events[start:end]
                if event.definition_id not in related and _family(event) not in families
            }
        )

    def _candidate(self, suspect: _Suspect, reason: _Reason, rank: int, total: int) -> Correlation:
        alarms, measure = suspect.alarms, suspect.measure
        first, others = alarms[0], _count(len(alarms) - 1, "related alarm")
        lead = measure.offsets[1]
        basis = (
            "on the same or connected equipment"
            if suspect.grouped_by == "equipment"
            else "in a sequence that keeps returning"
        )
        return Correlation(
            method=CorrelationMethod.CAUSAL_CANDIDATE,
            title=f"{first.alarm} came before {others}",
            window_start=first.activated_at,
            window_end=alarms[-1].activated_at,
            members=tuple(
                Member(event.event_id, offset, CANDIDATE_ROLE if index == 0 else "Followed")
                for index, (event, offset) in enumerate(zip(alarms, measure.offsets, strict=True))
            )
            + tuple(
                Member(
                    event.event_id,
                    (event.activated_at - first.activated_at).total_seconds(),
                    EARLIER_ROLE,
                )
                for event in suspect.earlier
            ),
            strength=measure.strength,
            strength_parts=_rounded(measure.parts),
            metrics={
                "grouped_by": suspect.grouped_by,
                "rank": rank,
                "rank_score": suspect.score,
                "distinct_alarms": len(alarms),
                "unrelated_alarms": reason.unrelated,
                "recurring": reason.recurring,
                "chance_weeks": reason.weeks,
                "earlier_alarms": [event.alarm for event in suspect.earlier],
                "span_seconds": measure.offsets[-1],
                "mean_gap_seconds": round(measure.mean_gap, 1),
                "lead_seconds": lead,
            },
            explanation=(
                f"Grouped by {suspect.grouped_by}. {first.alarm} activated {format_span(lead)} "
                f"before the first of {others} {basis}. "
                f"Rank {rank} of {total}, by strength and number of alarms. "
                f"{self._recurrence_text(first, measure.parts['recurrence'])} "
                f"{_reason_text(first, reason)}{_earlier_text(first, suspect.earlier)} "
                "Being first is not proof of cause. Check it against the process."
            ),
            shared_equipment_id=measure.shared[0] if measure.shared else None,
            shared_area_id=_shared_area(alarms),
            key=f"{suspect.grouped_by}:{first.definition_id}",
        )


def _reason_text(first: EventView, reason: _Reason) -> str:
    if reason.recurring:
        return f"It is named because {first.alarm} starts a sequence that keeps returning."
    return f"It is named because coincidence would produce such a group {how_often(reason.weeks)}."


def how_often(weeks: float | None) -> str:
    """The rate of chance groups in words. The estimate does not support very large numbers."""
    if weeks is None or weeks > MOST_WEEKS_STATED:
        return f"less than once in {MOST_WEEKS_STATED:,} weeks"
    return f"about once in {float(f'{weeks:.2g}'):,.0f} weeks"


def _earlier_text(first: EventView, earlier: Sequence[EventView]) -> str:
    if not earlier:
        return ""
    names = ", ".join(event.alarm for event in earlier)
    return (
        f" {names} came earlier in the same group, but has no established relation to "
        f"{first.alarm}."
    )


def _spans_assets(run: _Run) -> bool:
    """Enough different alarms, and not merely one asset, which has a group of its own."""
    return len(run.firsts) >= 3 and len({_family(event) for event in run.events}) >= 2


def _event_ids(run: _Run) -> tuple[int, ...]:
    return tuple(event.event_id for event in run.alarms)


def _shared_area(alarms: Sequence[EventView]) -> int | None:
    return alarms[0].area_id if len({event.area_id for event in alarms}) == 1 else None


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _rounded(parts: dict[str, float]) -> dict[str, float]:
    return {name: round(value, 3) for name, value in parts.items()}
