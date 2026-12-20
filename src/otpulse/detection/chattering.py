"""Chattering alarm detection.

Looks for ``min_activations`` activations of one alarm within ``window_seconds``. A recorded
clear between consecutive activations is required: that is what shows the alarm really
switched off and on, rather than being logged more than once.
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
from otpulse.detection.params import ChatteringParams
from otpulse.domain.enums import DetectionAlgorithm
from otpulse.domain.events import EventView


def detect_chattering(
    events: Sequence[EventView], as_of: datetime, params: ChatteringParams
) -> list[Finding]:
    """``events`` must be ordered by activation time."""
    window = timedelta(seconds=params.window_seconds)
    findings = []
    for group in by_definition(events).values():
        for cycles in _cleared_runs(group):
            times = [event.activated_at for event in cycles]
            for episode in find_episodes(times, window, params.min_activations):
                members = cycles[episode.first : episode.last + 1]
                ongoing = as_of - members[-1].activated_at <= window
                findings.append(
                    _finding(members, times[episode.trigger], episode.peak, ongoing, params)
                )
    return findings


def _cleared_runs(group: Sequence[EventView]) -> list[list[EventView]]:
    """Split one alarm's events wherever the clear between two activations is not recorded."""
    runs: list[list[EventView]] = [[]]
    for event in group:
        if runs[-1] and runs[-1][-1].cleared_at is None:
            runs.append([])
        runs[-1].append(event)
    return runs


def _finding(
    members: Sequence[EventView],
    triggered_at: datetime,
    peak: int,
    ongoing: bool,
    params: ChatteringParams,
) -> Finding:
    alarm = members[0]
    start, end = members[0].activated_at, members[-1].activated_at
    span = (end - start).total_seconds()
    evidence = []
    for number, event in enumerate(members, start=1):
        active = event.duration_seconds
        note = f"Activation {number}, " + (
            "clear not recorded" if active is None else f"active for {format_span(active)}"
        )
        evidence.append(Evidence(event.event_id, event.activated_at, note))
    return Finding(
        algorithm=DetectionAlgorithm.CHATTERING,
        severity=highest_priority(members),
        subject=alarm.alarm,
        window_start=start,
        window_end=end,
        triggered_at=triggered_at,
        thresholds=params.thresholds(),
        metrics={
            "activations": len(members),
            "peak_in_window": peak,
            "duration_seconds": span,
            "mean_interval_seconds": round(span / (len(members) - 1), 1),
        },
        explanation=(
            f"{alarm.alarm} activated {len(members)} times in {format_span(span)}, clearing in "
            f"between. Up to {peak} activations fell within {params.window_seconds:g} s; "
            f"{params.min_activations} are enough to count as chattering."
        ),
        evidence=tuple(evidence),
        ongoing=ongoing,
        definition_id=alarm.definition_id,
        equipment_id=alarm.equipment_id,
        area_id=alarm.area_id,
    )
