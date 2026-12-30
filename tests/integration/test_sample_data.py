"""The sample files that ship with the project give the documented results."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.validate_scenarios import CASES, ROOT, Case, run_case

from otpulse.application import Application
from otpulse.config import AppConfig
from otpulse.correlation.params import CorrelationParams
from otpulse.security.permissions import LOCAL_OPERATOR


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.key)
def test_every_scenario_gives_the_expected_result(case: Case, tmp_path: Path) -> None:
    application = Application(AppConfig(home=tmp_path))
    try:
        outcome = run_case(application, case, tmp_path)
    finally:
        application.close()
    assert outcome.problems == []
    shipped = ROOT / "sample_data" / f"simulated_{case.key}.csv"
    assert shipped.read_bytes() == (tmp_path / shipped.name).read_bytes()


@pytest.mark.parametrize(
    ("key", "settings", "problem"),
    [
        (
            "normal",
            {"candidate_min_alarms": 2, "candidate_chance_weeks": 0},
            "2 candidates, but none is expected",
        ),
        ("pump_failure", {"candidate_min_alarms": 6}, "the incident has no candidate"),
        (
            "pump_failure",
            {"candidate_min_alarms": 2, "candidate_strength": 0.9},
            "the top-ranked candidate is P-101.SUCT LO, P-101.VIB HI, not the incident",
        ),
    ],
)
def test_the_validation_fails_when_the_ranking_is_wrong(
    key: str, settings: dict[str, float], problem: str, tmp_path: Path
) -> None:
    application = Application(AppConfig(home=tmp_path))
    try:
        application.save_settings(LOCAL_OPERATOR, CorrelationParams(**settings))
        case = next(item for item in CASES if item.key == key)
        assert run_case(application, case, tmp_path).problems == [problem]
    finally:
        application.close()


def test_floods_that_chattering_alone_caused_name_no_first_out(tmp_path: Path) -> None:
    """In SC-05 one flood holds nothing but T-301.LVL HI. The other has one late everyday alarm."""
    application = Application(AppConfig(home=tmp_path))
    try:
        run_case(application, next(item for item in CASES if item.key == "chattering"), tmp_path)
        found = application.snapshot(application.data_sources()[0].id).detections
        floods = found[found["algorithm"] == "ALARM_FLOOD"].sort_values("window_start")
        only, mixed = (application.detection(int(item)) for item in floods["id"])
    finally:
        application.close()
    assert (only[0].metrics["activations"], only[0].metrics["distinct_alarms"]) == (46, 1)
    assert "First-out: none" in only[0].explanation
    assert "First other alarm" not in only[0].explanation
    assert "First-out: none" in mixed[0].explanation
    assert "First other alarm: P-101.VIB HI, 10 min" in mixed[0].explanation
