"""Consistent online backups of the local SQLite database."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from otpulse.db.engine import Database
from otpulse.errors import DatabaseError


def backup_database(database: Database, backup_dir: Path, label: str = "manual") -> Path:
    """Copy the live database with SQLite's online backup API and verify the copy."""
    source = database.sqlite_path
    if source is None:
        raise DatabaseError("Built-in backups cover SQLite only. Use your server's backup tool.")
    if not source.is_file():
        raise DatabaseError("There is no database file to back up yet.")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    safe_label = re.sub(r"[^A-Za-z0-9_-]+", "-", label).strip("-") or "backup"
    target = backup_dir / f"otpulse-{stamp}-{safe_label}.db"
    with closing(sqlite3.connect(source)) as live, closing(sqlite3.connect(target)) as copy:
        live.backup(copy)
    verify_backup(target)
    return target


def verify_backup(path: Path) -> None:
    """Raise unless ``path`` is an intact OTPulse database."""
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
            intact = connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            known = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
            ).fetchone()
    except sqlite3.DatabaseError as error:
        raise DatabaseError(f"{path.name} is not a readable database.") from error
    if not intact or known is None:
        raise DatabaseError(f"{path.name} is damaged or is not an OTPulse database.")


def list_backups(backup_dir: Path) -> list[Path]:
    """Existing backups, newest first."""
    return sorted(backup_dir.glob("otpulse-*.db"), reverse=True)
