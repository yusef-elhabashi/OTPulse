"""Schema, migrations, transactions and backups against a real SQLite file."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError, StatementError

from otpulse.db import models
from otpulse.db.backup import backup_database, list_backups, verify_backup
from otpulse.db.base import Base
from otpulse.db.engine import Database
from otpulse.db.migrate import (
    current_revision,
    downgrade_database,
    head_revision,
    upgrade_database,
)
from otpulse.domain.enums import DataOrigin
from otpulse.errors import DatabaseError

REQUIRED_TABLES = {
    "areas", "equipment", "alarm_definitions", "alarm_events", "alarm_state_transitions",
    "users", "audit_logs", "import_jobs", "detection_results", "detection_evidence",
    "event_correlations", "system_settings",
}  # fmt: skip


def _source(name: str = "Plant") -> models.DataSource:
    return models.DataSource(name=name, origin=DataOrigin.IMPORTED)


def test_migrations_create_every_required_table(database: Database) -> None:
    assert set(inspect(database.engine).get_table_names()) >= REQUIRED_TABLES


def test_migrations_match_the_models(database: Database) -> None:
    with database.engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert differences == []


def test_migrations_can_be_reverted_and_reapplied(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'cycle.db').as_posix()}")
    assert upgrade_database(database) is True
    assert upgrade_database(database) is False, "a second upgrade has nothing to do"
    downgrade_database(database, "base")
    assert set(inspect(database.engine).get_table_names()) == {"alembic_version"}
    assert upgrade_database(database) is True
    assert current_revision(database) == head_revision(database)
    database.dispose()


def test_a_database_of_the_first_release_keeps_its_events(tmp_path: Path) -> None:
    """Events stored before suppression flags existed say nothing about suppression."""
    database = Database(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    upgrade_database(database)
    downgrade_database(database, "0001")
    columns = {item["name"] for item in inspect(database.engine).get_columns("alarm_events")}
    assert "suppressed" not in columns
    with database.engine.begin() as connection:
        connection.execute(text("PRAGMA defer_foreign_keys = ON"))
        for statement in (
            "INSERT INTO data_sources (id, name, origin, revision, created_at) "
            "VALUES (1, 'Plant', 'IMPORTED', 1, '2026-01-05')",
            "INSERT INTO areas (id, data_source_id, name) VALUES (1, 1, 'Pumping')",
            "INSERT INTO equipment (id, data_source_id, area_id, tag, equipment_type) "
            "VALUES (1, 1, 1, 'P-101', 'PUMP')",
            "INSERT INTO alarm_definitions "
            "(id, data_source_id, equipment_id, tag, condition, priority) "
            "VALUES (1, 1, 1, 'P-101.VIB', 'HI', 'HIGH')",
            "INSERT INTO alarm_events (id, data_source_id, definition_id, activation_key, "
            "priority, state, activated_at) "
            "VALUES (1, 1, 1, 'k', 'HIGH', 'ACTIVE_UNACK', '2026-01-05 08:00:00.000000')",
        ):
            connection.execute(text(statement))
    assert upgrade_database(database) is True
    with database.session() as session:
        event = session.scalars(select(models.AlarmEvent)).one()
        assert (event.suppressed, event.bypassed, event.maintenance, event.out_of_service) == (
            None, None, None, None,
        )  # fmt: skip
    database.dispose()


def test_event_queries_use_the_time_index(database: Database) -> None:
    query = (
        "EXPLAIN QUERY PLAN SELECT * FROM alarm_events "
        "WHERE data_source_id = 1 AND activated_at >= '2026-01-01'"
    )
    with database.engine.connect() as connection:
        plan = " ".join(str(row) for row in connection.execute(text(query)))
    assert "ix_alarm_events_source_activated" in plan


def test_a_failed_transaction_leaves_nothing_behind(database: Database) -> None:
    def interrupted() -> None:
        with database.session() as session:
            session.add(_source())
            session.flush()
            raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError):
        interrupted()
    with database.session() as session:
        assert session.scalars(select(models.DataSource)).all() == []


def test_parallel_read_then_write_transactions_all_succeed(database: Database) -> None:
    """The live simulator, an import and an analysis may all write at once."""
    with database.session() as session:
        session.add(_source())
    errors: list[Exception] = []

    def bump() -> None:
        try:
            for _ in range(25):
                with database.session() as session:
                    source = session.scalars(select(models.DataSource)).one()
                    source.revision += 1
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=bump) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    with database.reader() as session:
        assert session.scalars(select(models.DataSource.revision)).one() == 100


def test_reading_is_not_blocked_by_an_open_write(database: Database) -> None:
    with database.session() as writer:
        writer.add(_source("Uncommitted"))
        writer.flush()
        with database.reader() as session:
            assert session.scalars(select(models.DataSource)).all() == []


def test_foreign_keys_are_enforced(database: Database) -> None:
    with pytest.raises(IntegrityError), database.session() as session:
        session.add(models.Area(data_source_id=999, name="Nowhere"))


def test_timestamps_come_back_as_utc(database: Database) -> None:
    local = datetime(2026, 3, 1, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    with database.session() as session:
        source = _source()
        source.horizon = local
        session.add(source)
    with database.session() as session:
        stored = session.scalars(select(models.DataSource)).one().horizon
    assert stored == local
    assert stored is not None
    assert stored.tzinfo is UTC


def test_naive_timestamps_are_refused(database: Database) -> None:
    source = _source()
    source.horizon = datetime(2026, 3, 1, 14, 0)  # noqa: DTZ001
    with pytest.raises(StatementError, match="Naive datetime"), database.session() as session:
        session.add(source)


def test_data_survives_reopening_the_database(database: Database) -> None:
    with database.session() as session:
        session.add(_source("Persistent plant"))
    database.dispose()
    reopened = Database(database.url)
    with reopened.session() as session:
        assert session.scalars(select(models.DataSource.name)).all() == ["Persistent plant"]
    reopened.dispose()


def test_backup_is_a_complete_verified_copy(database: Database, tmp_path: Path) -> None:
    with database.session() as session:
        session.add(_source("Backed up"))
    path = backup_database(database, tmp_path / "backups", label="before / upgrade")
    assert path.name.endswith("-before-upgrade.db")
    assert list_backups(tmp_path / "backups") == [path]
    assert [item.name for item in path.parent.iterdir()] == [path.name]  # no -wal or -shm
    copy = Database(f"sqlite:///{path.as_posix()}")
    with copy.session() as session:
        assert session.scalars(select(models.DataSource.name)).all() == ["Backed up"]
    copy.dispose()


def test_a_damaged_backup_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "broken.db"
    path.write_bytes(b"this is not a database" * 100)
    with pytest.raises(DatabaseError, match="not a readable database"):
        verify_backup(path)
