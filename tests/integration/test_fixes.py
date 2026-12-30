"""Each fix to floods, standing alarms, grouping and candidates, on imported simulated logs.

The unit tests check the algorithms with a few events. These check the same rules on the logs in
which the defects were found, from the file to the stored finding.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from scripts import validate_scenarios
from scripts.compare_baseline import BASELINE, measure
from scripts.validate_scenarios import CASES, Case, Outcome, run_case

from otpulse.analytics.snapshot import Snapshot
from otpulse.application import Application
from otpulse.config import AppConfig
from otpulse.correlation import engine
from otpulse.correlation.params import CorrelationParams
from otpulse.db import models
from otpulse.db.engine import Database
from otpulse.db.models import DetectionEvidence, DetectionResult
from otpulse.domain.enums import CorrelationMethod, DetectionAlgorithm
from otpulse.domain.events import EventView
from otpulse.ingestion.normalizer import ImportOptions
from otpulse.intelligence.events import load_event_views
from otpulse.security.permissions import LOCAL_OPERATOR
from otpulse.simulator.service import SimulatorService
from tests.factories import at

OLD_RULES = CorrelationParams(candidate_min_alarms=2, candidate_chance_weeks=0)
"""Two alarms are enough for a candidate, and it may be a coincidence."""
GROUPED = [item.value for item in validate_scenarios.GROUPS]


@pytest.fixture
def application(tmp_path: Path) -> Iterator[Application]:
    instance = Application(AppConfig(home=tmp_path / "home"))
    yield instance
    instance.close()


def case_of(key: str) -> Case:
    return next(item for item in CASES if item.key == key)


def imported(application: Application, key: str, folder: Path) -> Snapshot:
    run_case(application, case_of(key), folder)
    return application.snapshot(application.data_sources()[0].id)


# --- flood first-out ----------------------------------------------------------------------


def flood_at(
    application: Application, snapshot: Snapshot, start: str
) -> tuple[DetectionResult, list[DetectionEvidence]]:
    found = snapshot.detections
    floods = found[found["algorithm"] == DetectionAlgorithm.ALARM_FLOOD.value]
    (flood_id,) = floods[floods["window_start"].dt.strftime("%Y-%m-%d %H:%M") == start]["id"]
    return application.detection(int(flood_id))


def test_a_flood_of_chattering_names_the_first_other_alarm(
    application: Application, tmp_path: Path
) -> None:
    """SC-10 on 7 January: V-301.POS DEV came after 27 s, before the threshold was reached."""
    snapshot = imported(application, "plant_week", tmp_path)
    flood, evidence = flood_at(application, snapshot, "2026-01-07 02:24")
    assert flood.metrics["top_alarms"][0] == {"alarm": "T-301.LVL HI", "activations": 54}
    assert flood.metrics["activations"] == len(evidence) == 56

    alarms = snapshot.events.set_index("event_id")["alarm"]
    in_order = sorted(evidence, key=lambda item: item.occurred_at)
    genuine = [item for item in in_order if alarms[item.event_id] != "T-301.LVL HI"]
    assert alarms[in_order[0].event_id] == "T-301.LVL HI", "the chattering alarm came first"
    assert flood.metrics["first_out"] == "V-301.POS DEV" == alarms[genuine[0].event_id]
    assert genuine[0].occurred_at <= flood.triggered_at
    assert evidence[0].event_id == genuine[0].event_id, "it leads the evidence"
    assert flood.metrics["distinct_alarms"] == 3
    assert flood.metrics["activations_without_chattering"] == 2 == len(genuine)
    assert "First-out: V-301.POS DEV" in flood.explanation


@pytest.mark.parametrize(
    ("key", "start", "noise", "other", "seconds"),
    [
        ("chattering", "2026-01-05 05:00", "T-301.LVL HI", "P-101.VIB HI", 602),
        ("plant_week", "2026-01-10 09:36", "PT-401.PV LO", "V-201.TRAVEL TMO", 750),
    ],
    ids=["SC-05", "SC-10 on 10 January"],
)
def test_an_everyday_alarm_at_the_end_of_a_flood_is_not_its_first_out(
    application: Application,
    tmp_path: Path,
    key: str,
    start: str,
    noise: str,
    other: str,
    seconds: int,
) -> None:
    snapshot = imported(application, key, tmp_path)
    flood, evidence = flood_at(application, snapshot, start)
    assert flood.metrics["first_out"] is None
    assert flood.metrics["first_other_alarm"] == other
    assert flood.metrics["first_other_seconds"] == pytest.approx(seconds, abs=1)
    assert flood.metrics["distinct_alarms"] == 2
    assert flood.metrics["activations_without_chattering"] == 1
    assert f"First other alarm: {other}" in flood.explanation
    alarms = snapshot.events.set_index("event_id")["alarm"]
    assert alarms[evidence[0].event_id] == noise, "the evidence stays in time order"


# --- standing alarms ----------------------------------------------------------------------


@pytest.mark.parametrize("hours", [25, 24 * 200])
@pytest.mark.parametrize(
    ("column", "value", "expected"),
    [
        ("Suppressed", "Yes", "MAINTENANCE"),
        ("Under maintenance", "Yes", "MAINTENANCE"),
        ("Suppressed", "No", "OPERATIONAL"),
        ("Suppressed", "", "UNKNOWN"),
        ("Remark", "Yes", "UNKNOWN"),
    ],
    ids=["suppressed", "maintenance", "not suppressed", "empty", "no such column"],
)
def test_the_log_column_classifies_a_standing_alarm_and_its_duration_does_not(
    application: Application, column: str, value: str, expected: str, hours: int
) -> None:
    text = (
        f"Timestamp,Tag,Equipment,Area,Priority,State,{column}\n"
        f"{at(0):%Y-%m-%d %H:%M:%S},P-402.SEAL,P-402,Distribution,Low,ACTIVE,{value}\n"
        f"{at(hours * 3600):%Y-%m-%d %H:%M:%S},P-402.SEAL,P-402,Distribution,Low,CLEAR,{value}\n"
    )
    draft = application.read_file(LOCAL_OPERATOR, text.encode(), "log.csv")
    job = application.import_file(
        LOCAL_OPERATOR, draft, draft.suggested_mapping, ImportOptions(timezone="UTC"), "Log"
    )
    (row,) = application.snapshot(job.data_source_id).detections.itertuples()
    assert row.algorithm == DetectionAlgorithm.STANDING.value
    assert row.metrics["active_hours"] == hours
    assert row.metrics["classification"] == expected


# --- candidates ---------------------------------------------------------------------------


def test_calm_days_name_no_candidate(database: Database) -> None:
    """Two everyday alarms on one pump are common."""
    simulator, pairs = SimulatorService(database), 0
    for seed in range(100, 112):
        source_id = simulator.run_instantly("normal", seed, at(0))
        with database.reader() as session:
            events = load_event_views(session, source_id)
            horizon = session.get_one(models.DataSource, source_id).horizon
        assert named(events, horizon, CorrelationParams()) == 0, f"seed {seed}"
        pairs += named(events, horizon, OLD_RULES)
    assert pairs > 0


def named(events: list[EventView], horizon: datetime, params: CorrelationParams) -> int:
    found = engine.correlate(events, horizon, params)
    return sum(item.method is CorrelationMethod.CAUSAL_CANDIDATE for item in found)


# --- groups -------------------------------------------------------------------------------


@pytest.mark.parametrize("key", ["alarm_flood", "plant_week"])
def test_groups_are_capped_stay_in_one_area_and_say_their_method(
    application: Application, tmp_path: Path, key: str
) -> None:
    """Before the fix, time groups joined all four areas and held up to 26 alarms."""
    snapshot = imported(application, key, tmp_path)
    linked = snapshot.correlations
    areas = snapshot.events.set_index("event_id")["area"]
    assert set(linked["method"]) >= {"EQUIPMENT", "AREA", "TIME"}
    for row in linked[linked["method"].isin(GROUPED)].itertuples():
        _, members = application.correlation(int(row.id))
        assert row.metrics["grouped_by"] == row.method.lower()
        assert f"Grouped by {row.method.lower()}." in row.explanation
        assert len(members) <= CorrelationParams().max_group_size
        assert areas[[item.event_id for item in members]].nunique() == 1


def test_the_two_strengths_of_the_motor_overload_belong_to_their_groups(
    application: Application, tmp_path: Path
) -> None:
    """The report once gave the strength of the equipment group to the area group."""
    outcome = run_case(application, case_of("motor_overload"), tmp_path)
    assert outcome.groups[CorrelationMethod.EQUIPMENT] == (5, 0.443)
    assert outcome.groups[CorrelationMethod.AREA] == (6, 0.379)


# --- the comparison with the state before the fixes ---------------------------------------


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.key)
def test_the_fixes_changed_no_detection(case: Case, tmp_path: Path) -> None:
    before = json.loads(BASELINE.read_text(encoding="utf-8"))["scenarios"].get(case.number)
    if before is None:
        assert case.key == "maintenance", "the only scenario that the fixes added"
        return
    after = measure(case, tmp_path)
    assert after["findings"] == before["findings"]
    assert after["detections_by_type"] == before["detections_by_type"]


# --- the validation script ----------------------------------------------------------------


def run_script(monkeypatch: pytest.MonkeyPatch, folder: Path, *keys: str) -> tuple[int, str]:
    """Run the whole script on some scenarios, writing to ``folder`` instead of the project."""
    monkeypatch.setattr(validate_scenarios, "ROOT", folder)
    monkeypatch.setattr(validate_scenarios, "CASES", [case_of(key) for key in keys])
    code = validate_scenarios.main()
    return code, (folder / "docs" / "SCENARIO_RESULTS.md").read_text(encoding="utf-8")


@pytest.fixture
def pairs_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the script with the old rules for candidates."""

    def with_pairs(application: Application, case: Case, folder: Path) -> Outcome:
        application.save_settings(LOCAL_OPERATOR, OLD_RULES)
        return run_case(application, case, folder)

    monkeypatch.setattr(validate_scenarios, "run_case", with_pairs)


def test_the_script_passes_with_the_current_rules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    code, text = run_script(monkeypatch, tmp_path, "pump_failure", "motor_overload", "normal")
    assert code == 0
    assert "FAIL" not in text


@pytest.mark.usefixtures("pairs_allowed")
def test_the_script_fails_when_the_incident_is_not_ranked_first(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The old order: by strength alone, so that pairs of early warnings come first."""
    by_strength = property(lambda item: (-item.measure.strength, item.alarms[0].activated_at))
    monkeypatch.setattr(engine._Suspect, "order", by_strength)
    code, text = run_script(monkeypatch, tmp_path, "pump_failure", "motor_overload")
    assert code == 1
    problem = "the top-ranked candidate is P-101.SUCT LO, P-101.VIB HI, not the incident"
    assert f"- **Result:** FAIL: {problem}" in text


@pytest.mark.usefixtures("pairs_allowed")
def test_the_script_fails_when_a_candidate_appears_where_none_is_expected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    code, text = run_script(monkeypatch, tmp_path, "pump_failure", "motor_overload", "normal")
    assert code == 1
    assert text.count("- **Result:** FAIL") == 1, "the incident of SC-02 is still ranked first"
    assert "- **Result:** FAIL: 2 candidates, but none is expected" in text
