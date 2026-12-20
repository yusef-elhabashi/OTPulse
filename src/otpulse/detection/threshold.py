"""User-defined threshold rules.

A rule selects alarms with optional filters and compares one measurement with a limit:

* ALARM_COUNT: activations within the rule's window.
* CONCURRENT_ACTIVE: alarms active at the same moment.
* ALARM_DURATION: minutes from activation to clear, or so far if still active.
* ACK_TIME: minutes from activation to acknowledgement, or so far if still waiting. Only
  evaluated when the selected alarms include recorded acknowledgements; without them a
  missing acknowledgement says nothing about the operator.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from otpulse.detection.findings import (
    Evidence,
    Finding,
    by_definition,
    find_episodes,
    format_span,
)
from otpulse.detection.params import ThresholdRuleSpec
from otpulse.domain.enums import AlarmState, DetectionAlgorithm, ThresholdMetric
from otpulse.domain.events import EventView


def detect_threshold(
    events: Sequence[EventView], as_of: datetime, rule: ThresholdRuleSpec
) -> list[Finding]:
    """``events`` must be ordered by activation time."""
    selected = [event for event in events if _matches(event, rule)]
    if not selected:
        return []
    evaluate: Callable[[list[EventView], datetime, ThresholdRuleSpec], list[Finding]] = {
        ThresholdMetric.ALARM_COUNT: _count,
        ThresholdMetric.CONCURRENT_ACTIVE: _concurrent,
        ThresholdMetric.ALARM_DURATION: _durations,
        ThresholdMetric.ACK_TIME: _acknowledgements,
    }[rule.metric]
    return evaluate(selected, as_of, rule)


def _matches(event: EventView, rule: ThresholdRuleSpec) -> bool:
    return (
        (rule.priority is None or event.priority is rule.priority)
        and (not rule.area or event.area == rule.area)
        and (not rule.equipment or event.equipment == rule.equipment)
        and (not rule.tag_contains or rule.tag_contains.lower() in event.tag.lower())
    )


def _count(events: list[EventView], as_of: datetime, rule: ThresholdRuleSpec) -> list[Finding]:
    window = timedelta(minutes=rule.window_minutes or 0)
    times = [event.activated_at for event in events]
    findings = []
    for episode in find_episodes(times, window, math.ceil(rule.threshold)):
        members = events[episode.first : episode.last + 1]
        findings.append(
            _finding(
                rule,
                members,
                [f"Activation {number}" for number in range(1, len(members) + 1)],
                triggered_at=times[episode.trigger],
                metrics={"activations": len(members), "peak_in_window": episode.peak},
                explanation=(
                    f"{episode.peak} matching alarms activated within {rule.window_minutes:g} "
                    f"minutes. The limit is {rule.threshold:g}."
                ),
                ongoing=as_of - times[episode.last] <= window,
            )
        )
    return findings


def _concurrent(events: list[EventView], as_of: datetime, rule: ThresholdRuleSpec) -> list[Finding]:
    known = [event for event in events if event.state is not AlarmState.ENDED_UNKNOWN]
    changes = [(event.activated_at, 1, event) for event in known]
    changes += [(event.cleared_at, 0, event) for event in known if event.cleared_at]
    changes.sort(key=lambda change: (change[0], change[1]))
    active: dict[int, EventView] = {}
    peak: list[EventView] = []
    began: datetime | None = None
    findings = []
    for moment, activating, event in changes:
        if activating:
            active[event.event_id] = event
            if len(active) >= rule.threshold:
                if began is None:
                    began, peak = moment, []
                if len(active) > len(peak):
                    peak = list(active.values())
        else:
            active.pop(event.event_id, None)
            if began is not None and len(active) < rule.threshold:
                findings.append(_concurrent_finding(rule, peak, began, moment, ongoing=False))
                began = None
    if began is not None:
        findings.append(_concurrent_finding(rule, peak, began, as_of, ongoing=True))
    return findings


def _concurrent_finding(
    rule: ThresholdRuleSpec,
    peak: list[EventView],
    began: datetime,
    ended: datetime,
    *,
    ongoing: bool,
) -> Finding:
    members = sorted(peak, key=lambda event: event.activated_at)
    seconds = (ended - began).total_seconds()
    return _finding(
        rule,
        members,
        ["Active at the peak"] * len(members),
        triggered_at=began,
        metrics={"peak_active": len(members), "duration_seconds": seconds},
        explanation=(
            f"Up to {len(members)} matching alarms were active at the same time. The limit of "
            f"{rule.threshold:g} was reached for {format_span(seconds)}."
        ),
        ongoing=ongoing,
        window_end=ended,
    )


def _durations(events: list[EventView], as_of: datetime, rule: ThresholdRuleSpec) -> list[Finding]:
    def measure(event: EventView) -> tuple[float, bool] | None:
        if event.duration_seconds is not None:
            return event.duration_seconds, False
        if event.state.is_active:
            return (as_of - event.activated_at).total_seconds(), True
        return None

    return _per_alarm(events, rule, measure, "active")


def _acknowledgements(
    events: list[EventView], as_of: datetime, rule: ThresholdRuleSpec
) -> list[Finding]:
    if all(event.acknowledged_at is None for event in events):
        return []

    def measure(event: EventView) -> tuple[float, bool] | None:
        if event.ack_seconds is not None:
            return event.ack_seconds, False
        if event.state is AlarmState.ACTIVE_UNACK:
            return (as_of - event.activated_at).total_seconds(), True
        return None

    return _per_alarm(events, rule, measure, "unacknowledged")


def _per_alarm(
    events: list[EventView],
    rule: ThresholdRuleSpec,
    measure: Callable[[EventView], tuple[float, bool] | None],
    condition: str,
) -> list[Finding]:
    """One finding per alarm that exceeded a time limit, listing every event that did."""
    limit = rule.threshold * 60
    findings = []
    for group in by_definition(events).values():
        measured = [(event, result) for event in group if (result := measure(event)) is not None]
        over = [(event, *result) for event, result in measured if result[0] > limit]
        if not over:
            continue
        longest = max(seconds for _, seconds, _ in over)
        members = [event for event, _, _ in over]
        findings.append(
            _finding(
                rule,
                members,
                [
                    f"{condition.capitalize()} for {format_span(seconds)}"
                    + (" so far" if pending else "")
                    for _, seconds, pending in over
                ],
                triggered_at=members[0].activated_at + timedelta(seconds=limit),
                metrics={"events_over_limit": len(over), "longest_minutes": round(longest / 60, 1)},
                explanation=(
                    f"{members[0].alarm} was {condition} for longer than {rule.threshold:g} "
                    f"minutes in {len(over)} of {len(measured)} cases. The longest was "
                    f"{format_span(longest)}."
                ),
                ongoing=any(pending for _, _, pending in over),
                alarm=members[0],
            )
        )
    return findings


def _finding(
    rule: ThresholdRuleSpec,
    members: Sequence[EventView],
    notes: Sequence[str],
    *,
    triggered_at: datetime,
    metrics: dict[str, Any],
    explanation: str,
    ongoing: bool,
    window_end: datetime | None = None,
    alarm: EventView | None = None,
) -> Finding:
    thresholds: dict[str, Any] = {"metric": rule.metric.value, "threshold": rule.threshold}
    for name in ("window_minutes", "priority", "area", "equipment", "tag_contains"):
        if getattr(rule, name):
            thresholds[name] = getattr(rule, name)
    return Finding(
        algorithm=DetectionAlgorithm.THRESHOLD,
        severity=rule.severity,
        subject=f"{rule.name}: {alarm.alarm}" if alarm else rule.name,
        window_start=members[0].activated_at,
        window_end=max(window_end or members[-1].activated_at, triggered_at),
        triggered_at=triggered_at,
        thresholds=thresholds,
        metrics=metrics,
        explanation=explanation,
        evidence=tuple(
            Evidence(event.event_id, event.activated_at, note)
            for event, note in zip(members, notes, strict=True)
        ),
        ongoing=ongoing,
        definition_id=alarm.definition_id if alarm else None,
        equipment_id=alarm.equipment_id if alarm else None,
        area_id=alarm.area_id if alarm else None,
        rule_id=rule.rule_id,
    )
