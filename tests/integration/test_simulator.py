"""Scenarios are reproducible, trigger what they claim, and run live under control."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from otpulse.db import models
from otpulse.db.engine import Database
from otpulse.detection.engine import run_detectors
from otpulse.detection.params import DetectionParams
from otpulse.domain.enums import CorrelationMethod, DataOrigin, DetectionAlgorithm
from otpulse.errors import InputError, SimulationError
from otpulse.intelligence.events import load_event_views
from otpulse.intelligence.rules import add_default_rules
from otpulse.simulator.scenarios import SCENARIOS
from otpulse.simulator.service import RunState, SimulatorService

START = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
NUISANCE = {
    DetectionAlgorithm.ALARM_FLOOD,
    DetectionAlgorithm.CHATTERING,
    DetectionAlgorithm.STANDING,
    DetectionAlgorithm.REPEATED,
    DetectionAlgorithm.BURST,
}


@pytest.fixture
def simulator(database: Database) -> SimulatorService:
    with database.session() as session:
        add_default_rules(session)
        add_default_rules(session)  # a second call must not add them twice
    return SimulatorService(database, tick_seconds=0.05)


def algorithms(database: Database, source_id: int) -> set[DetectionAlgorithm]:
    with database.reader() as session:
        return set(
            session.scalars(
                select(models.DetectionResult.algorithm).where(
                    models.DetectionResult.data_source_id == source_id
                )
            )
        )


@pytest.mark.parametrize("key", list(SCENARIOS))
def test_same_seed_gives_the_same_stream(key: str) -> None:
    scenario = SCENARIOS[key]
    first = scenario.generate(7, START)
    assert first == scenario.generate(7, START)
    assert first != scenario.generate(8, START)
    assert [r.occurred_at for r in first] == sorted(r.occurred_at for r in first)
    assert len({r.fingerprint() for r in first}) == len(first)


def test_streams_carry_realistic_fields() -> None:
    records = SCENARIOS["plant_week"].generate(1, START)
    assert len({record.equipment for record in records}) >= 15
    assert len({record.area for record in records}) == 4
    assert {record.action.value for record in records} == {"ACTIVATE", "ACKNOWLEDGE", "CLEAR"}
    assert {record.priority.value for record in records} == {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
    motor = next(record for record in records if record.equipment == "M-101")
    assert (motor.parent_equipment, motor.unit) == ("P-101", "A") or motor.unit == "°C"


@pytest.mark.parametrize("seed", [1, 42, 2026])
@pytest.mark.parametrize("key", list(SCENARIOS))
def test_every_scenario_triggers_what_it_claims(
    simulator: SimulatorService, database: Database, key: str, seed: int
) -> None:
    source_id = simulator.run_instantly(key, seed, START)
    found = algorithms(database, source_id)
    assert found >= SCENARIOS[key].triggers
    if key == "normal":
        assert not found & NUISANCE


def test_normal_operation_stays_quiet_for_many_seeds(database: Database) -> None:
    simulator = SimulatorService(database)
    for seed in range(100, 112):
        source_id = simulator.run_instantly("normal", seed, START)
        with database.reader() as session:
            events = load_event_views(session, source_id)
            horizon = session.get_one(models.DataSource, source_id).horizon
        findings = run_detectors(events, horizon, DetectionParams(), [])
        assert findings == [], f"seed {seed}"


def candidates(database: Database, source_id: int) -> list[models.EventCorrelation]:
    """Best first."""
    with database.reader() as session:
        found = session.scalars(
            select(models.EventCorrelation).where(
                models.EventCorrelation.data_source_id == source_id,
                models.EventCorrelation.method == CorrelationMethod.CAUSAL_CANDIDATE,
            )
        ).all()
    return sorted(found, key=lambda item: item.metrics["rank"])


@pytest.mark.parametrize("seed", [1, 42, 2026])
@pytest.mark.parametrize("key", ["pump_failure", "related_events", "plant_week"])
def test_the_pump_trip_is_the_top_ranked_candidate(
    simulator: SimulatorService, database: Database, key: str, seed: int
) -> None:
    best = candidates(database, simulator.run_instantly(key, seed, START))[0]
    assert best.title.startswith("P-101.SUCT LO")
    with database.reader() as session:
        alarms = {
            (row.tag, row.condition)
            for row in session.execute(
                select(models.AlarmDefinition.tag, models.AlarmDefinition.condition)
                .join(models.AlarmEvent)
                .join(models.EventCorrelationMember)
                .where(models.EventCorrelationMember.correlation_id == best.id)
            )
        }
    assert ("P-101.RUN", "TRIP") in alarms


@pytest.mark.parametrize("seed", [1, 42, 2026])
@pytest.mark.parametrize("key", ["normal", "alarm_flood", "chattering", "standing"])
def test_no_candidate_is_named_without_an_incident(
    simulator: SimulatorService, database: Database, key: str, seed: int
) -> None:
    assert candidates(database, simulator.run_instantly(key, seed, START)) == []


def test_pump_failure_contains_the_recurring_warning(
    simulator: SimulatorService, database: Database
) -> None:
    source_id = simulator.run_instantly("pump_failure", 42, START)
    with database.reader() as session:
        found = session.scalars(
            select(models.EventCorrelation).where(
                models.EventCorrelation.data_source_id == source_id
            )
        ).all()
    sequences = [c for c in found if c.method is CorrelationMethod.SEQUENCE]
    assert any(c.metrics["sequence"][:2] == ["P-101.SUCT LO", "P-101.VIB HI"] for c in sequences)


def test_simulated_data_is_always_labelled(simulator: SimulatorService, database: Database) -> None:
    first = simulator.run_instantly("low_flow", 1, START)
    second = simulator.run_instantly("low_flow", 1, START)
    assert first != second, "runs never mix"
    with database.reader() as session:
        for source in session.scalars(select(models.DataSource)):
            assert source.origin is DataOrigin.SIMULATED
            assert source.details["seed"] == 1


def test_plant_clock_follows_the_speed(simulator: SimulatorService) -> None:
    run = simulator.prepare(SCENARIOS["normal"], 5, 60, START, "")
    run.advance(60)  # one real minute is one plant hour
    status = run.status()
    assert (status.plant_time - START).total_seconds() == 3600
    assert status.progress == pytest.approx(1 / 24)
    run.set_speed(600)
    run.advance(6)
    assert (run.status().plant_time - START).total_seconds() == 7200


def test_live_and_instant_runs_store_the_same_events(
    simulator: SimulatorService, database: Database
) -> None:
    instant = simulator.run_instantly("pump_failure", 3, START)
    run = simulator.prepare(SCENARIOS["pump_failure"], 3, 600, START, "")
    while run.status().state is RunState.RUNNING:
        run.advance(2.5)
    run.finish()

    def stored(source_id: int) -> list:
        with database.reader() as session:
            return [
                (e.alarm, e.state, e.activated_at, e.acknowledged_at, e.cleared_at)
                for e in load_event_views(session, source_id)
            ]

    assert stored(run.source_id) == stored(instant)
    assert algorithms(database, run.source_id) == algorithms(database, instant)


def test_start_pause_resume_and_stop(simulator: SimulatorService, database: Database) -> None:
    def wait_until(condition, seconds: float = 20) -> None:
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, simulator.status()
            time.sleep(0.02)

    assert simulator.status().state is RunState.IDLE
    simulator.start("plant_week", 1, 3600, START)
    with pytest.raises(SimulationError, match="already running"):
        simulator.start("normal", 1, 60, START)
    wait_until(lambda: simulator.status().records_written > 5)

    simulator.pause()
    time.sleep(0.3)  # let a step that was already under way finish
    frozen = simulator.status()
    time.sleep(0.4)
    assert simulator.status() == frozen, "nothing moves while paused"
    with pytest.raises(SimulationError):
        simulator.pause()

    simulator.resume()
    wait_until(lambda: simulator.status().records_written > frozen.records_written)
    simulator.stop()
    final = simulator.status()
    assert final.state is RunState.STOPPED
    assert 0 < final.records_written < final.records_total
    with database.reader() as session:
        stored = session.scalar(select(func.count()).select_from(models.AlarmStateTransition))
    assert stored == final.records_written
    with pytest.raises(SimulationError):
        simulator.stop()


@pytest.mark.parametrize(("seed", "speed"), [(-1, 60), (1, 0), (1, 10_000)])
def test_unusable_parameters_are_refused(
    simulator: SimulatorService, seed: int, speed: float
) -> None:
    with pytest.raises(InputError):
        simulator.start("normal", seed, speed)
    with pytest.raises(InputError, match="no scenario"):
        simulator.run_instantly("volcano", 1)
