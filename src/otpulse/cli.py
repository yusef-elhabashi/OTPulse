"""Command line: ``python -m otpulse <command>``."""

from __future__ import annotations

import argparse
import csv
import getpass
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from otpulse.application import Application
from otpulse.config import DEFAULT_PORT, AppConfig
from otpulse.db.backup import restore_database
from otpulse.domain.records import CanonicalRecord
from otpulse.errors import OTPulseError
from otpulse.ingestion.normalizer import ImportOptions
from otpulse.security.permissions import LOCAL_OPERATOR
from otpulse.simulator.scenarios import SCENARIOS, get_scenario
from otpulse.version import __version__


def _moment(text: str) -> datetime:
    """An ISO 8601 time given on the command line; without an offset it is UTC."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a date and time such as 2026-01-05T06:00:00"
        ) from None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="otpulse", description="OTPulse alarm analytics")
    parser.add_argument("--version", action="version", version=f"OTPulse {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="start the dashboard")
    run.add_argument("--port", type=int, default=DEFAULT_PORT)
    run.add_argument("--no-browser", action="store_true", help="do not open a browser window")

    commands.add_parser("init-db", help="create the database or apply pending migrations")

    admin = commands.add_parser("create-admin", help="create the first administrator")
    admin.add_argument("username")
    admin.add_argument("--display-name", default="")

    importer = commands.add_parser("import", help="import an alarm log")
    importer.add_argument("file", type=Path)
    importer.add_argument("--source", required=True, help="name of the data source")
    importer.add_argument("--timezone", default="UTC", help="timezone of times without an offset")

    simulate = commands.add_parser("simulate", help="run a complete simulation scenario")
    simulate.add_argument("scenario", choices=sorted(SCENARIOS))
    simulate.add_argument("--seed", type=int, default=42)

    sample = commands.add_parser("sample", help="write a simulated alarm log as CSV")
    sample.add_argument("scenario", choices=sorted(SCENARIOS))
    sample.add_argument("output", type=Path)
    sample.add_argument("--seed", type=int, default=42)
    sample.add_argument(
        "--start", type=_moment, default="2026-01-05T00:00:00", help="plant start time, UTC"
    )

    commands.add_parser("backup", help="back up the database")
    restore = commands.add_parser("restore", help="replace the database with a backup")
    restore.add_argument("file", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        return _dispatch(arguments)
    except OTPulseError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


def _dispatch(arguments: argparse.Namespace) -> int:
    if arguments.command == "run":
        from otpulse.ui.server import run  # the web stack is needed by this command only

        return run(arguments.port, not arguments.no_browser)
    if arguments.command == "sample":
        return _write_sample(arguments)
    config = AppConfig()
    if arguments.command == "restore":
        saved = restore_database(config.sqlalchemy_url, arguments.file, config.backup_dir)
        if saved:
            print(f"The previous database was saved as {saved}")
        print(f"Restored {arguments.file}")
        return 0
    application = Application(config)
    try:
        return _with_application(application, arguments)
    finally:
        application.close()


def _with_application(application: Application, arguments: argparse.Namespace) -> int:
    if arguments.command == "init-db":
        print(f"Database ready: {application.database.sqlite_path or 'external server'}")
    elif arguments.command == "create-admin":
        password = getpass.getpass("Password (12 characters or more): ")
        if password != getpass.getpass("Repeat the password: "):
            print("Error: The passwords differ.", file=sys.stderr)
            return 1
        actor = application.auth.create_first_administrator(
            arguments.username, arguments.display_name, password
        )
        print(f"Administrator {actor.username} created")
    elif arguments.command == "import":
        return _import_file(application, arguments)
    elif arguments.command == "simulate":
        source_id = application.simulate_instantly(
            LOCAL_OPERATOR, arguments.scenario, arguments.seed
        )
        snapshot = application.snapshot(source_id)
        print(
            f"{snapshot.name}: {len(snapshot.events):,} alarm events, "
            f"{len(snapshot.detections):,} detections, {len(snapshot.correlations):,} correlations"
        )
    elif arguments.command == "backup":
        print(f"Backup written to {application.create_backup(LOCAL_OPERATOR)}")
    return 0


def _import_file(application: Application, arguments: argparse.Namespace) -> int:
    path: Path = arguments.file
    if not path.is_file():
        print(f"Error: {path} does not exist.", file=sys.stderr)
        return 1
    draft = application.read_file(LOCAL_OPERATOR, path.read_bytes(), path.name)
    options = ImportOptions(timezone=arguments.timezone)
    job = application.import_file(
        LOCAL_OPERATOR, draft, draft.suggested_mapping, options, arguments.source
    )
    print(
        f"{job.accepted_records:,} records accepted, {job.rejected_rows:,} rows rejected, "
        f"{job.duplicate_records:,} duplicates, {job.events_created:,} alarm events created"
    )
    return 0


SAMPLE_COLUMNS = (
    "Timestamp", "Tag", "Condition", "Equipment", "Equipment Name", "Equipment Type",
    "Parent Equipment", "Area", "Priority", "State", "Description", "Value", "Limit",
    "Engineering Unit", "Operator", "Data Origin",
)  # fmt: skip


FLAG_COLUMNS = ("Suppressed", "Bypassed", "Maintenance", "Out Of Service")
"""Added only to samples in which a record says something about them."""


def sample_row(record: CanonicalRecord) -> list[object]:
    """A record in the column layout of the sample files."""
    return [
        record.occurred_at.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        record.tag,
        record.condition,
        record.equipment,
        record.equipment_name,
        record.equipment_type.label if record.equipment_type else None,
        record.parent_equipment,
        record.area,
        record.priority.label,
        {"ACTIVATE": "ACTIVE", "ACKNOWLEDGE": "ACKNOWLEDGED", "CLEAR": "CLEARED"}[record.action],
        record.message,
        record.value,
        record.setpoint,
        record.unit,
        record.operator,
        "SIMULATED",  # so that the file says what it is, wherever it ends up
    ]


def _write_sample(arguments: argparse.Namespace) -> int:
    records = get_scenario(arguments.scenario).generate(arguments.seed, arguments.start)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    with arguments.output.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        if any(value is not None for record in records for value in record.inhibits):
            words = {True: "Yes", False: "No", None: None}
            writer.writerow([*SAMPLE_COLUMNS, *FLAG_COLUMNS])
            writer.writerows(
                [*sample_row(record), *(words[value] for value in record.inhibits)]
                for record in records
            )
        else:
            writer.writerow(SAMPLE_COLUMNS)
            writer.writerows(sample_row(record) for record in records)
    print(f"{len(records):,} simulated records written to {arguments.output}")
    return 0
