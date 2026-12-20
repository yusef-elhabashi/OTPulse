"""Apply schema migrations programmatically."""

from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection

from otpulse.db.backup import backup_database
from otpulse.db.engine import Database

logger = logging.getLogger(__name__)


def _alembic_config(connection: Connection) -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.set_main_option("path_separator", "os")
    config.attributes["connection"] = connection
    return config


def current_revision(database: Database) -> str | None:
    with database.engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def head_revision(database: Database) -> str | None:
    with database.engine.connect() as connection:
        return ScriptDirectory.from_config(_alembic_config(connection)).get_current_head()


def upgrade_database(database: Database, backup_dir: Path | None = None) -> bool:
    """Bring the schema to the newest revision. Returns whether anything was applied.

    An existing SQLite database is backed up first when ``backup_dir`` is given.
    """
    before, head = current_revision(database), head_revision(database)
    if before == head:
        return False
    if before is not None and backup_dir is not None and database.sqlite_path is not None:
        backup_database(database, backup_dir, label="pre-migration")
    with database.engine.begin() as connection:
        command.upgrade(_alembic_config(connection), "head")
    logger.info("Database migrated", extra={"from_revision": before, "to_revision": head})
    return True


def downgrade_database(database: Database, revision: str) -> None:
    """Revert to ``revision`` (``"base"`` removes every table). Used by tests and recovery."""
    with database.engine.begin() as connection:
        command.downgrade(_alembic_config(connection), revision)
