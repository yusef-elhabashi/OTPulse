"""The sample files that ship with the project give the documented results."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.validate_scenarios import CASES, ROOT, Case, run_case

from otpulse.application import Application
from otpulse.config import AppConfig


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
