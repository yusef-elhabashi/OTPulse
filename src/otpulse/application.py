"""The application service: every action a user can take.

The dashboard and the command line call this class and nothing below it. Each changing action
names the permission it needs and is written to the audit trail, whether it succeeds, fails
or is refused. A page that forgets a check therefore cannot bypass one.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import joinedload

from otpulse.alarms.queries import AlarmDetail, get_alarm
from otpulse.alarms.store import store_records
from otpulse.analytics.snapshot import Snapshot, load_snapshot
from otpulse.config import AppConfig
from otpulse.connectivity.opcua import (
    ConnectionStatus,
    OpcUaAdapter,
    readings_to_records,
)
from otpulse.correlation.params import CorrelationParams
from otpulse.db.backup import backup_database, list_backups
from otpulse.db.base import utc_now
from otpulse.db.engine import Database
from otpulse.db.migrate import current_revision, upgrade_database
from otpulse.db.models import (
    AlarmEvent,
    Area,
    AuditLog,
    DataSource,
    DetectionEvidence,
    DetectionResult,
    Equipment,
    EventCorrelation,
    EventCorrelationMember,
    ImportIssue,
    ImportJob,
    ThresholdRule,
)
from otpulse.detection.params import DetectionParams
from otpulse.domain.enums import DataOrigin, EquipmentType, ImportKind, ImportStatus, Role
from otpulse.errors import InputError, NotFoundError, OTPulseError, PermissionDeniedError
from otpulse.ingestion.mapping import ColumnMapping
from otpulse.ingestion.normalizer import ImportOptions
from otpulse.ingestion.service import ImportDraft, ImportPreview, ImportService
from otpulse.intelligence.rules import add_default_rules, delete_rule, list_rules, save_rule
from otpulse.intelligence.service import AnalysisSummary, IntelligenceService
from otpulse.logging_config import configure_logging
from otpulse.reporting.service import Report, ReportRequest, ReportService
from otpulse.security.audit import list_entries, record
from otpulse.security.auth import AuthService
from otpulse.security.permissions import Actor, Permission
from otpulse.simulator.service import SimulatorService
from otpulse.system.settings import OpcUaSettings, SimulatorSettings, load_settings, save_settings
from otpulse.version import __version__

logger = logging.getLogger(__name__)

_SETTINGS_PERMISSION: dict[type[BaseModel], Permission] = {
    DetectionParams: Permission.EDIT_THRESHOLDS,
    CorrelationParams: Permission.EDIT_THRESHOLDS,
    SimulatorSettings: Permission.RUN_SIMULATION,
}
"""Permission to change a settings group. Groups not listed need MANAGE_SYSTEM."""


@dataclass(frozen=True, slots=True)
class Health:
    """Measured state of the installation. Nothing here is assumed."""

    database_ok: bool
    database_detail: str
    database_bytes: int | None
    schema_revision: str | None
    last_import: ImportJob | None
    last_import_source: str | None
    data_sources: int


class Application:
    def __init__(self, config: AppConfig) -> None:
        """Open the database, apply pending migrations and prepare the services."""
        config.ensure_directories()
        configure_logging(config.log_dir, config.log_level)
        self.config = config
        self.database = Database(config.sqlalchemy_url)
        upgrade_database(self.database, config.backup_dir)
        with self.database.session() as session:
            add_default_rules(session)
            simulator_settings = load_settings(session, SimulatorSettings)
        self.auth = AuthService(
            self.database, config.session_idle_minutes, config.session_max_hours
        )
        self._imports = ImportService(
            self.database, config.max_upload_mb * 1024 * 1024, config.max_import_rows
        )
        self._intelligence = IntelligenceService(self.database)
        self._reports = ReportService(self.database)
        self.simulator = SimulatorService(self.database, simulator_settings.tick_seconds)
        self._opcua: OpcUaAdapter | None = None
        self._opcua_lock = threading.Lock()
        logger.info("OTPulse started", extra={"version": __version__})

    # --- authorisation and audit ----------------------------------------------------------

    @contextmanager
    def _action(
        self, actor: Actor, permission: Permission, action: str, target: str | None = None
    ) -> Iterator[dict[str, Any]]:
        """Check the permission, run the body, and write one audit entry with its outcome.

        The body may add facts worth keeping to the yielded dictionary.
        """
        details: dict[str, Any] = {}
        if not actor.can(permission):
            self._audit(actor, action, target, False, {"reason": "permission denied"})
            raise PermissionDeniedError(
                f"Your role ({actor.role.label}) does not allow this: {permission.label.lower()}."
            )
        try:
            yield details
        except Exception as error:
            reason = str(error) if isinstance(error, OTPulseError) else type(error).__name__
            self._audit(actor, action, target, False, {**details, "reason": reason[:300]})
            raise
        self._audit(actor, action, target, True, details)

    def _audit(
        self, actor: Actor, action: str, target: str | None, ok: bool, details: dict[str, Any]
    ) -> None:
        with self.database.session() as session:
            record(session, actor.username, action, target, succeeded=ok, details=details or None)

    # --- data sources ---------------------------------------------------------------------

    def data_sources(self) -> list[DataSource]:
        """Newest first."""
        with self.database.reader() as session:
            return list(session.scalars(select(DataSource).order_by(DataSource.id.desc())))

    def data_source(self, source_id: int) -> DataSource | None:
        with self.database.reader() as session:
            return session.get(DataSource, source_id)

    def snapshot(self, source_id: int) -> Snapshot:
        with self.database.reader() as session:
            return load_snapshot(session, source_id)

    def delete_source(self, actor: Actor, source_id: int) -> None:
        """Remove a data source and everything derived from it."""
        source = self.data_source(source_id)
        if source is None:
            raise NotFoundError("That data source no longer exists.")
        simulated = source.origin is DataOrigin.SIMULATED
        permission = Permission.RUN_SIMULATION if simulated else Permission.MANAGE_SYSTEM
        with self._action(actor, permission, "data.delete", source.name) as details:
            running = self.simulator.status()
            if running.state.is_active and running.source_id == source_id:
                raise InputError("Stop the simulation before deleting its data.")
            with self.database.session() as session:
                details["origin"] = source.origin.value
                details["alarm_events"] = session.scalar(
                    select(func.count())
                    .select_from(AlarmEvent)
                    .where(AlarmEvent.data_source_id == source_id)
                )
                session.execute(delete(DataSource).where(DataSource.id == source_id))

    # --- imports --------------------------------------------------------------------------

    def read_file(self, actor: Actor, data: bytes, file_name: str) -> ImportDraft:
        """Open an uploaded file. Nothing is stored, so only refusals are audited."""
        if not actor.can(Permission.IMPORT_DATA):
            with self._action(actor, Permission.IMPORT_DATA, "data.read_file", file_name):
                pass
        try:
            return self._imports.read(data, file_name)
        except OTPulseError as error:
            self._audit(actor, "data.read_file", file_name, False, {"reason": str(error)[:300]})
            raise

    def preview_import(
        self, draft: ImportDraft, mapping: ColumnMapping, options: ImportOptions, source_name: str
    ) -> ImportPreview:
        return self._imports.preview(draft, mapping, options, source_name)

    def import_file(
        self,
        actor: Actor,
        draft: ImportDraft,
        mapping: ColumnMapping,
        options: ImportOptions,
        source_name: str,
    ) -> ImportJob:
        """Store a previewed file and analyse the data source."""
        name = draft.table.file_name
        with self._action(actor, Permission.IMPORT_DATA, "data.import", name) as details:
            details["sha256"] = draft.table.sha256
            job = self._imports.commit(draft, mapping, options, source_name, actor.username)
            details |= {
                "data_source": source_name,
                "accepted": job.accepted_records,
                "rejected": job.rejected_rows,
                "duplicates": job.duplicate_records,
            }
            if job.accepted_records:
                self._intelligence.analyse(job.data_source_id, actor.username)
            return job

    def import_history(self, limit: int = 200) -> list[ImportJob]:
        with self.database.reader() as session:
            return list(
                session.scalars(
                    select(ImportJob)
                    .options(joinedload(ImportJob.data_source))
                    .order_by(ImportJob.id.desc())
                    .limit(limit)
                )
            )

    def import_issues(self, job_id: int, limit: int = 5000) -> list[ImportIssue]:
        with self.database.reader() as session:
            return list(
                session.scalars(
                    select(ImportIssue)
                    .where(ImportIssue.import_job_id == job_id)
                    .order_by(ImportIssue.severity, ImportIssue.row_number)
                    .limit(limit)
                )
            )

    # --- analysis -------------------------------------------------------------------------

    def analyse(self, actor: Actor, source_id: int) -> AnalysisSummary:
        with self._action(
            actor, Permission.RUN_ANALYSIS, "analysis.run", str(source_id)
        ) as details:
            summary = self._intelligence.analyse(source_id, actor.username)
            details |= {"detections": summary.detections, "correlations": summary.correlations}
            return summary

    def alarm(self, event_id: int) -> AlarmDetail:
        with self.database.reader() as session:
            return get_alarm(session, event_id)

    def detection(self, detection_id: int) -> tuple[DetectionResult, list[DetectionEvidence]]:
        with self.database.reader() as session:
            result = session.get(DetectionResult, detection_id)
            if result is None:
                raise NotFoundError("That detection no longer exists. The analysis was repeated.")
            return result, list(result.evidence)

    def correlation(
        self, correlation_id: int
    ) -> tuple[EventCorrelation, list[EventCorrelationMember]]:
        with self.database.reader() as session:
            result = session.get(EventCorrelation, correlation_id)
            if result is None:
                raise NotFoundError("That correlation no longer exists. The analysis was repeated.")
            return result, list(result.members)

    # --- simulation -----------------------------------------------------------------------

    def simulate_instantly(
        self, actor: Actor, scenario: str, seed: int, start: datetime | None = None
    ) -> int:
        with self._action(actor, Permission.RUN_SIMULATION, "simulation.run", scenario) as details:
            source_id = self.simulator.run_instantly(scenario, seed, start, actor.username)
            details |= {"seed": seed, "data_source_id": source_id}
            return source_id

    def start_simulation(self, actor: Actor, scenario: str, seed: int, speed: float) -> int:
        with self._action(
            actor, Permission.RUN_SIMULATION, "simulation.start", scenario
        ) as details:
            source_id = self.simulator.start(scenario, seed, speed, username=actor.username)
            details |= {"seed": seed, "speed": speed, "data_source_id": source_id}
            return source_id

    def pause_simulation(self, actor: Actor) -> None:
        with self._action(actor, Permission.RUN_SIMULATION, "simulation.pause"):
            self.simulator.pause()

    def resume_simulation(self, actor: Actor) -> None:
        with self._action(actor, Permission.RUN_SIMULATION, "simulation.resume"):
            self.simulator.resume()

    def stop_simulation(self, actor: Actor) -> None:
        with self._action(actor, Permission.RUN_SIMULATION, "simulation.stop"):
            self.simulator.stop()

    def set_simulation_speed(self, actor: Actor, speed: float) -> None:
        with self._action(actor, Permission.RUN_SIMULATION, "simulation.speed", f"{speed:g}"):
            self.simulator.set_speed(speed)

    # --- equipment ------------------------------------------------------------------------

    def equipment(self, source_id: int) -> list[Equipment]:
        with self.database.reader() as session:
            return list(
                session.scalars(
                    select(Equipment)
                    .where(Equipment.data_source_id == source_id)
                    .options(joinedload(Equipment.area))
                    .order_by(Equipment.tag)
                )
            )

    def areas(self, source_id: int) -> list[Area]:
        with self.database.reader() as session:
            return list(
                session.scalars(
                    select(Area).where(Area.data_source_id == source_id).order_by(Area.name)
                )
            )

    def update_equipment(
        self,
        actor: Actor,
        equipment_id: int,
        *,
        name: str,
        equipment_type: EquipmentType,
        area_name: str,
        parent_id: int | None,
    ) -> None:
        """Edit the registry entry. An unknown area name creates that area."""
        with (
            self._action(
                actor, Permission.EDIT_EQUIPMENT, "equipment.update", str(equipment_id)
            ) as details,
            self.database.session() as session,
        ):
            item = session.get(Equipment, equipment_id)
            if item is None:
                raise NotFoundError("That equipment no longer exists.")
            area_name = area_name.strip()
            if not area_name or len(area_name) > 120:
                raise InputError("Enter an area name of up to 120 characters.")
            if len(name.strip()) > 200:
                raise InputError("Enter a name of up to 200 characters.")
            ancestor = parent_id
            seen: set[int] = set()
            while ancestor is not None and ancestor not in seen:
                if ancestor == item.id:
                    raise InputError("Equipment cannot be part of itself.")
                seen.add(ancestor)
                parent = session.get(Equipment, ancestor)
                if parent is None or parent.data_source_id != item.data_source_id:
                    raise InputError("Choose parent equipment from the same data source.")
                ancestor = parent.parent_id
            area = session.scalar(
                select(Area).where(
                    Area.data_source_id == item.data_source_id, Area.name == area_name
                )
            )
            if area is None:
                area = Area(data_source_id=item.data_source_id, name=area_name)
                session.add(area)
                session.flush()
            item.name = name.strip() or None
            item.equipment_type = equipment_type
            item.area_id = area.id
            item.parent_id = parent_id
            session.get_one(DataSource, item.data_source_id).revision += 1
            details |= {"tag": item.tag, "area": area_name, "type": equipment_type.value}

    # --- reports --------------------------------------------------------------------------

    def create_report(self, actor: Actor, request: ReportRequest) -> Report:
        with self._action(actor, Permission.CREATE_REPORTS, "report.create") as details:
            report = self._reports.generate(request)
            details |= {"file": report.file_name, "bytes": len(report.content)}
            return report

    # --- settings and rules ---------------------------------------------------------------

    def settings[M: BaseModel](self, model: type[M]) -> M:
        with self.database.reader() as session:
            return load_settings(session, model)

    def save_settings(self, actor: Actor, value: BaseModel) -> None:
        kind = type(value)
        permission = _SETTINGS_PERMISSION.get(kind, Permission.MANAGE_SYSTEM)
        with self._action(actor, permission, "settings.save", kind.__name__) as details:
            with self.database.session() as session:
                old = load_settings(session, kind).model_dump(mode="json")
                new = value.model_dump(mode="json")
                details["changed"] = {
                    key: {"from": old[key], "to": new[key]} for key in new if old[key] != new[key]
                }
                save_settings(session, value, actor.username)
            if isinstance(value, OpcUaSettings):
                with self._opcua_lock:
                    self._opcua = None
            if isinstance(value, SimulatorSettings):
                self.simulator.tick_seconds = value.tick_seconds

    def rules(self) -> list[ThresholdRule]:
        with self.database.reader() as session:
            return list_rules(session)

    def save_rule(self, actor: Actor, rule: ThresholdRule) -> None:
        with (
            self._action(actor, Permission.EDIT_THRESHOLDS, "rule.save", rule.name) as details,
            self.database.session() as session,
        ):
            stored = save_rule(session, session.merge(rule) if rule.id else rule)
            details |= {
                "metric": stored.metric.value,
                "threshold": stored.threshold,
                "enabled": stored.enabled,
            }

    def delete_rule(self, actor: Actor, rule_id: int) -> None:
        with (
            self._action(actor, Permission.EDIT_THRESHOLDS, "rule.delete", str(rule_id)) as details,
            self.database.session() as session,
        ):
            details["name"] = delete_rule(session, rule_id)

    # --- users ----------------------------------------------------------------------------

    def create_user(
        self, actor: Actor, username: str, display_name: str, role: Role, password: str
    ) -> None:
        with (
            self._action(actor, Permission.MANAGE_USERS, "user.create", username) as details,
            self.database.session() as session,
        ):
            self.auth.add_user(session, username, display_name, role, password)
            details["role"] = role.value

    def update_user(self, actor: Actor, user_id: int, role: Role, is_active: bool) -> None:
        with (
            self._action(actor, Permission.MANAGE_USERS, "user.update", str(user_id)) as details,
            self.database.session() as session,
        ):
            user = self.auth.update_user(session, user_id, role, is_active)
            details |= {"username": user.username, "role": role.value, "active": is_active}

    def reset_password(self, actor: Actor, user_id: int, password: str) -> None:
        with (
            self._action(
                actor, Permission.MANAGE_USERS, "user.reset_password", str(user_id)
            ) as details,
            self.database.session() as session,
        ):
            details["username"] = self.auth.reset_password(session, user_id, password).username

    def end_sessions(self, actor: Actor, user_id: int) -> None:
        with (
            self._action(actor, Permission.MANAGE_USERS, "session.revoke", str(user_id)) as details,
            self.database.session() as session,
        ):
            details["username"] = self.auth.end_sessions_of(session, user_id)

    def audit_trail(
        self, actor: Actor, *, limit: int = 500, action: str = "", username: str = ""
    ) -> list[AuditLog]:
        if not actor.can(Permission.MANAGE_USERS):
            raise PermissionDeniedError("Only administrators can read the audit trail.")
        with self.database.reader() as session:
            return list_entries(session, limit=limit, action=action, username=username)

    # --- system ---------------------------------------------------------------------------

    def create_backup(self, actor: Actor) -> Path:
        with self._action(actor, Permission.MANAGE_SYSTEM, "system.backup") as details:
            path = backup_database(self.database, self.config.backup_dir)
            details |= {"file": path.name, "bytes": path.stat().st_size}
            return path

    def backups(self) -> list[Path]:
        return list_backups(self.config.backup_dir)

    def health(self) -> Health:
        try:
            with self.database.reader() as session:
                session.execute(text("SELECT 1"))
                job = session.scalar(
                    select(ImportJob)
                    .where(
                        ImportJob.kind == ImportKind.FILE, ImportJob.status != ImportStatus.FAILED
                    )
                    .options(joinedload(ImportJob.data_source))
                    .order_by(ImportJob.id.desc())
                    .limit(1)
                )
                sources = session.scalar(select(func.count()).select_from(DataSource)) or 0
            path = self.database.sqlite_path
            size = path.stat().st_size if path and path.is_file() else None
            return Health(
                True,
                "SQLite" if path else self.database.engine.dialect.name,
                size,
                current_revision(self.database),
                job,
                job.data_source.name if job else None,
                sources,
            )
        except Exception as error:
            logger.exception("Health check failed")
            return Health(False, type(error).__name__, None, None, None, None, 0)

    # --- OPC UA ---------------------------------------------------------------------------

    def _adapter(self) -> OpcUaAdapter:
        with self._opcua_lock:
            if self._opcua is None:
                self._opcua = OpcUaAdapter(self.settings(OpcUaSettings))
            return self._opcua

    def opcua_status(self) -> ConnectionStatus:
        return self._adapter().status()

    def test_opcua(self, actor: Actor) -> ConnectionStatus:
        adapter = self._adapter()
        with self._action(actor, Permission.MANAGE_SYSTEM, "opcua.test", adapter.settings.endpoint):
            return adapter.test_connection()

    def read_opcua(self, actor: Actor, source_name: str = "OPC UA") -> int:
        """Read the configured nodes once and store changes. Returns how many changed."""
        adapter = self._adapter()
        with self._action(
            actor, Permission.MANAGE_SYSTEM, "opcua.read", adapter.settings.endpoint
        ) as details:
            readings = adapter.read_nodes()
            with self.database.session() as session:
                source = session.scalar(select(DataSource).where(DataSource.name == source_name))
                if source is None:
                    source = DataSource(name=source_name, origin=DataOrigin.OPCUA)
                    session.add(source)
                    session.flush()
                elif source.origin is not DataOrigin.OPCUA:
                    raise InputError(f'"{source_name}" already holds other data.')
                events = session.scalars(
                    select(AlarmEvent)
                    .where(AlarmEvent.data_source_id == source.id)
                    .options(joinedload(AlarmEvent.definition))
                    .order_by(AlarmEvent.activated_at)
                )
                active = {event.definition.tag: event.state.is_active for event in events}
                records = readings_to_records(readings, active)
                if records:
                    job = ImportJob(
                        data_source_id=source.id,
                        kind=ImportKind.OPCUA,
                        status=ImportStatus.COMPLETED,
                        username=actor.username,
                        total_rows=len(records),
                        first_record_at=min(item.occurred_at for item in records),
                        last_record_at=max(item.occurred_at for item in records),
                        finished_at=utc_now(),
                    )
                    session.add(job)
                    session.flush()
                    summary = store_records(session, source, job, records)
                    job.accepted_records = summary.accepted
                    job.events_created = summary.events_created
                source_id = source.id
            details |= {"nodes": len(readings), "changes": len(records)}
            if records:
                self._intelligence.analyse(source_id, actor.username)
            return len(records)

    def close(self) -> None:
        if self.simulator.status().state.is_active:
            self.simulator.stop()
        self.database.dispose()
