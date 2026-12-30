"""Store canonical records and keep alarm events consistent with them.

Accepted records are the source of truth (``alarm_state_transitions``); alarm events are
derived by replaying them through the state machine. Records newer than everything stored
for their alarm extend its latest occurrence. Anything else, such as an older file imported
later, triggers a replay of that alarm's whole history. Event ids never change in either
case, because each event is identified by its activating record.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import batched
from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from otpulse.alarms.assets import AssetRegistry
from otpulse.db.bulk import insert_returning_ids
from otpulse.db.models import AlarmEvent, AlarmStateTransition, DataSource, ImportJob
from otpulse.domain.enums import AlarmAction
from otpulse.domain.inhibits import FLAGS, Inhibits
from otpulse.domain.records import CanonicalRecord
from otpulse.domain.state_machine import Occurrence, StateRecord, Step, replay

_CHUNK = 500
_EVENT_FLAGS = [getattr(AlarmEvent, name) for name in FLAGS]
_TRANSITION_FLAGS = [getattr(AlarmStateTransition, name) for name in FLAGS]
_Replayed = tuple[int, list[Occurrence], list[Step]]
"""Definition id, its occurrences after the replay, and what each record did."""


@dataclass(slots=True)
class StoreSummary:
    accepted: int = 0
    events_created: int = 0
    duplicates: list[CanonicalRecord] = field(default_factory=list)


@dataclass(slots=True)
class _History:
    """Work in progress for one alarm definition."""

    fresh: list[tuple[str, CanonicalRecord]] = field(default_factory=list)
    stored: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Already stored transitions that take part in a replay, by fingerprint."""


def stored_fingerprints(
    session: Session, data_source_id: int, fingerprints: Iterable[str]
) -> set[str]:
    """Which of ``fingerprints`` the data source already contains."""
    found: set[str] = set()
    for chunk in batched(fingerprints, _CHUNK):
        found.update(
            session.scalars(
                select(AlarmStateTransition.fingerprint).where(
                    AlarmStateTransition.data_source_id == data_source_id,
                    AlarmStateTransition.fingerprint.in_(chunk),
                )
            )
        )
    return found


def store_records(
    session: Session, source: DataSource, job: ImportJob, records: Sequence[CanonicalRecord]
) -> StoreSummary:
    """Add ``records`` to ``source`` in the caller's transaction, skipping duplicates."""
    summary = StoreSummary()
    by_key: dict[str, CanonicalRecord] = {}
    ordered = sorted(records, key=lambda record: (record.occurred_at, record.sequence))
    keyed = [(record.fingerprint(), record) for record in ordered]
    known = stored_fingerprints(session, source.id, (key for key, _ in keyed))
    for key, record in keyed:
        if key in known or key in by_key:
            summary.duplicates.append(record)
        else:
            by_key[key] = record
    if not by_key:
        return summary

    definition_ids = AssetRegistry(session, source.id).ensure(list(by_key.values()))
    histories: dict[int, _History] = defaultdict(_History)
    for key, record in by_key.items():
        histories[definition_ids[record.tag, record.condition]].fresh.append((key, record))

    event_ids, resumed = _load_stored(session, histories)
    changed: list[_Replayed] = []
    new_events: list[dict[str, Any]] = []
    for definition_id, history in histories.items():
        before = resumed.get(definition_id)
        occurrences, steps = replay(_state_records(history), before)
        changed.append((definition_id, occurrences, steps))
        new_events += [
            _event_row(source.id, definition_id, item, by_key[item.key])
            for item in occurrences
            if item.key not in event_ids
        ]

    stored_event_keys = set(event_ids)
    event_ids.update(_insert_events(session, new_events))
    _update_events(session, changed, stored_event_keys, event_ids)
    _write_transitions(session, source.id, job.id, histories, changed, by_key, event_ids)

    newest = max(record.occurred_at for record in by_key.values())
    source.horizon = newest if source.horizon is None else max(source.horizon, newest)
    source.revision = (source.revision or 0) + 1
    summary.accepted = len(by_key)
    summary.events_created = len(new_events)
    return summary


def _load_stored(
    session: Session, histories: dict[int, _History]
) -> tuple[dict[str, int], dict[int, Occurrence]]:
    """Decide per definition between extending and replaying, and load what that needs.

    Returns ids of stored events by activation key, and the occurrence to resume from.
    """
    latest: dict[int, Any] = {}
    for chunk in batched(histories, _CHUNK):
        latest.update(
            session.execute(
                select(
                    AlarmStateTransition.definition_id, func.max(AlarmStateTransition.occurred_at)
                )
                .where(AlarmStateTransition.definition_id.in_(chunk))
                .group_by(AlarmStateTransition.definition_id)
            ).all()
        )
    replayed = [
        definition_id
        for definition_id, last in latest.items()
        if histories[definition_id].fresh[0][1].occurred_at < last
        or any(record.occurrence_at for _, record in histories[definition_id].fresh)
    ]
    extended = [definition_id for definition_id in latest if definition_id not in set(replayed)]

    for chunk in batched(replayed, _CHUNK):
        for row in session.execute(
            select(
                AlarmStateTransition.id,
                AlarmStateTransition.definition_id,
                AlarmStateTransition.fingerprint,
                AlarmStateTransition.action,
                AlarmStateTransition.occurred_at,
                AlarmStateTransition.occurrence_at,
                AlarmStateTransition.operator,
                AlarmStateTransition.import_job_id,
                AlarmStateTransition.sequence,
                AlarmStateTransition.event_id,
                AlarmStateTransition.from_state,
                AlarmStateTransition.to_state,
                AlarmStateTransition.anomaly,
                *_TRANSITION_FLAGS,
            ).where(AlarmStateTransition.definition_id.in_(chunk))
        ).mappings():
            histories[row["definition_id"]].stored[row["fingerprint"]] = dict(row)

    event_ids: dict[str, int] = {}
    for chunk in batched(replayed, _CHUNK):
        event_ids.update(
            session.execute(
                select(AlarmEvent.activation_key, AlarmEvent.id).where(
                    AlarmEvent.definition_id.in_(chunk)
                )
            ).all()
        )

    resumed: dict[int, Occurrence] = {}
    for chunk in batched(extended, _CHUNK):
        latest_start = (
            select(AlarmEvent.definition_id, func.max(AlarmEvent.activated_at).label("start"))
            .where(AlarmEvent.definition_id.in_(chunk))
            .group_by(AlarmEvent.definition_id)
            .subquery()
        )
        for event in session.execute(
            select(
                AlarmEvent.id,
                AlarmEvent.definition_id,
                AlarmEvent.activation_key,
                AlarmEvent.activated_at,
                AlarmEvent.state,
                AlarmEvent.acknowledged_at,
                AlarmEvent.acknowledged_by,
                AlarmEvent.cleared_at,
                *_EVENT_FLAGS,
            )
            .join(
                latest_start,
                (AlarmEvent.definition_id == latest_start.c.definition_id)
                & (AlarmEvent.activated_at == latest_start.c.start),
            )
            .order_by(AlarmEvent.id)
        ):
            event_ids[event.activation_key] = event.id
            resumed[event.definition_id] = Occurrence(
                key=event.activation_key,
                activated_at=event.activated_at,
                state=event.state,
                acknowledged_at=event.acknowledged_at,
                acknowledged_by=event.acknowledged_by,
                cleared_at=event.cleared_at,
                inhibits=Inhibits(*(getattr(event, name) for name in FLAGS)),
            )
    return event_ids, resumed


def _state_records(history: _History) -> Iterator[StateRecord]:
    """Stored and fresh records of one alarm, merged in time order."""
    merged: list[tuple[Any, StateRecord]] = [
        (
            (row["occurred_at"], row["import_job_id"], row["sequence"]),
            StateRecord(
                key,
                row["action"],
                row["occurred_at"],
                row["occurrence_at"],
                row["operator"],
                Inhibits(*(row[name] for name in FLAGS)),
            ),
        )
        for key, row in history.stored.items()
    ]
    merged += [
        (
            (record.occurred_at, float("inf"), record.sequence),
            StateRecord(
                key,
                record.action,
                record.occurred_at,
                record.occurrence_at,
                record.operator,
                record.inhibits,
            ),
        )
        for key, record in history.fresh
    ]
    merged.sort(key=lambda item: item[0])
    return (record for _, record in merged)


def _event_row(
    source_id: int, definition_id: int, item: Occurrence, record: CanonicalRecord
) -> dict[str, Any]:
    return {
        "data_source_id": source_id,
        "definition_id": definition_id,
        "activation_key": item.key,
        "priority": record.priority,
        "message": record.message,
        "value": record.value,
        "activated_at": item.activated_at,
        **_occurrence_state(item),
    }


def _occurrence_state(item: Occurrence) -> dict[str, Any]:
    return {
        "state": item.state,
        "acknowledged_at": item.acknowledged_at,
        "acknowledged_by": item.acknowledged_by,
        "cleared_at": item.cleared_at,
        **item.inhibits.columns(),
    }


def _insert_events(session: Session, rows: list[dict[str, Any]]) -> dict[str, int]:
    rows.sort(key=lambda row: row["activated_at"])
    ids = insert_returning_ids(session, AlarmEvent, rows)
    return dict(zip((row["activation_key"] for row in rows), ids, strict=True))


def _update_events(
    session: Session, changed: list[_Replayed], stored_keys: set[str], event_ids: dict[str, int]
) -> None:
    rows = [
        {"id": event_ids[item.key], **_occurrence_state(item)}
        for _, occurrences, _ in changed
        for item in occurrences
        if item.key in stored_keys
    ]
    if rows:
        session.execute(update(AlarmEvent), rows)


def _write_transitions(
    session: Session,
    source_id: int,
    job_id: int,
    histories: dict[int, _History],
    changed: list[_Replayed],
    by_key: dict[str, CanonicalRecord],
    event_ids: dict[str, int],
) -> None:
    inserts: list[dict[str, Any]] = []
    updates: list[dict[str, Any]] = []
    for definition_id, _, steps in changed:
        stored = histories[definition_id].stored
        for step in steps:
            outcome = {
                "event_id": event_ids[step.occurrence.key] if step.occurrence else None,
                "from_state": step.from_state,
                "to_state": step.to_state,
                "anomaly": step.anomaly,
            }
            row = stored.get(step.record.key)
            if row is not None:
                if any(row[name] != value for name, value in outcome.items()):
                    updates.append({"id": row["id"], **outcome})
                continue
            record = by_key[step.record.key]
            inserts.append(
                {
                    "data_source_id": source_id,
                    "definition_id": definition_id,
                    "import_job_id": job_id,
                    "action": AlarmAction(record.action),
                    "occurred_at": record.occurred_at,
                    "occurrence_at": record.occurrence_at,
                    "sequence": record.sequence,
                    "priority": record.priority,
                    "value": record.value,
                    "operator": record.operator,
                    "message": record.message,
                    "source_event_id": record.source_event_id,
                    "fingerprint": step.record.key,
                    **record.inhibits.columns(),
                    **outcome,
                }
            )
    if inserts:
        session.execute(insert(AlarmStateTransition), inserts)
    if updates:
        session.execute(update(AlarmStateTransition), updates)
