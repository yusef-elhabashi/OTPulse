"""Standing alarm detection.

An alarm is standing once it has been active for ``min_hours`` without a break. Alarms that
are still active are judged at the end of the available data, not at today's date. Alarms
whose clear was never recorded are skipped, because how long they lasted is unknown.

Each finding says whether the log marks the alarm as suppressed, bypassed, under maintenance
or out of service. Without such a statement the classification is unknown: how long an alarm
stands, or how urgent it is, does not show whether the process or the instrument is at fault.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from otpulse.detection.findings import Evidence, Finding, format_span
from otpulse.detection.params import StandingParams
from otpulse.domain.enums import DetectionAlgorithm, StandingClass
from otpulse.domain.events import EventView


def detect_standing(
    events: Sequence[EventView], as_of: datetime, params: StandingParams
) -> list[Finding]:
    limit = timedelta(hours=params.min_hours)
    findings = []
    for event in events:
        if event.cleared_at is None and not event.state.is_active:
            continue
        end = event.cleared_at or as_of
        if end - event.activated_at < limit:
            continue
        active = event.cleared_at is None
        seconds = (end - event.activated_at).total_seconds()
        ending = "and was still active when the data ends" if active else "before it cleared"
        acknowledged = "acknowledged" if event.acknowledged_at else "not acknowledged"
        findings.append(
            Finding(
                algorithm=DetectionAlgorithm.STANDING,
                severity=event.priority,
                subject=event.alarm,
                window_start=event.activated_at,
                window_end=end,
                triggered_at=event.activated_at + limit,
                thresholds=params.thresholds(),
                metrics={
                    "active_hours": round(seconds / 3600, 2),
                    "acknowledged": event.acknowledged_at is not None,
                    "classification": event.inhibits.classification.value,
                },
                explanation=(
                    f"{event.alarm} was active for {format_span(seconds)} {ending}. "
                    f"The limit is {params.min_hours:g} h. It was {acknowledged}. "
                    f"{_classification_text(event)}"
                ),
                evidence=(
                    Evidence(
                        event.event_id,
                        event.activated_at,
                        f"Active for {format_span(seconds)}, {acknowledged}",
                    ),
                ),
                ongoing=active,
                definition_id=event.definition_id,
                equipment_id=event.equipment_id,
                area_id=event.area_id,
            )
        )
    return findings


def _classification_text(event: EventView) -> str:
    kind = event.inhibits.classification
    reason = {
        StandingClass.MAINTENANCE: "the log marks it as "
        + " and ".join(event.inhibits.words(True)),
        StandingClass.OPERATIONAL: "the log says that it was not "
        + " or ".join(event.inhibits.words(False)),
        StandingClass.UNKNOWN: "the log does not say whether it was suppressed or under "
        "maintenance",
    }[kind]
    return f"Classification: {kind.label.lower()}, because {reason}."
