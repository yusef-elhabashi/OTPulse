"""Data sources and the asset hierarchy they describe."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from otpulse.db.base import Base, utc_now
from otpulse.db.types import enum_column
from otpulse.domain.enums import DataOrigin, EquipmentType


class DataSource(Base):
    """One continuous alarm log: a plant system whose files are imported, or one simulation run.

    Areas, equipment, alarm definitions and analysis results all belong to exactly one data
    source, so simulated and imported records can never mix in a calculation.
    """

    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    origin: Mapped[DataOrigin] = mapped_column(enum_column(DataOrigin, "origin"))
    description: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None]
    """Simulation scenario, seed and start time, when simulated."""
    revision: Mapped[int] = mapped_column(default=0)
    """Incremented whenever stored data or analysis results change; keys every UI cache."""
    horizon: Mapped[datetime | None]
    """Latest record timestamp. "Now" for an alarm log, which may end long before today."""
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class Area(Base):
    __tablename__ = "areas"
    __table_args__ = (UniqueConstraint("data_source_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("areas.id", ondelete="SET NULL"))


class Equipment(Base):
    __tablename__ = "equipment"
    __table_args__ = (
        UniqueConstraint("data_source_id", "tag"),
        Index("ix_equipment_area_id", "area_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"))
    area_id: Mapped[int] = mapped_column(ForeignKey("areas.id", ondelete="RESTRICT"))
    tag: Mapped[str] = mapped_column(String(128))
    name: Mapped[str | None] = mapped_column(String(200))
    equipment_type: Mapped[EquipmentType] = mapped_column(
        enum_column(EquipmentType, "equipment_type"), default=EquipmentType.OTHER
    )
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("equipment.id", ondelete="SET NULL"))

    area: Mapped[Area] = relationship()
