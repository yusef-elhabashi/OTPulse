"""Repeated alarm detection.

Activations of one alarm that follow the previous one within ``merge_seconds`` are merged
into one occurrence. ``min_occurrences`` occurrences starting within ``window_minutes`` make
the alarm repeated.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from otpulse.detection.findings import (
    Evidence,
    Finding,
    by_definition,
    find_episodes,
    format_span,
    highest_priority,
)
from otpulse.detection.params import RepeatedParams
from otpulse.domain.enums import DetectionAlgorithm
from otpulse.domain.events import EventView


def detect_repeated(
    events: Sequence[EventView], as_of: datetime, params: RepeatedParams
) -> list[Finding]:
    """``events`` must be ordered by activation time."""
    window = timedelta(minutes=params.window_minutes)
    merge = timedelta(seconds=params.merge_seconds)
    findings = []
    for group in by_definition(events).values():
        occurrences: list[list[EventView]] = []
        for event in group:
            if occurrences and event.activated_at - occurrences[-1][-1].activated_at <= merge:
                occurrences[-1].append(event)
            else:
                occurrences.append([event])
        times = [occurrence[0].activated_at for occurrence in occurrences]
        for episode in find_episodes(times, window, params.min_occurrences):
            chosen = occurrences[episode.first : episode.last + 1]
            ongoing = as_of - times[episode.last] <= window
            findings.append(_finding(chosen, times[episode.trigger], episode.peak, ongoing, params))
    return findings


def _finding(
    occurrences: Sequence[Sequence[EventView]],
    triggered_at: datetime,
    peak: int,
    ongoing: bool,
    params: RepeatedParams,
) -> Finding:
    members = [event for occurrence in occurrences for event in occurrence]
    alarm = members[0]
    start, end = members[0].activated_at, members[-1].activated_at
    span = (end - start).total_seconds()
    return Finding(
        algorithm=DetectionAlgorithm.REPEATED,
        severity=highest_priority(members),
        subject=alarm.alarm,
        window_start=start,
        window_end=end,
        triggered_at=triggered_at,
        thresholds=params.thresholds(),
        metrics={
            "occurrences": len(occurrences),
            "activations": len(members),
            "peak_in_window": peak,
            "mean_interval_minutes": round(span / 60 / (len(occurrences) - 1), 1),
        },
        explanation=(
            f"{alarm.alarm} came back {len(occurrences)} times in {format_span(span)}. Up to "
            f"{peak} occurrences fell within {params.window_minutes:g} minutes; "
            f"{params.min_occurrences} are enough to count as repeated."
        ),
        evidence=tuple(
            Evidence(event.event_id, event.activated_at, f"Occurrence {number}")
            for number, occurrence in enumerate(occurrences, start=1)
            for event in occurrence
        ),
        ongoing=ongoing,
        definition_id=alarm.definition_id,
        equipment_id=alarm.equipment_id,
        area_id=alarm.area_id,
    )
