"""Load stored alarm events as :class:`EventView` objects."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from otpulse.db.models import AlarmDefinition, AlarmEvent, Area, Equipment
from otpulse.domain.events import EventView


def load_event_views(session: Session, data_source_id: int) -> list[EventView]:
    """All events of a data source, ordered by activation time."""
    rows = session.execute(
        select(
            AlarmEvent.id,
            AlarmEvent.definition_id,
            AlarmDefinition.tag,
            AlarmDefinition.condition,
            AlarmDefinition.description,
            Equipment.id,
            Equipment.tag,
            Equipment.parent_id,
            Area.id,
            Area.name,
            AlarmEvent.priority,
            AlarmEvent.state,
            AlarmEvent.activated_at,
            AlarmEvent.acknowledged_at,
            AlarmEvent.cleared_at,
        )
        .join(AlarmDefinition, AlarmEvent.definition_id == AlarmDefinition.id)
        .join(Equipment, AlarmDefinition.equipment_id == Equipment.id)
        .join(Area, Equipment.area_id == Area.id)
        .where(AlarmEvent.data_source_id == data_source_id)
        .order_by(AlarmEvent.activated_at, AlarmEvent.id)
    )
    return [EventView(*row) for row in rows]
