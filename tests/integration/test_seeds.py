"""Seeds that once gave a wrong candidate. scripts/validate_seeds.py checks hundreds more."""

from __future__ import annotations

import pytest
from scripts.validate_seeds import START, check, events_of, scenario_of

from otpulse.correlation.params import CorrelationParams
from otpulse.db.engine import Database
from otpulse.intelligence.events import load_event_views
from otpulse.simulator.service import SimulatorService

FALSE_CANDIDATES = {
    "alarm_flood": (48, 86, 107, 127, 191),
    "high_temperature": (86, 93),
    "normal@5": (24,),
    "normal@10": (37, 55, 58, 66, 69, 100, 107, 108, 143, 162, 183, 197),
}
WRONG_LEADER = {"pump_failure": (190, 191), "plant_week": (68, 78, 103)}
WRONG_RANK = {"plant_week": (33,)}


def cases(*groups: dict[str, tuple[int, ...]]) -> list[tuple[str, int]]:
    return [(key, seed) for group in groups for key, seeds in group.items() for seed in seeds]


@pytest.mark.parametrize(("key", "seed"), cases(FALSE_CANDIDATES, WRONG_LEADER, WRONG_RANK))
def test_a_seed_that_once_failed(key: str, seed: int) -> None:
    assert check(key, seed).problem == ""


@pytest.mark.parametrize(("key", "seed"), cases(FALSE_CANDIDATES))
def test_without_the_check_for_coincidence_they_fail_again(key: str, seed: int) -> None:
    unguarded = CorrelationParams(candidate_chance_weeks=0)
    assert check(key, seed, unguarded).problem == "false candidate"


@pytest.mark.parametrize("key", ["normal", "pump_failure", "alarm_flood", "low_flow", "normal@10"])
def test_more_seeds(key: str) -> None:
    wrong = {seed: check(key, seed).problem for seed in range(1, 26)}
    assert not any(wrong.values()), wrong


@pytest.mark.parametrize("key", ["pump_failure", "alarm_flood", "maintenance"])
def test_the_script_sees_the_same_events_as_an_import(database: Database, key: str) -> None:
    source_id = SimulatorService(database).run_instantly(key, 7, START)
    with database.reader() as session:
        stored = load_event_views(session, source_id)
    rebuilt = events_of(scenario_of(key).generate(7, START))

    def facts(events: list) -> list:
        return sorted(
            (e.activated_at, e.alarm, e.equipment, e.area, e.cleared_at, e.state, e.inhibits)
            for e in events
        )

    assert facts(stored) == facts(rebuilt)
