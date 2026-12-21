"""Permissions, audit trail and workflows through the application service and the CLI."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from otpulse import cli
from otpulse.analytics.period import Period
from otpulse.application import Application
from otpulse.config import AppConfig
from otpulse.db import models
from otpulse.db.engine import Database
from otpulse.detection.params import DetectionParams, FloodParams
from otpulse.domain.enums import DataOrigin, EquipmentType, Priority, Role, ThresholdMetric
from otpulse.errors import ConnectivityError, InputError, OTPulseError, PermissionDeniedError
from otpulse.ingestion.normalizer import ImportOptions
from otpulse.reporting.service import ReportFormat, ReportRequest
from otpulse.security.permissions import Actor
from otpulse.system.settings import DisplaySettings, OpcUaSettings

START = datetime(2026, 1, 5, tzinfo=UTC)
CSV = b"Timestamp,Tag,Equipment,Area,Priority,State\n2026-01-05 08:00:00,A.B,A,North,High,ACTIVE\n"


@pytest.fixture
def app(database: Database, tmp_path: Path) -> Iterator[Application]:
    instance = Application(AppConfig(home=tmp_path, database_url=database.url))
    yield instance
    instance.close()


def actor(role: Role) -> Actor:
    return Actor(1, role.value.lower(), role.label, role)


VIEWER, ENGINEER, ADMIN = (actor(role) for role in (Role.VIEWER, Role.ENGINEER, Role.ADMINISTRATOR))


def import_sample(app: Application, who: Actor = ENGINEER, source: str = "Plant"):
    draft = app.read_file(who, CSV, "log.csv")
    return app.import_file(who, draft, draft.suggested_mapping, ImportOptions(), source)


def test_viewers_cannot_change_anything(app: Application) -> None:
    import_sample(app)
    draft = app.read_file(ENGINEER, CSV, "log.csv")
    rule = models.ThresholdRule(
        name="R", metric=ThresholdMetric.ACK_TIME, threshold=1, severity=Priority.LOW
    )
    attempts = [
        lambda: app.read_file(VIEWER, CSV, "log.csv"),
        lambda: app.import_file(VIEWER, draft, draft.suggested_mapping, ImportOptions(), "Plant"),
        lambda: app.analyse(VIEWER, 1),
        lambda: app.simulate_instantly(VIEWER, "normal", 1),
        lambda: app.start_simulation(VIEWER, "normal", 1, 60),
        lambda: app.save_settings(VIEWER, DetectionParams()),
        lambda: app.save_rule(VIEWER, rule),
        lambda: app.delete_rule(VIEWER, 1),
        lambda: app.delete_source(VIEWER, 1),
        lambda: app.update_equipment(
            VIEWER, 1, name="", equipment_type=EquipmentType.PUMP, area_name="X", parent_id=None
        ),
        lambda: app.create_user(VIEWER, "new", "New", Role.ADMINISTRATOR, "a long phrase 42"),
        lambda: app.create_backup(VIEWER),
        lambda: app.test_opcua(VIEWER),
        lambda: app.audit_trail(VIEWER),
    ]
    for attempt in attempts:
        with pytest.raises(PermissionDeniedError):
            attempt()
    with app.database.reader() as session:
        assert len(session.scalars(select(models.DataSource)).all()) == 1
        assert session.scalars(select(models.User)).all() == []


def test_engineers_cannot_administer(app: Application) -> None:
    import_sample(app)
    for attempt in (
        lambda: app.create_user(ENGINEER, "new", "New", Role.VIEWER, "a long phrase 42"),
        lambda: app.save_settings(ENGINEER, DisplaySettings()),
        lambda: app.save_settings(ENGINEER, OpcUaSettings()),
        lambda: app.delete_source(ENGINEER, 1),
        lambda: app.create_backup(ENGINEER),
    ):
        with pytest.raises(PermissionDeniedError):
            attempt()


def test_every_outcome_is_audited(app: Application) -> None:
    import_sample(app)
    with pytest.raises(PermissionDeniedError):
        app.create_backup(VIEWER)
    with pytest.raises(OTPulseError):
        app.read_file(ENGINEER, b"MZ", "virus.exe")
    app.save_settings(ENGINEER, DetectionParams(flood=FloodParams(start_count=20)))
    entries = {(e.username, e.action, e.succeeded): e for e in app.audit_trail(ADMIN)}
    assert entries["engineer", "data.import", True].details["accepted"] == 1
    assert entries["viewer", "system.backup", False].details["reason"] == "permission denied"
    assert entries["engineer", "data.read_file", False].target == "virus.exe"
    change = entries["engineer", "settings.save", True].details["changed"]["flood"]
    assert (change["from"]["start_count"], change["to"]["start_count"]) == (10, 20)


def test_passwords_never_reach_audit_trail_or_log(app: Application, tmp_path: Path) -> None:
    app.create_user(ADMIN, "newbie", "New", Role.VIEWER, "a long phrase 42")
    with pytest.raises(OTPulseError):
        app.auth.sign_in("newbie", "wrong but secret 77")
    text = " ".join(str(vars(entry)) for entry in app.audit_trail(ADMIN))
    log = (tmp_path / "logs" / "otpulse.log").read_text(encoding="utf-8")
    for secret in ("a long phrase 42", "wrong but secret 77"):
        assert secret not in text + log


def test_import_is_analysed_and_deleting_the_source_removes_everything(app: Application) -> None:
    job = import_sample(app)
    with app.database.reader() as session:
        assert session.scalars(select(models.AnalysisRun)).one().event_count == 1
    app.delete_source(ADMIN, job.data_source_id)
    with app.database.reader() as session:
        for model in (
            models.AlarmEvent, models.AlarmStateTransition, models.AlarmDefinition,
            models.Equipment, models.Area, models.ImportJob, models.AnalysisRun,
        ):  # fmt: skip
            assert session.scalars(select(model)).all() == [], model.__name__


def test_equipment_registry_edits(app: Application) -> None:
    source_id = app.simulate_instantly(ENGINEER, "normal", 1, START)
    by_tag = {item.tag: item for item in app.equipment(source_id)}
    pump, motor = by_tag["P-101"], by_tag["M-101"]
    app.update_equipment(
        ENGINEER,
        pump.id,
        name="Renamed",
        equipment_type=EquipmentType.VALVE,
        area_name="New area",
        parent_id=None,
    )
    changed = {item.tag: item for item in app.equipment(source_id)}["P-101"]
    assert (changed.name, changed.equipment_type, changed.area.name) == (
        "Renamed",
        EquipmentType.VALVE,
        "New area",
    )
    with pytest.raises(InputError, match="part of itself"):
        app.update_equipment(
            ENGINEER,
            pump.id,
            name="",
            equipment_type=EquipmentType.PUMP,
            area_name="New area",
            parent_id=motor.id,
        )


def test_a_loop_in_stored_parents_cannot_freeze_an_edit(app: Application) -> None:
    """Databases written by earlier versions may contain such a loop."""
    job = import_sample(app)
    with app.database.session() as session:
        first = session.scalars(select(models.Equipment)).one()
        second, third = (
            models.Equipment(data_source_id=first.data_source_id, area_id=first.area_id, tag=tag)
            for tag in ("LOOP-1", "LOOP-2")
        )
        session.add_all([second, third])
        session.flush()
        second.parent_id, third.parent_id = third.id, second.id
        item_id, parent_id = first.id, second.id

    def edit() -> None:
        app.update_equipment(
            ENGINEER, item_id, name="A", equipment_type=EquipmentType.PUMP, area_name="North",
            parent_id=parent_id,
        )  # fmt: skip

    worker = threading.Thread(target=edit, daemon=True)
    worker.start()
    worker.join(10)
    assert not worker.is_alive(), "the edit never finished"
    edited = {item.id: item for item in app.equipment(job.data_source_id)}
    assert edited[item_id].parent_id == parent_id


def test_rules_can_be_edited_and_deleted(app: Application) -> None:
    rule = app.rules()[0]
    rule.threshold = 7
    app.save_rule(ENGINEER, rule)
    assert app.rules()[0].threshold == 7
    app.delete_rule(ENGINEER, rule.id)
    assert rule.id not in {item.id for item in app.rules()}


def test_reports_are_available_to_viewers(app: Application) -> None:
    source_id = app.simulate_instantly(ENGINEER, "alarm_flood", 1, START)
    period = app.snapshot(source_id).full_period()
    report = app.create_report(VIEWER, ReportRequest(source_id, period, ReportFormat.PDF))
    assert len(report.content) > 10_000


def test_health_reports_measured_facts(app: Application) -> None:
    before = app.health()
    assert before.database_ok
    assert before.last_import is None
    import_sample(app)
    after = app.health()
    assert after.last_import_source == "Plant"
    assert after.database_bytes > 0


def test_nothing_connects_to_opcua_by_itself(app: Application) -> None:
    assert app.opcua_status().state == "DISABLED"
    with pytest.raises(ConnectivityError, match="disabled"):
        app.test_opcua(ADMIN)


def test_period_must_run_forwards() -> None:
    with pytest.raises(InputError):
        Period(START, START)


# --- command line -------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("OTPULSE_HOME", str(tmp_path))
    return tmp_path


def sources(home: Path) -> list[models.DataSource]:
    database = Database(f"sqlite:///{(home / 'data' / 'otpulse.db').as_posix()}")
    with database.reader() as session:
        found = list(session.scalars(select(models.DataSource)))
    database.dispose()
    return found


def test_sample_files_can_be_imported_from_the_command_line(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sample = home / "sample.csv"
    assert cli.main(["sample", "pump_failure", str(sample)]) == 0
    assert cli.main(["import", str(sample), "--source", "CLI plant"]) == 0
    assert "0 rows rejected, 0 duplicates" in capsys.readouterr().out
    (source,) = sources(home)
    assert (source.name, source.origin) == ("CLI plant", DataOrigin.IMPORTED)


def test_a_start_time_that_cannot_be_read_is_explained(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "sample.csv"
    with pytest.raises(SystemExit) as stopped:
        cli.main(["sample", "normal", str(target), "--start", "yesterday"])
    assert stopped.value.code == 2
    assert "'yesterday' is not a date and time" in capsys.readouterr().err
    assert not target.exists()


def test_backup_and_restore(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["simulate", "low_flow"]) == 0
    assert cli.main(["backup"]) == 0
    (backup,) = (home / "backups").glob("*.db")
    assert cli.main(["simulate", "normal"]) == 0
    assert len(sources(home)) == 2
    assert cli.main(["restore", str(backup)]) == 0
    assert len(sources(home)) == 1
    assert len(list((home / "backups").glob("*before-restore.db"))) == 1
    broken = home / "broken.db"
    broken.write_text("nonsense" * 500)
    assert cli.main(["restore", str(broken)]) == 1
    assert "not a readable database" in capsys.readouterr().err
    assert len(sources(home)) == 1
