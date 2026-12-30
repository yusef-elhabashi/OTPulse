"""Read-only view of an alarm event, as the detection and correlation engines see it."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from otpulse.domain.enums import AlarmState, Priority
from otpulse.domain.inhibits import NOT_STATED, Inhibits


@dataclass(frozen=True, slots=True)
class EventView:
    event_id: int
    definition_id: int
    tag: str
    condition: str
    description: str | None
    equipment_id: int
    equipment: str
    parent_equipment_id: int | None
    area_id: int
    area: str
    priority: Priority
    state: AlarmState
    activated_at: datetime
    acknowledged_at: datetime | None
    cleared_at: datetime | None
    inhibits: Inhibits = NOT_STATED

    @property
    def alarm(self) -> str:
        """Tag and condition, which together name the alarm."""
        return self.tag if self.condition == "ALARM" else f"{self.tag} {self.condition}"

    @property
    def duration_seconds(self) -> float | None:
        """Time from activation to the recorded clear, or None when it was not recorded."""
        if self.cleared_at is None:
            return None
        return (self.cleared_at - self.activated_at).total_seconds()

    @property
    def ack_seconds(self) -> float | None:
        if self.acknowledged_at is None:
            return None
        return (self.acknowledged_at - self.activated_at).total_seconds()
