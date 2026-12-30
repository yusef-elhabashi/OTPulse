"""Alarm flood detection.

A trailing window moves along the activation times. A flood starts at the activation that
brings the window to ``start_count`` and lasts until the window holds fewer than
``end_count`` activations. Two thresholds keep one busy period from being reported as many.

The raw count decides what is a flood. Every finding also says how much of it is noise: how
many different alarms took part, how many activations remain without chattering alarms, and
which activation was the first-out. That is the earliest one that is neither chattering nor
standing, but only when it can have had a part in the flood: it came before the threshold was
reached, or the genuine alarms are a flood of their own. A later stray alarm is reported as the
first other alarm instead.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta

from otpulse.detection.findings import Evidence, Finding, format_span, highest_priority
from otpulse.detection.params import FloodParams
from otpulse.domain.enums import DetectionAlgorithm
from otpulse.domain.events import EventView


def detect_floods(
    events: Sequence[EventView],
    as_of: datetime,
    params: FloodParams,
    nuisance: Sequence[Finding] = (),
) -> list[Finding]:
    """``events`` must be ordered by activation time.

    ``nuisance`` holds the chattering and standing findings for the same events. Their alarms
    cannot be the first-out of a flood.
    """
    if not params.per_area:
        return _scan(events, as_of, params, None, nuisance)
    areas: dict[int, list[EventView]] = defaultdict(list)
    for event in events:
        areas[event.area_id].append(event)
    return [
        finding
        for area_events in areas.values()
        for finding in _scan(area_events, as_of, params, area_events[0], nuisance)
    ]


def _scan(
    events: Sequence[EventView],
    as_of: datetime,
    params: FloodParams,
    area: EventView | None,
    nuisance: Sequence[Finding],
) -> list[Finding]:
    window = timedelta(minutes=params.window_minutes)
    times = [event.activated_at for event in events]
    findings: list[Finding] = []
    oldest = 0
    next_free = 0
    first = trigger = peak = -1

    def close(last: int, ended_at: datetime | None) -> None:
        nonlocal first, next_free
        members = events[first : last + 1]
        findings.append(_finding(members, times[trigger], peak, ended_at, params, area, nuisance))
        next_free = last + 1
        first = -1

    for index, moment in enumerate([*times, as_of]):
        while oldest < index and moment - times[oldest] > window:
            oldest += 1
            if first >= 0 and index - oldest < params.end_count:
                close(index - 1, times[oldest - 1] + window)
        if index == len(times):
            break
        size = index - oldest + 1
        if first >= 0:
            peak = max(peak, size)
        elif size >= params.start_count:
            first, trigger, peak = max(oldest, next_free), index, size
    if first >= 0:
        close(len(times) - 1, None)
    return findings


def _finding(
    members: Sequence[EventView],
    triggered_at: datetime,
    peak: int,
    ended_at: datetime | None,
    params: FloodParams,
    area: EventView | None,
    nuisance: Sequence[Finding],
) -> Finding:
    start, end = members[0].activated_at, members[-1].activated_at
    chattering, standing = _nuisance_in(nuisance, start, end)
    steady = [event for event in members if event.definition_id not in chattering]
    genuine = [event for event in steady if event.event_id not in standing]
    first_out = _first_out(genuine, triggered_at, params, mixed=len(steady) < len(members))
    other = genuine[0] if genuine and first_out is None else None
    distinct = len({event.definition_id for event in members})
    deduplicated = _deduplicated(members, timedelta(minutes=params.dedup_minutes))
    top = Counter(event.alarm for event in members).most_common(3)
    reached = format_span((triggered_at - start).total_seconds())
    ending = (
        f"It fell below {params.end_count} "
        f"{format_span((ended_at - start).total_seconds())} after the first alarm."
        if ended_at
        else "It had not fallen below the end threshold when the data ends."
    )
    return Finding(
        algorithm=DetectionAlgorithm.ALARM_FLOOD,
        severity=highest_priority(members),
        subject=f"Area {area.area}" if area else "All areas",
        window_start=start,
        window_end=end,
        triggered_at=triggered_at,
        thresholds=params.thresholds(),
        metrics={
            "activations": len(members),
            "peak_count": peak,
            "duration_seconds": (end - start).total_seconds(),
            "distinct_alarms": distinct,
            "activations_without_chattering": len(steady),
            "deduplicated_activations": deduplicated,
            "first_out": first_out.alarm if first_out else None,
            "first_other_alarm": other.alarm if other else None,
            "first_other_seconds": (other.activated_at - start).total_seconds() if other else None,
            "top_alarms": [{"alarm": name, "activations": count} for name, count in top],
        },
        explanation=(
            f"{len(members)} alarms activated in {format_span((end - start).total_seconds())}. "
            f"{_first_out_text(first_out, other, start)} "
            f"The {params.window_minutes:g}-minute count reached the flood threshold of "
            f"{params.start_count} after {reached} and peaked at {peak}. {ending} "
            f"Most frequent: {top[0][0]} ({top[0][1]}). Different alarms: {distinct}. "
            f"Activations without chattering alarms: {len(steady)}. "
            f"Counting each alarm once per {params.dedup_minutes:g} min: {deduplicated}."
        ),
        evidence=_evidence(members, first_out),
        ongoing=ended_at is None,
        area_id=area.area_id if area else None,
    )


def _nuisance_in(
    nuisance: Sequence[Finding], start: datetime, end: datetime
) -> tuple[set[int | None], set[int]]:
    """Alarms that chattered during the flood, and events that turned out to be standing."""
    chattering: set[int | None] = set()
    standing: set[int] = set()
    for finding in nuisance:
        if finding.window_start > end or finding.window_end < start:
            continue
        if finding.algorithm is DetectionAlgorithm.CHATTERING:
            chattering.add(finding.definition_id)
        elif finding.algorithm is DetectionAlgorithm.STANDING:
            standing.update(item.event_id for item in finding.evidence)
    return chattering, standing


def _deduplicated(members: Sequence[EventView], window: timedelta) -> int:
    """Activations that remain when each alarm counts once per ``window``."""
    counted: dict[int, datetime] = {}
    total = 0
    for event in members:
        last = counted.get(event.definition_id)
        if last is None or event.activated_at - last > window:
            counted[event.definition_id] = event.activated_at
            total += 1
    return total


def _first_out(
    genuine: Sequence[EventView], triggered_at: datetime, params: FloodParams, *, mixed: bool
) -> EventView | None:
    """The first alarm of the upset, from the activations that are not chattering or standing.

    ``mixed`` says that chattering alarms took part. The genuine alarms then need not have begun
    with the flood, so a flood of their own is looked for first.
    """
    early = genuine[0] if genuine and genuine[0].activated_at <= triggered_at else None
    if early is not None and not mixed:
        return early
    window, oldest = timedelta(minutes=params.window_minutes), 0
    for index, event in enumerate(genuine):
        while event.activated_at - genuine[oldest].activated_at > window:
            oldest += 1
        if index - oldest + 1 >= params.start_count:
            return genuine[oldest]
    return early


def _first_out_text(first_out: EventView | None, other: EventView | None, start: datetime) -> str:
    if first_out is not None:
        delay = (first_out.activated_at - start).total_seconds()
        when = (
            f"{format_span(delay)} after the flood began" if delay else "at the start of the flood"
        )
        return f"First-out: {first_out.alarm}, {when}."
    if other is None:
        return "First-out: none, because every activation is a chattering or standing alarm."
    return (
        "First-out: none, because chattering or standing alarms alone reached the threshold. "
        f"First other alarm: {other.alarm}, "
        f"{format_span((other.activated_at - start).total_seconds())} after the flood began."
    )


def _evidence(members: Sequence[EventView], first_out: EventView | None) -> tuple[Evidence, ...]:
    """Every activation in time order, except that the first-out leads the list."""
    items = [
        (event, f"Activation {number} of {len(members)}")
        for number, event in enumerate(members, start=1)
    ]
    if first_out is not None:
        items = [
            (event, f"First-out: the first alarm that is not chattering or standing. {note}")
            for event, note in items
            if event is first_out
        ] + [item for item in items if item[0] is not first_out]
    return tuple(Evidence(event.event_id, event.activated_at, note) for event, note in items)
