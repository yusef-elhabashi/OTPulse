"""Committing imports: alarm events, history, duplicates and out-of-order files."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from otpulse.alarms.store import store_records
from otpulse.db import models
from otpulse.db.engine import Database
from otpulse.domain.enums import (
    AlarmState,
    DataOrigin,
    ImportKind,
    ImportStatus,
    IssueSeverity,
    Priority,
    TransitionAnomaly,
)
from otpulse.domain.inhibits import NOT_STATED
from otpulse.errors import IngestionError
from otpulse.ingestion.normalizer import ImportOptions, normalize
from otpulse.ingestion.service import ImportService
from tests.factories import ACK, OFF, ON, at, rec

CSV = (
    "Timestamp,Tag,Equipment,Area,Priority,State,Description\n"
    "2026-01-05 08:00:00,P-101.VIB,P-101,Pumping,High,ACTIVE,Vibration high\n"
    "2026-01-05 08:01:00,P-101.VIB,P-101,Pumping,High,ACK,Vibration high\n"
    "2026-01-05 08:05:00,P-101.VIB,P-101,Pumping,High,CLEAR,Vibration high\n"
    "2026-01-05 08:06:00,T-201.LVL,T-201,Storage,Critical,ACTIVE,Level low\n"
)


def count(database: Database, model: type) -> int:
    with database.session() as session:
        return session.scalar(select(func.count()).select_from(model)) or 0


def import_text(database: Database, text: str, name: str = "log.csv", source: str = "Plant A"):
    service = ImportService(database)
    draft = service.read(text.encode(), name)
    return service.commit(draft, draft.suggested_mapping, ImportOptions(), source, "tester")


def test_an_import_creates_definitions_events_and_transitions(database: Database) -> None:
    job = import_text(database, CSV)
    assert (job.total_rows, job.accepted_records, job.events_created) == (4, 4, 2)
    assert job.status is ImportStatus.COMPLETED
    assert count(database, models.AlarmDefinition) == 2
    assert count(database, models.AlarmEvent) == 2
    assert count(database, models.AlarmStateTransition) == 4
    with database.session() as session:
        event = session.scalars(select(models.AlarmEvent).order_by(models.AlarmEvent.id)).first()
        assert event is not None
        assert event.state is AlarmState.CLEARED_ACK
        assert event.cleared_at - event.activated_at == timedelta(minutes=5)
        assert event.definition.equipment.tag == "P-101"
        assert event.definition.equipment.area.name == "Pumping"


def test_importing_the_same_file_twice_adds_nothing(database: Database) -> None:
    import_text(database, CSV)
    service = ImportService(database)
    draft = service.read(CSV.encode(), "log.csv")
    preview = service.preview(draft, draft.suggested_mapping, ImportOptions(), "Plant A")
    assert preview.already_stored == 4
    assert preview.previous_import is not None
    again = import_text(database, CSV)
    assert (again.accepted_records, again.duplicate_records, again.events_created) == (0, 4, 0)
    assert again.status is ImportStatus.COMPLETED_WITH_ISSUES
    assert count(database, models.AlarmEvent) == 2
    assert count(database, models.AlarmStateTransition) == 4


def test_a_preview_stores_nothing(database: Database) -> None:
    service = ImportService(database)
    draft = service.read(CSV.encode(), "log.csv")
    preview = service.preview(draft, draft.suggested_mapping, ImportOptions(), "Plant A")
    assert len(preview.normalized.records) == 4
    assert count(database, models.DataSource) == 0
    assert count(database, models.ImportJob) == 0


def test_rejected_rows_are_kept_with_their_original_content(database: Database) -> None:
    job = import_text(database, CSV + "garbage,P-102.VIB,P-102,Pumping,High,ACTIVE,x\n")
    assert (job.accepted_records, job.rejected_rows) == (4, 1)
    assert job.status is ImportStatus.COMPLETED_WITH_ISSUES
    with database.session() as session:
        issue = session.scalars(
            select(models.ImportIssue).where(models.ImportIssue.severity == IssueSeverity.ERROR)
        ).one()
    assert issue.code == "INVALID_TIMESTAMP"
    assert issue.row_number == 6
    assert issue.raw_record is not None
    assert issue.raw_record["Timestamp"] == "garbage"


def test_a_file_with_no_valid_rows_is_recorded_as_failed(database: Database) -> None:
    with pytest.raises(IngestionError, match="No valid records"):
        import_text(database, "Timestamp,Tag,Priority\nnever,T1,High\n")
    with database.session() as session:
        job = session.scalars(select(models.ImportJob)).one()
        assert job.status is ImportStatus.FAILED
        assert job.rejected_rows == 1
    assert count(database, models.ImportIssue) == 1


def test_simulated_sources_do_not_accept_file_imports(database: Database) -> None:
    with database.session() as session:
        session.add(models.DataSource(name="Sim run", origin=DataOrigin.SIMULATED))
    with pytest.raises(IngestionError, match="simulated"):
        import_text(database, CSV, source="Sim run")


def test_text_that_looks_like_sql_or_html_is_stored_as_text(database: Database) -> None:
    hostile = "'); DROP TABLE alarm_events;--<script>alert(1)</script>"
    import_text(
        database, f"Timestamp,Tag,Priority,Message\n2026-01-05 08:00:00,T1,High,{hostile}\n"
    )
    with database.session() as session:
        assert session.scalars(select(models.AlarmEvent)).one().message == hostile


# --- storing records directly (shared by imports, simulator and OPC UA) -------------------


def store(database: Database, *records) -> None:
    with database.session() as session:
        source = session.scalar(select(models.DataSource))
        if source is None:
            source = models.DataSource(name="Feed", origin=DataOrigin.SIMULATED)
            session.add(source)
            session.flush()
        job = models.ImportJob(
            data_source_id=source.id, kind=ImportKind.SIMULATION, status=ImportStatus.COMPLETED
        )
        session.add(job)
        session.flush()
        store_records(session, source, job, list(records))


def events(database: Database) -> list[models.AlarmEvent]:
    with database.session() as session:
        return list(
            session.scalars(select(models.AlarmEvent).order_by(models.AlarmEvent.activated_at))
        )


def test_an_alarm_can_continue_across_batches(database: Database) -> None:
    store(database, rec(0))
    store(database, rec(30, ACK), rec(90, OFF))
    (event,) = events(database)
    assert event.state is AlarmState.CLEARED_ACK
    assert event.cleared_at == at(90)


def test_an_older_file_imported_later_rebuilds_history_without_changing_ids(
    database: Database,
) -> None:
    store(database, rec(100), rec(200, OFF))
    (original,) = events(database)
    store(database, rec(0), rec(50, OFF), rec(120, ACK))
    rebuilt = events(database)
    assert [event.activated_at for event in rebuilt] == [at(0), at(100)]
    assert rebuilt[1].id == original.id
    assert rebuilt[1].state is AlarmState.CLEARED_ACK
    assert rebuilt[1].acknowledged_at == at(120)


def test_a_late_clear_resolves_an_unknown_end(database: Database) -> None:
    store(database, rec(0), rec(100))
    assert events(database)[0].state is AlarmState.ENDED_UNKNOWN
    store(database, rec(40, OFF))
    assert events(database)[0].state is AlarmState.CLEARED_UNACK
    with database.session() as session:
        anomalies = session.scalars(select(models.AlarmStateTransition.anomaly)).all()
    assert set(anomalies) == {None}


def test_records_without_an_activation_are_stored_and_flagged(database: Database) -> None:
    store(database, rec(0, OFF))
    assert events(database) == []
    with database.session() as session:
        (transition,) = session.scalars(select(models.AlarmStateTransition)).all()
    assert transition.anomaly is TransitionAnomaly.ORPHAN_CLEAR


def test_definition_and_event_priority_are_separate(database: Database) -> None:
    store(database, rec(0, priority=Priority.LOW), rec(5, OFF, priority=Priority.LOW))
    store(database, rec(10, priority=Priority.CRITICAL))
    assert [event.priority for event in events(database)] == [Priority.LOW, Priority.CRITICAL]
    with database.session() as session:
        assert session.scalars(select(models.AlarmDefinition)).one().priority is Priority.CRITICAL


def test_storing_advances_the_horizon_and_revision(database: Database) -> None:
    store(database, rec(0), rec(60, OFF))
    with database.session() as session:
        source = session.scalars(select(models.DataSource)).one()
        assert source.horizon == at(60)
        assert source.revision == 1


def test_parent_equipment_is_linked(database: Database) -> None:
    store(database, rec(0, ON, "M-101.TEMP", parent_equipment="P-101"))
    with database.session() as session:
        motor = session.scalars(
            select(models.Equipment).where(models.Equipment.tag == "M-101")
        ).one()
        parent = session.get(models.Equipment, motor.parent_id)
    assert parent is not None
    assert parent.tag == "P-101"


def test_equipment_naming_each_other_as_parent_does_not_create_a_loop(database: Database) -> None:
    header = "Timestamp,Tag,Priority,Equipment,Parent,Area\n"
    import_text(
        database,
        header
        + "2026-01-05 08:00:00,A.X,High,A,B,N\n"
        + "2026-01-05 08:00:01,B.X,High,B,C,N\n"
        + "2026-01-05 08:00:02,C.X,High,C,A,N\n",
    )
    with database.session() as session:
        parents = {item.id: item.parent_id for item in session.scalars(select(models.Equipment))}
    assert sum(parent is not None for parent in parents.values()) == 2
    for start in parents:
        steps, current = 0, parents[start]
        while current is not None:
            current, steps = parents[current], steps + 1
            assert steps <= len(parents), "the hierarchy contains a loop"


def test_only_areas_that_are_used_are_created(database: Database) -> None:
    import_text(database, CSV)
    with database.session() as session:
        assert set(session.scalars(select(models.Area.name))) == {"Pumping", "Storage"}


def test_a_data_source_name_that_is_too_long_is_refused(database: Database) -> None:
    with pytest.raises(IngestionError, match="120 characters"):
        import_text(database, CSV, source="x" * 121)
    assert count(database, models.DataSource) == 0
    import_text(database, CSV, source="y" * 120)
    assert import_text(database, CSV, source="y" * 120).duplicate_records == 4


FLAGGED = (
    "Timestamp,Tag,Equipment,Area,Priority,State,Suppressed,Out of service\n"
    "2026-01-05 08:00:00,P-101.SEAL,P-101,Pumping,Low,ACTIVE,No,\n"
    "2026-01-05 09:00:00,P-101.SEAL,P-101,Pumping,Low,ACK,Yes,\n"
    "2026-01-05 08:00:00,T-201.LVL,T-201,Storage,High,ACTIVE,,\n"
)


def stored_flags(database: Database) -> dict[str, tuple[bool | None, bool | None]]:
    with database.session() as session:
        return {
            event.definition.tag: (event.suppressed, event.out_of_service)
            for event in session.scalars(select(models.AlarmEvent))
        }


def test_suppression_flags_are_stored_on_the_event(database: Database) -> None:
    import_text(database, FLAGGED)
    assert stored_flags(database) == {"P-101.SEAL": (True, None), "T-201.LVL": (None, None)}


def test_flags_are_the_same_when_the_history_is_extended_or_rebuilt(database: Database) -> None:
    """The acknowledge row arrives in a later file, and then an older file forces a replay."""
    header, first, second, third = FLAGGED.splitlines(keepends=True)
    import_text(database, header + first + third, source="Extended")
    import_text(database, header + second, source="Extended")
    assert stored_flags(database)["P-101.SEAL"] == (True, None)
    older = "2026-01-05 07:00:00,P-101.SEAL,P-101,Pumping,Low,CLEAR,,\n"
    import_text(database, header + older, source="Extended")
    assert stored_flags(database)["P-101.SEAL"] == (True, None)


def test_records_of_a_log_without_suppression_columns_share_one_statement(
    database: Database,
) -> None:
    """Four more fields per record made the import slower and larger for every other log."""
    draft = ImportService(database).read(CSV.encode(), "log.csv")
    records = normalize(draft.table, draft.suggested_mapping, ImportOptions()).records
    assert all(record.inhibits is NOT_STATED for record in records)
    assert "inhibits" not in records[0].model_fields_set
