"""Run every enabled detector over one data source's events."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from otpulse.detection.burst import detect_bursts
from otpulse.detection.chattering import detect_chattering
from otpulse.detection.findings import Finding
from otpulse.detection.flood import detect_floods
from otpulse.detection.params import DetectionParams, ThresholdRuleSpec
from otpulse.detection.repeated import detect_repeated
from otpulse.detection.standing import detect_standing
from otpulse.detection.threshold import detect_threshold
from otpulse.domain.events import EventView


def run_detectors(
    events: Sequence[EventView],
    as_of: datetime,
    params: DetectionParams,
    rules: Sequence[ThresholdRuleSpec],
) -> list[Finding]:
    """Return all findings, earliest first. The same input always gives the same result.

    ``events`` must be ordered by activation time. ``as_of`` is the end of the available data.
    """
    findings: list[Finding] = []
    chattering = detect_chattering(events, as_of, params.chattering)
    standing = detect_standing(events, as_of, params.standing)
    if params.flood.enabled:
        # Also when these two are not reported: a flood must not name one as its first-out.
        findings += detect_floods(events, as_of, params.flood, [*chattering, *standing])
    if params.chattering.enabled:
        findings += chattering
    if params.standing.enabled:
        findings += standing
    if params.repeated.enabled:
        findings += detect_repeated(events, as_of, params.repeated)
    if params.burst.enabled:
        findings += detect_bursts(events, as_of, params.burst)
    for rule in rules:
        findings += detect_threshold(events, as_of, rule)
    return sorted(findings, key=lambda item: (item.window_start, item.algorithm, item.subject))
