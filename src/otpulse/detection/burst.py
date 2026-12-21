"""Alarm burst detection.

A burst is ``min_activations`` activations within ``window_seconds`` that involve at least
``min_distinct_alarms`` different alarms. The second condition separates a process upset,
which many alarms report at once, from a single chattering alarm. Both must hold in the same
window.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from otpulse.detection.findings import (
    Evidence,
    Finding,
    find_episodes,
    format_span,
    highest_priority,
)
from otpulse.detection.params import BurstParams
from otpulse.domain.enums import DetectionAlgorithm
from otpulse.domain.events import EventView


def detect_bursts(
    events: Sequence[EventView], as_of: datetime, params: BurstParams
) -> list[Finding]:
    """``events`` must be ordered by activation time."""
    window = timedelta(seconds=params.window_seconds)
    times = [event.activated_at for event in events]
    findings = []
    episodes = find_episodes(
        times,
        window,
        params.min_activations,
        kinds=[event.definition_id for event in events],
        min_kinds=params.min_distinct_alarms,
    )
    for episode in episodes:
        members = events[episode.first : episode.last + 1]
        distinct = len({event.definition_id for event in members})
        areas = sorted({event.area for event in members})
        start, end = members[0].activated_at, members[-1].activated_at
        span = (end - start).total_seconds()
        where = f"in {areas[0]}" if len(areas) == 1 else f"across {len(areas)} areas"
        findings.append(
            Finding(
                algorithm=DetectionAlgorithm.BURST,
                severity=highest_priority(members),
                subject=f"{distinct} alarms {where}",
                window_start=start,
                window_end=end,
                triggered_at=times[episode.trigger],
                thresholds=params.thresholds(),
                metrics={
                    "activations": len(members),
                    "distinct_alarms": distinct,
                    "peak_in_window": episode.peak,
                    "duration_seconds": span,
                    "areas": areas,
                },
                explanation=(
                    f"{len(members)} activations of {distinct} different alarms {where} within "
                    f"{format_span(span)}. Up to {episode.peak} fell within "
                    f"{params.window_seconds:g} s; a burst needs {params.min_activations} "
                    f"activations of at least {params.min_distinct_alarms} alarms. "
                    f"First: {members[0].alarm}."
                ),
                evidence=tuple(
                    Evidence(
                        event.event_id,
                        event.activated_at,
                        f"{format_span((event.activated_at - start).total_seconds())} "
                        "after the first alarm",
                    )
                    for event in members
                ),
                ongoing=as_of - end <= window,
                area_id=members[0].area_id if len(areas) == 1 else None,
            )
        )
    return findings
