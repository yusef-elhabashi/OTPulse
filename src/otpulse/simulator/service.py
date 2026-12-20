"""Run scenarios at once or live, at a controlled speed.

Every run writes to a new data source with the origin SIMULATED. Simulated records can
therefore never be added to imported ones, and every view of them carries that label.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from otpulse.alarms.store import store_records
from otpulse.db.base import utc_now
from otpulse.db.engine import Database
from otpulse.db.models import DataSource, ImportJob
from otpulse.domain.enums import DataOrigin, ImportKind, ImportStatus
from otpulse.domain.records import CanonicalRecord
from otpulse.errors import InputError, SimulationError
from otpulse.intelligence.service import IntelligenceService
from otpulse.simulator.scenarios import Scenario, get_scenario

logger = logging.getLogger(__name__)

MIN_SPEED, MAX_SPEED = 1.0, 3600.0
_ANALYSIS_INTERVAL = 3.0
"""Shortest real time between two analyses of a live run, in seconds."""


class RunState(StrEnum):
    IDLE = "IDLE"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"

    @property
    def is_active(self) -> bool:
        return self in (RunState.RUNNING, RunState.PAUSED)


@dataclass(frozen=True, slots=True)
class RunStatus:
    state: RunState = RunState.IDLE
    scenario: str = ""
    source_id: int | None = None
    seed: int = 0
    speed: float = 1.0
    progress: float = 0.0
    """Share of the scenario that has been played, 0 to 1."""
    plant_time: datetime | None = None
    records_written: int = 0
    records_total: int = 0
    error: str | None = None


class SimulatorService:
    def __init__(self, database: Database, tick_seconds: float = 1.0) -> None:
        self._database = database
        self._intelligence = IntelligenceService(database)
        self.tick_seconds = tick_seconds
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._run: _LiveRun | None = None

    # --- whole scenario at once -----------------------------------------------------------

    def run_instantly(
        self, scenario_key: str, seed: int, start: datetime | None = None, username: str = ""
    ) -> int:
        """Store a complete scenario, analyse it and return the new data source's id."""
        scenario = get_scenario(scenario_key)
        begin = start or _default_start(scenario)
        records = scenario.generate(_checked_seed(seed), begin)
        with self._database.session() as session:
            source, job = _open_run(session, scenario, seed, begin, username)
            _store(session, source, job, records)
            source.horizon = begin + timedelta(hours=scenario.hours)
            job.finished_at = utc_now()
            source_id = source.id
        self._intelligence.analyse(source_id, username or None)
        return source_id

    # --- live -----------------------------------------------------------------------------

    def start(
        self,
        scenario_key: str,
        seed: int,
        speed: float,
        start: datetime | None = None,
        username: str = "",
    ) -> int:
        """Begin a live run in the background and return its data source id."""
        scenario = get_scenario(scenario_key)
        with self._lock:
            if self.status().state.is_active:
                raise SimulationError("A simulation is already running. Stop it first.")
            run = self.prepare(scenario, seed, speed, start, username)
            self._run = run
            self._wake.clear()
            self._thread = threading.Thread(
                target=self._loop, args=(run,), name="otpulse-simulator", daemon=True
            )
            self._thread.start()
        return run.source_id

    def prepare(
        self, scenario: Scenario, seed: int, speed: float, start: datetime | None, username: str
    ) -> _LiveRun:
        begin = start or _default_start(scenario)
        records = scenario.generate(_checked_seed(seed), begin)
        with self._database.session() as session:
            source, job = _open_run(session, scenario, seed, begin, username)
            source.horizon = begin
            source_id, job_id = source.id, job.id
        return _LiveRun(
            database=self._database,
            analyse=lambda: self._intelligence.analyse(source_id, username or None),
            scenario=scenario,
            source_id=source_id,
            job_id=job_id,
            seed=seed,
            begin=begin,
            records=records,
            speed=_checked_speed(speed),
        )

    def pause(self) -> None:
        self._active_run(RunState.RUNNING, "There is no running simulation to pause.").set_state(
            RunState.PAUSED
        )

    def resume(self) -> None:
        self._active_run(RunState.PAUSED, "The simulation is not paused.").set_state(
            RunState.RUNNING
        )

    def set_speed(self, speed: float) -> None:
        with self._lock:
            if self._run is None or not self._run.status().state.is_active:
                raise SimulationError("No simulation is running.")
            self._run.set_speed(_checked_speed(speed))

    def stop(self) -> None:
        """End the run and keep what it has written so far."""
        with self._lock:
            if self._run is None or not self._run.status().state.is_active:
                raise SimulationError("No simulation is running.")
            self._run.set_state(RunState.STOPPED)
            self._wake.set()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=60)

    def status(self) -> RunStatus:
        with self._lock:
            return RunStatus() if self._run is None else self._run.status()

    def _active_run(self, expected: RunState, message: str) -> _LiveRun:
        with self._lock:
            if self._run is None or self._run.status().state is not expected:
                raise SimulationError(message)
            return self._run

    def _loop(self, run: _LiveRun) -> None:
        last = time.monotonic()
        try:
            while run.status().state.is_active:
                self._wake.wait(self.tick_seconds)
                now = time.monotonic()
                if run.status().state is RunState.RUNNING:
                    run.advance(now - last)
                last = now
            run.finish()
        except Exception:
            logger.exception("Simulation failed", extra={"data_source_id": run.source_id})
            run.fail("The simulation stopped because of an internal error. See the log.")


class _LiveRun:
    """Plays a scenario's records against a plant clock. Independent of threads and real time."""

    def __init__(
        self,
        *,
        database: Database,
        analyse: Callable[[], object],
        scenario: Scenario,
        source_id: int,
        job_id: int,
        seed: int,
        begin: datetime,
        records: list[CanonicalRecord],
        speed: float,
    ) -> None:
        self.source_id = source_id
        self._database = database
        self._analyse = analyse
        self._job_id = job_id
        self._begin = begin
        self._end = begin + timedelta(hours=scenario.hours)
        self._records = records
        self._clock = begin
        self._written = 0
        self._unanalysed = False
        self._since_analysis = _ANALYSIS_INTERVAL
        self._lock = threading.Lock()
        self._status = RunStatus(
            state=RunState.RUNNING,
            scenario=scenario.name,
            source_id=source_id,
            seed=seed,
            speed=speed,
            plant_time=begin,
            records_total=len(records),
        )

    def status(self) -> RunStatus:
        with self._lock:
            return self._status

    def set_state(self, state: RunState) -> None:
        self._update(state=state)

    def set_speed(self, speed: float) -> None:
        self._update(speed=speed)

    def _update(self, **changes: object) -> None:
        with self._lock:
            self._status = replace(self._status, **changes)  # type: ignore[arg-type]

    def advance(self, real_seconds: float) -> None:
        """Move the plant clock on and store the records that became due."""
        speed = self.status().speed
        self._clock = min(self._clock + timedelta(seconds=real_seconds * speed), self._end)
        due = self._written
        while due < len(self._records) and self._records[due].occurred_at <= self._clock:
            due += 1
        batch = self._records[self._written : due]
        with self._database.session() as session:
            source = session.get_one(DataSource, self.source_id)
            if batch:
                _store(session, source, session.get_one(ImportJob, self._job_id), batch)
                self._unanalysed = True
            source.horizon = self._clock
        self._written = due
        total = (self._end - self._begin).total_seconds()
        self._update(
            plant_time=self._clock,
            records_written=due,
            progress=(self._clock - self._begin).total_seconds() / total,
        )
        self._since_analysis += real_seconds
        if self._unanalysed and self._since_analysis >= _ANALYSIS_INTERVAL:
            self._run_analysis()
        if self._clock >= self._end and self.status().state is RunState.RUNNING:
            self.set_state(RunState.COMPLETED)

    def finish(self) -> None:
        """Close the import job and analyse everything that was written."""
        self._run_analysis()
        with self._database.session() as session:
            session.get_one(ImportJob, self._job_id).finished_at = utc_now()

    def fail(self, message: str) -> None:
        self._update(state=RunState.FAILED, error=message)

    def _run_analysis(self) -> None:
        self._analyse()
        self._unanalysed = False
        self._since_analysis = 0.0


def _default_start(scenario: Scenario) -> datetime:
    """Place the scenario so that it ends now, which keeps its timestamps out of the future."""
    return utc_now().replace(microsecond=0) - timedelta(hours=scenario.hours)


def _checked_seed(seed: int) -> int:
    if not 0 <= seed < 2**31:
        raise InputError("The seed must be between 0 and 2,147,483,647.")
    return seed


def _checked_speed(speed: float) -> float:
    if not MIN_SPEED <= speed <= MAX_SPEED:
        raise InputError(f"The speed must be between {MIN_SPEED:g} and {MAX_SPEED:g}.")
    return speed


def _open_run(
    session: Session, scenario: Scenario, seed: int, begin: datetime, username: str
) -> tuple[DataSource, ImportJob]:
    number = session.scalar(
        select(func.count()).select_from(DataSource).where(
            DataSource.origin == DataOrigin.SIMULATED
        )
    )  # fmt: skip
    number = (number or 0) + 1
    name = f"Simulation {number}: {scenario.name}"
    while session.scalar(select(DataSource.id).where(DataSource.name == name)) is not None:
        number += 1
        name = f"Simulation {number}: {scenario.name}"
    source = DataSource(
        name=name,
        origin=DataOrigin.SIMULATED,
        description=scenario.description,
        details={"scenario": scenario.name, "seed": seed, "plant_start": begin.isoformat()},
    )
    session.add(source)
    session.flush()
    job = ImportJob(
        data_source_id=source.id,
        kind=ImportKind.SIMULATION,
        status=ImportStatus.COMPLETED,
        username=username or None,
        options={"scenario": scenario.key, "seed": seed},
    )
    session.add(job)
    session.flush()
    return source, job


def _store(
    session: Session, source: DataSource, job: ImportJob, records: list[CanonicalRecord]
) -> None:
    if not records:
        return
    summary = store_records(session, source, job, records)
    job.total_rows += len(records)
    job.accepted_records += summary.accepted
    job.events_created += summary.events_created
    job.first_record_at = job.first_record_at or records[0].occurred_at
    job.last_record_at = records[-1].occurred_at
