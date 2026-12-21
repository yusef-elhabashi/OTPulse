"""Find or create the areas, equipment and alarm definitions that records refer to."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from otpulse.db.models import AlarmDefinition, Area, Equipment
from otpulse.domain.enums import EquipmentType
from otpulse.domain.records import UNASSIGNED, CanonicalRecord

DefinitionKey = tuple[str, str]


class AssetRegistry:
    """The asset hierarchy of one data source, extended as records mention new assets."""

    def __init__(self, session: Session, data_source_id: int) -> None:
        self._session = session
        self._source = data_source_id
        self._areas = {
            area.name: area
            for area in session.scalars(select(Area).where(Area.data_source_id == data_source_id))
        }
        self._equipment = {
            item.tag: item
            for item in session.scalars(
                select(Equipment).where(Equipment.data_source_id == data_source_id)
            )
        }
        self._definitions = {
            (item.tag, item.condition): item
            for item in session.scalars(
                select(AlarmDefinition).where(AlarmDefinition.data_source_id == data_source_id)
            )
        }

    def ensure(self, records: Sequence[CanonicalRecord]) -> dict[DefinitionKey, int]:
        """Create what is missing and return definition ids by (tag, condition).

        ``records`` must be in time order: an alarm definition takes the priority of its
        latest record, while each event keeps the priority it was raised with.
        """
        latest = {(record.tag, record.condition): record for record in records}
        for record in latest.values():
            self._area(record.area)
        self._session.flush()
        for record in latest.values():
            self._asset(record)
        self._session.flush()
        for record in latest.values():
            if record.parent_equipment and record.parent_equipment != record.equipment:
                parent = self._equipment.get(record.parent_equipment)
                if parent is None:
                    parent = self._new_equipment(record.parent_equipment, record.area)
                    self._session.flush()
                child = self._equipment[record.equipment]
                if not self._is_part_of(parent, child):  # two assets cannot contain each other
                    child.parent_id = parent.id
        for key, record in latest.items():
            self._definition(key, record)
        self._session.flush()
        return {key: self._definitions[key].id for key in latest}

    def _is_part_of(self, item: Equipment, other: Equipment) -> bool:
        """Whether ``item`` is ``other`` or lies somewhere below it."""
        by_id = {entry.id: entry for entry in self._equipment.values()}
        seen: set[int] = set()
        current: Equipment | None = item
        while current is not None and current.id not in seen:
            if current.id == other.id:
                return True
            seen.add(current.id)
            current = by_id.get(current.parent_id) if current.parent_id else None
        return False

    def _area(self, name: str) -> Area:
        area = self._areas.get(name)
        if area is None:
            area = Area(data_source_id=self._source, name=name)
            self._session.add(area)
            self._areas[name] = area
        return area

    def _asset(self, record: CanonicalRecord) -> None:
        item = self._equipment.get(record.equipment)
        if item is None:
            item = self._new_equipment(record.equipment, record.area)
        unassigned = self._areas.get(UNASSIGNED)
        if unassigned and item.area_id == unassigned.id and record.area != UNASSIGNED:
            item.area_id = self._areas[record.area].id
        item.name = item.name or record.equipment_name
        if item.equipment_type in (None, EquipmentType.OTHER) and record.equipment_type:
            item.equipment_type = record.equipment_type

    def _new_equipment(self, tag: str, area: str) -> Equipment:
        item = Equipment(data_source_id=self._source, tag=tag, area_id=self._area(area).id)
        self._session.add(item)
        self._equipment[tag] = item
        return item

    def _definition(self, key: DefinitionKey, record: CanonicalRecord) -> None:
        item = self._definitions.get(key)
        equipment = self._equipment[record.equipment]
        if item is None:
            item = AlarmDefinition(
                data_source_id=self._source,
                equipment_id=equipment.id,
                tag=record.tag,
                condition=record.condition,
            )
            self._session.add(item)
            self._definitions[key] = item
        elif record.equipment != UNASSIGNED:
            item.equipment_id = equipment.id
        item.priority = record.priority
        item.description = record.message or item.description
        item.setpoint = record.setpoint if record.setpoint is not None else item.setpoint
        item.unit = record.unit or item.unit
