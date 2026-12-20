"""Create a schema migration from the difference between the models and the latest revision.

    .venv\\Scripts\\python.exe scripts\\new_migration.py 0002 "add shift calendar"

A throwaway database in a temporary folder is used, never the application's own. Review the
generated file before committing it.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from alembic import command

from otpulse.db.engine import Database
from otpulse.db.migrate import _alembic_config, upgrade_database


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    revision, message = sys.argv[1:]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        database = Database(f"sqlite:///{(Path(folder) / 'scratch.db').as_posix()}")
        if any(Path("src/otpulse/db/migrations/versions").glob("*.py")):
            upgrade_database(database)
        with database.engine.begin() as connection:
            config = _alembic_config(connection)
            config.set_main_option("file_template", "%%(rev)s_%%(slug)s")
            command.revision(config, message=message, autogenerate=True, rev_id=revision)
        database.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
