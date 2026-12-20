"""User-defined threshold rules: storage and validation."""

from __future__ import annotations

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from otpulse.db.models import SystemSetting, ThresholdRule
from otpulse.detection.params import ThresholdRuleSpec
from otpulse.domain.enums import Priority, ThresholdMetric
from otpulse.errors import InputError, NotFoundError

DEFAULT_RULES: tuple[dict[str, object], ...] = (
    {
        "name": "Critical alarms in quick succession",
        "metric": ThresholdMetric.ALARM_COUNT,
        "threshold": 3.0,
        "window_minutes": 10.0,
        "priority": Priority.CRITICAL,
        "severity": Priority.CRITICAL,
    },
    {
        "name": "Slow response to critical alarms",
        "metric": ThresholdMetric.ACK_TIME,
        "threshold": 10.0,
        "priority": Priority.CRITICAL,
        "severity": Priority.HIGH,
    },
)
"""Added once, when a database is created. They can be edited, disabled or deleted."""

_SEEDED = "default_rules_added"
_FILTERS = ("area", "equipment", "tag_contains")


def add_default_rules(session: Session) -> None:
    """Add the default rules to a new database, and never again."""
    if session.get(SystemSetting, _SEEDED) is None:
        session.add(SystemSetting(key=_SEEDED, value=True))
        session.add_all(ThresholdRule(enabled=True, **rule) for rule in DEFAULT_RULES)


def list_rules(session: Session) -> list[ThresholdRule]:
    return list(session.scalars(select(ThresholdRule).order_by(ThresholdRule.name)))


def enabled_specs(session: Session) -> list[ThresholdRuleSpec]:
    return [to_spec(rule) for rule in list_rules(session) if rule.enabled]


def to_spec(rule: ThresholdRule) -> ThresholdRuleSpec:
    return ThresholdRuleSpec(
        rule_id=rule.id or 0,
        name=rule.name,
        metric=rule.metric,
        threshold=rule.threshold,
        window_minutes=rule.window_minutes,
        priority=rule.priority,
        area=rule.area,
        equipment=rule.equipment,
        tag_contains=rule.tag_contains,
        severity=rule.severity,
    )


def save_rule(session: Session, rule: ThresholdRule) -> ThresholdRule:
    """Validate and store a new or changed rule."""
    rule.name = (rule.name or "").strip()
    for name in _FILTERS:
        setattr(rule, name, (getattr(rule, name) or "").strip() or None)
    if rule.metric is not ThresholdMetric.ALARM_COUNT:
        rule.window_minutes = None
    try:
        to_spec(rule)
    except ValidationError as error:
        raise InputError(error.errors()[0]["msg"].removeprefix("Value error, ")) from error
    with session.no_autoflush:
        clash = session.scalar(select(ThresholdRule.id).where(ThresholdRule.name == rule.name))
    if clash is not None and clash != rule.id:
        raise InputError(f'A rule named "{rule.name}" already exists.')
    session.add(rule)
    session.flush()
    return rule


def delete_rule(session: Session, rule_id: int) -> str:
    rule = session.get(ThresholdRule, rule_id)
    if rule is None:
        raise NotFoundError("That rule no longer exists.")
    session.delete(rule)
    return rule.name
