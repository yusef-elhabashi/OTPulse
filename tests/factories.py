"""Compact builders for test data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from otpulse.domain.enums import AlarmAction, AlarmState, Priority
from otpulse.domain.events import EventView
from otpulse.domain.inhibits import Inhibits
from otpulse.domain.records import CanonicalRecord

T0 = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
ON, ACK, OFF = AlarmAction.ACTIVATE, AlarmAction.ACKNOWLEDGE, AlarmAction.CLEAR


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def rec(seconds: float, action: AlarmAction = ON, tag: str = "P-101.VIB", **extra: Any):
    """A canonical record ``seconds`` after T0."""
    fields: dict[str, Any] = {
        "occurred_at": at(seconds),
        "tag": tag,
        "action": action,
        "priority": Priority.HIGH,
        "equipment": tag.split(".")[0],
        "area": "Pumping",
    }
    return CanonicalRecord(**(fields | extra))


class EventFactory:
    """Build :class:`EventView` objects; equal tags share a definition and equipment."""

    def __init__(self) -> None:
        self._ids: dict[tuple[str, str], int] = {}
        self._next_event = 1

    def _id(self, kind: str, name: str) -> int:
        return self._ids.setdefault((kind, name), len(self._ids) + 1)

    def __call__(
        self,
        start: float,
        duration: float | None = None,
        *,
        tag: str = "P-101.VIB",
        area: str = "Pumping",
        equipment: str | None = None,
        parent: str | None = None,
        priority: Priority = Priority.HIGH,
        ack_after: float | None = None,
        state: AlarmState | None = None,
        **flags: bool,
    ) -> EventView:
        name = equipment or tag.split(".")[0]
        cleared = None if duration is None else at(start + duration)
        acknowledged = None if ack_after is None else at(start + ack_after)
        if state is None:
            state = {
                (False, False): AlarmState.ACTIVE_UNACK,
                (False, True): AlarmState.ACTIVE_ACK,
                (True, False): AlarmState.CLEARED_UNACK,
                (True, True): AlarmState.CLEARED_ACK,
            }[cleared is not None, acknowledged is not None]
        event_id = self._next_event
        self._next_event += 1
        return EventView(
            event_id=event_id,
            definition_id=self._id("definition", tag),
            tag=tag,
            condition="ALARM",
            description=f"{tag} alarm",
            equipment_id=self._id("equipment", name),
            equipment=name,
            parent_equipment_id=self._id("equipment", parent) if parent else None,
            area_id=self._id("area", area),
            area=area,
            priority=priority,
            state=state,
            activated_at=at(start),
            acknowledged_at=acknowledged,
            cleared_at=cleared,
            inhibits=Inhibits(**flags),
        )
