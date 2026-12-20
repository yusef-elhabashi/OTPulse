"""Alarm flood detection.

A trailing window moves along the activation times. A flood starts at the activation that
brings the window to ``start_count`` and lasts until the window holds fewer than
``end_count`` activations. Two thresholds keep one busy period from being reported as many.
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
    events: Sequence[EventView], as_of: datetime, params: FloodParams
) -> list[Finding]:
    """``events`` must be ordered by activation time."""
    if not params.per_area:
        return _scan(events, as_of, params, None)
    areas: dict[int, list[EventView]] = defaultdict(list)
    for event in events:
        areas[event.area_id].append(event)
    return [
        finding
        for area_events in areas.values()
        for finding in _scan(area_events, as_of, params, area_events[0])
    ]


def _scan(
    events: Sequence[EventView], as_of: datetime, params: FloodParams, area: EventView | None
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
        findings.append(_finding(members, times[trigger], peak, ended_at, params, area))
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
) -> Finding:
    start, end = members[0].activated_at, members[-1].activated_at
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
            "distinct_alarms": len({event.definition_id for event in members}),
            "top_alarms": [{"alarm": name, "activations": count} for name, count in top],
        },
        explanation=(
            f"{len(members)} alarms activated in {format_span((end - start).total_seconds())}. "
            f"The {params.window_minutes:g}-minute count reached the flood threshold of "
            f"{params.start_count} after {reached} and peaked at {peak}. {ending} "
            f"Most frequent: {top[0][0]} ({top[0][1]})."
        ),
        evidence=tuple(
            Evidence(event.event_id, event.activated_at, f"Activation {number} of {len(members)}")
            for number, event in enumerate(members, start=1)
        ),
        ongoing=ended_at is None,
        area_id=area.area_id if area else None,
    )
