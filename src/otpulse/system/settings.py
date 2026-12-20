"""Typed runtime settings stored in ``system_settings``.

Each settings group is one Pydantic model, so defaults, limits, labels and help texts are
defined once and used by validation, the settings page and the documentation.
"""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import Self
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy.orm import Session

from otpulse.correlation.params import CorrelationParams
from otpulse.db.models import SystemSetting
from otpulse.detection.params import DetectionParams

logger = logging.getLogger(__name__)


class Density(StrEnum):
    COMFORTABLE = "COMFORTABLE"
    COMPACT = "COMPACT"


class DisplaySettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    timezone: str = Field(
        "UTC", title="Display timezone", description="Times are stored in UTC and shown in this."
    )
    density: Density = Field(Density.COMFORTABLE, title="Table density")
    table_rows: int = Field(200, ge=20, le=5000, title="Rows per table")

    @field_validator("timezone")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in available_timezones():
            raise ValueError(f"{value} is not a known timezone")
        return value


class SimulatorSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    default_seed: int = Field(
        42, ge=0, le=2**31 - 1, title="Default seed", description="Same seed, same event stream."
    )
    default_speed: float = Field(
        60, ge=1, le=3600, title="Default speed", description="Simulated seconds per real second."
    )
    tick_seconds: float = Field(
        1.0,
        ge=0.2,
        le=10,
        title="Write interval (seconds)",
        description="How often a live simulation stores the events that are due.",
    )


class OpcUaSettings(BaseModel):
    """Configuration of the optional read-only OPC UA client. Off until someone enables it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(False, title="Enable OPC UA")
    endpoint: str = Field(
        "", max_length=300, title="Server address", description="Example: opc.tcp://localhost:4840"
    )
    timeout_seconds: float = Field(5, ge=1, le=60, title="Connection timeout (seconds)")
    node_ids: tuple[str, ...] = Field(
        (), max_length=200, title="Alarm nodes", description="Boolean nodes to read, one per line."
    )

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.endpoint and not self.endpoint.lower().startswith("opc.tcp://"):
            raise ValueError("The server address must start with opc.tcp://")
        if self.enabled and not self.endpoint:
            raise ValueError("Enter the server address before enabling OPC UA.")
        return self


_KEYS: dict[type[BaseModel], str] = {
    DetectionParams: "detection",
    CorrelationParams: "correlation",
    DisplaySettings: "display",
    SimulatorSettings: "simulator",
    OpcUaSettings: "opcua",
}


def load_settings[M: BaseModel](session: Session, model: type[M]) -> M:
    """Return the stored settings group, or its defaults when none were saved."""
    row = session.get(SystemSetting, _KEYS[model])
    if row is None:
        return model()
    try:
        return model.model_validate(row.value)
    except ValidationError:
        logger.warning("Stored settings are invalid; using defaults", extra={"key": row.key})
        return model()


def save_settings(session: Session, value: BaseModel, username: str | None) -> None:
    key = _KEYS[type(value)]
    row = session.get(SystemSetting, key)
    if row is None:
        row = SystemSetting(key=key)
        session.add(row)
    row.value = value.model_dump(mode="json")
    row.updated_by = username
