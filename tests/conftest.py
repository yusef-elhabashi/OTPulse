"""Shared fixtures. Every test gets its own migrated database in a temporary folder."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from otpulse.db.engine import Database
from otpulse.db.migrate import upgrade_database


@pytest.fixture(scope="session")
def migrated_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A freshly migrated database file, copied per test because migrating is the slow part."""
    path = tmp_path_factory.mktemp("template") / "template.db"
    database = Database(f"sqlite:///{path.as_posix()}")
    upgrade_database(database)
    with database.engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    database.dispose()
    return path


@pytest.fixture
def database(migrated_template: Path, tmp_path: Path) -> Iterator[Database]:
    path = tmp_path / "otpulse.db"
    shutil.copyfile(migrated_template, path)
    instance = Database(f"sqlite:///{path.as_posix()}")
    yield instance
    instance.dispose()
