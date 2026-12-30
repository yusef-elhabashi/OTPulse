"""The canonical alarm record. Every input format is converted to this before storage."""

from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field

from otpulse.domain.enums import AlarmAction, EquipmentType, Priority
from otpulse.domain.inhibits import NOT_STATED, Inhibits

UNASSIGNED = "UNASSIGNED"
DEFAULT_CONDITION = "ALARM"

_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]+")


def clean_text(value: object) -> object:
    """Collapse control and direction-changing characters, and trim."""
    if isinstance(value, str):
        return _CONTROL_CHARACTERS.sub(" ", value).strip()
    return value


def _optional_text(value: object) -> object:
    return clean_text(value) or None


def _finite(value: object) -> object:
    return None if isinstance(value, float) and not math.isfinite(value) else value


Text = Annotated[str, BeforeValidator(clean_text)]
Code = Annotated[Annotated[str, Field(max_length=128)] | None, BeforeValidator(_optional_text)]
Name = Annotated[Annotated[str, Field(max_length=120)] | None, BeforeValidator(_optional_text)]
Unit = Annotated[Annotated[str, Field(max_length=32)] | None, BeforeValidator(_optional_text)]
Message = Annotated[Annotated[str, Field(max_length=2000)] | None, BeforeValidator(_optional_text)]
OptionalNumber = Annotated[float | None, BeforeValidator(_finite)]


class CanonicalRecord(BaseModel):
    """One state change of one alarm."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    occurred_at: AwareDatetime
    tag: Annotated[Text, Field(min_length=1, max_length=128)]
    action: AlarmAction
    priority: Priority
    condition: Annotated[Text, Field(min_length=1, max_length=64)] = DEFAULT_CONDITION
    equipment: Annotated[Text, Field(min_length=1, max_length=128)] = UNASSIGNED
    equipment_name: Name = None
    equipment_type: EquipmentType | None = None
    parent_equipment: Code = None
    area: Annotated[Text, Field(min_length=1, max_length=120)] = UNASSIGNED
    message: Message = None
    value: OptionalNumber = None
    setpoint: OptionalNumber = None
    unit: Unit = None
    operator: Name = None
    source_event_id: Code = None
    inhibits: Inhibits = NOT_STATED
    """What the log says about suppression. One field instead of four keeps a record small."""
    occurrence_at: AwareDatetime | None = None
    sequence: int = 0
    row_number: int | None = None

    def fingerprint(self) -> str:
        """Identity of the record inside its data source; equal fingerprints are duplicates."""
        parts = (
            self.tag,
            self.condition,
            self.action.value,
            _stamp(self.occurred_at),
            _stamp(self.occurrence_at),
            self.source_event_id or "",
        )
        return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def _stamp(moment: datetime | None) -> str:
    return "" if moment is None else str(round(moment.timestamp() * 1_000_000))
