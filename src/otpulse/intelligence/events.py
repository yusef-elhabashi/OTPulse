"""Load stored alarm events as :class:`EventView` objects."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from otpulse.db.models import AlarmDefinition, AlarmEvent, Area, Equipment
from otpulse.domain.events import EventView
from otpulse.domain.inhibits import FLAGS, NOT_STATED, Inhibits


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
            *(getattr(AlarmEvent, name) for name in FLAGS),
        )
        .join(AlarmDefinition, AlarmEvent.definition_id == AlarmDefinition.id)
        .join(Equipment, AlarmDefinition.equipment_id == Equipment.id)
        .join(Area, Equipment.area_id == Area.id)
        .where(AlarmEvent.data_source_id == data_source_id)
        .order_by(AlarmEvent.activated_at, AlarmEvent.id)
    )
    count = len(FLAGS)
    views = []
    for row in rows:
        said = Inhibits(*row[-count:])
        views.append(EventView(*row[:-count], NOT_STATED if said == NOT_STATED else said))
    return views
