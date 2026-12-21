"""Run every simulated scenario through the import, and compare the findings with what is expected.

    .venv\\Scripts\\python.exe scripts\\validate_scenarios.py

Writes the sample logs to ``sample_data`` and the results to ``docs/SCENARIO_RESULTS.md``. The
database is temporary. The exit code is 1 when a scenario does not give the expected result.
"""

from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from otpulse import cli
from otpulse.application import Application
from otpulse.config import AppConfig
from otpulse.domain.enums import CorrelationMethod, DetectionAlgorithm
from otpulse.domain.references import correlation_ref, detection_ref
from otpulse.ingestion.normalizer import ImportOptions
from otpulse.security.permissions import LOCAL_OPERATOR
from otpulse.simulator.scenarios import SCENARIOS

ROOT = Path(__file__).resolve().parent.parent
SEED = 42
START = "2026-01-05T00:00:00"


@dataclass(frozen=True)
class Case:
    number: str
    key: str
    equipment: str
    before: str
    candidate: str = ""
    """The alarm that should come first in a potential root cause candidate."""
    group: str = ""
    """The alarm that should come first in a group of related alarms, without being a candidate."""
    quiet: bool = False
    """Nothing may be detected."""


CASES = (
    Case("SC-01", "normal", "Whole plant", "All equipment healthy, 2.5 unrelated alarms per hour",
         quiet=True),
    Case("SC-02", "pump_failure", "P-101, M-101, FT-101",
         "Intake pump A running with poor suction; four earlier warnings before the trip",
         candidate="P-101.SUCT LO"),
    Case("SC-03", "motor_overload", "M-401, P-401, PT-401",
         "Distribution pump A running; its motor current begins to rise",
         group="M-401.CURR HI"),
    Case("SC-04", "alarm_flood", "Equipment in all four areas",
         "Normal operation until a power dip after 4 hours"),
    Case("SC-05", "chattering", "T-301", "Clear water tank A level hovering at its high limit"),
    Case("SC-06", "high_temperature", "V-201, TT-201", "Cooling water valve sticks",
         candidate="V-201.POS DEV"),
    Case("SC-07", "low_flow", "V-101, FT-101, P-101", "Intake valve drifts closed three times",
         candidate="V-101.POS DEV"),
    Case("SC-08", "standing", "P-402, V-301",
         "Seal leak never cleared; valve deviation lasting 26 hours"),
    Case("SC-09", "related_events", "P-101, T-201, PT-201, M-401",
         "Pump failure spreads to the treatment area; motor overload two hours later",
         candidate="P-101.SUCT LO"),
    Case("SC-10", "plant_week", "Whole plant", "Seven days that contain every situation above"),
)  # fmt: skip


@dataclass
class Outcome:
    case: Case
    records: int
    events: int
    counts: dict[DetectionAlgorithm, int]
    examples: list[str]
    candidates: list[str]
    correlations: int
    problems: list[str] = field(default_factory=list)


def run_case(application: Application, case: Case, folder: Path) -> Outcome:
    scenario = SCENARIOS[case.key]
    path = folder / f"simulated_{case.key}.csv"
    cli.main(["sample", case.key, str(path), "--seed", str(SEED), "--start", START])
    draft = application.read_file(LOCAL_OPERATOR, path.read_bytes(), path.name)
    job = application.import_file(
        LOCAL_OPERATOR,
        draft,
        draft.suggested_mapping,
        ImportOptions(timezone="UTC"),
        f"Simulated sample: {scenario.name}",
    )
    snapshot = application.snapshot(job.data_source_id)
    found, linked = snapshot.detections, snapshot.correlations
    counts = {
        item: int((found["algorithm"] == item.value).sum())
        for item in DetectionAlgorithm
        if (found["algorithm"] == item.value).any()
    }
    examples = []
    for algorithm in counts:
        row = found[found["algorithm"] == algorithm.value].iloc[0]
        result, evidence = application.detection(int(row["id"]))
        examples.append(
            f"{detection_ref(result.id)} {algorithm.label}, {result.subject}: "
            f"{result.explanation} ({len(evidence)} evidence events)"
        )
    chosen = linked[linked["method"] == CorrelationMethod.CAUSAL_CANDIDATE.value]
    candidates = [
        f"{correlation_ref(row.id)} {row.title} (strength {row.strength:.2f})"
        for row in chosen.itertuples()
    ]
    outcome = Outcome(
        case,
        job.accepted_records,
        len(snapshot.events),
        counts,
        examples,
        candidates,
        len(linked),
    )
    missing = scenario.triggers - counts.keys()
    if missing:
        outcome.problems.append("missing: " + ", ".join(sorted(item.label for item in missing)))
    if case.quiet and counts:
        outcome.problems.append("something was detected in normal operation")
    if case.candidate and not any(str(t).startswith(case.candidate) for t in chosen["title"]):
        outcome.problems.append(f"{case.candidate} is not the first alarm of any candidate")
    if case.group and not any(f"first {case.group}" in str(title) for title in linked["title"]):
        outcome.problems.append(f"{case.group} is not the first alarm of any related group")
    if job.rejected_rows:
        outcome.problems.append(f"{job.rejected_rows} rows rejected")
    evidence_missing = [item for item in examples if "(0 evidence" in item]
    if evidence_missing:
        outcome.problems.append("a detection has no evidence")
    return outcome


def expected(case: Case) -> str:
    if case.quiet:
        return "No detection"
    parts = sorted(item.label for item in SCENARIOS[case.key].triggers)
    if case.candidate:
        parts.append(f"potential root cause candidate {case.candidate}")
    if case.group:
        parts.append(f"related alarms with {case.group} first")
    return ", ".join(parts)


def actual(outcome: Outcome) -> str:
    parts = [f"{item.label} ({count})" for item, count in outcome.counts.items()]
    return ", ".join(parts) or "No detection"


def document(outcomes: list[Outcome]) -> str:
    lines = [
        "# Scenario results",
        "",
        "**All data on this page is simulated.** It comes from the OTPulse plant simulator and "
        "does not describe real incidents. The plant is a fictional water treatment works with "
        "pump stations, motors, tanks, valves and flow, temperature and pressure sensors.",
        "",
        f"Generated by `scripts/validate_scenarios.py` with seed {SEED}, plant start {START} UTC "
        "and default thresholds. Each scenario is written to a CSV file, imported like a customer "
        "log and analysed. The result is PASS when every expected finding is present, each "
        "finding has evidence, no row was rejected and normal operation stays silent. Further "
        "findings can appear, because a scenario also contains everyday alarms.",
        "",
        "Correlations name a *potential root cause candidate*: where to start looking, not a "
        "confirmed cause. A candidate is named only from strength 0.5. In SC-03 the six alarms are "
        "linked, with the motor current alarm first, but at strength 0.44: the sequence happened "
        "once, so OTPulse withholds a candidate.",
        "",
        "| ID | Scenario | Records | Alarm events | Expected | Detected | Correlations | Result |",
        "|---|---|---:|---:|---|---|---:|---|",
    ]
    for item in outcomes:
        lines.append(
            f"| {item.case.number} | {SCENARIOS[item.case.key].name} | {item.records:,} "
            f"| {item.events:,} | {expected(item.case)} | {actual(item)} | {item.correlations} "
            f"| {'FAIL' if item.problems else 'PASS'} |"
        )
    for item in outcomes:
        scenario = SCENARIOS[item.case.key]
        lines += [
            "",
            f"## {item.case.number} {scenario.name}",
            "",
            f"- **File:** `sample_data/simulated_{item.case.key}.csv`",
            f"- **Equipment involved:** {item.case.equipment}",
            f"- **Initial conditions:** {item.case.before}",
            f"- **Generated events:** {scenario.description} {scenario.hours:g} hours of plant "
            f"time, {item.records:,} records, {item.events:,} alarm events.",
            f"- **Expected:** {expected(item.case)}",
            f"- **Detected:** {actual(item)}",
        ]
        if item.examples:
            lines.append("- **Evidence, one example per type:**")
            lines += [f"  - {text}" for text in item.examples]
        if item.candidates:
            shown = item.candidates[:3]
            more = f" and {len(item.candidates) - 3} more" if len(item.candidates) > 3 else ""
            lines.append(f"- **Potential root cause candidates:** {'; '.join(shown)}{more}")
        problems = "; ".join(item.problems)
        lines.append(f"- **Result:** {'FAIL: ' + problems if problems else 'PASS'}")
    return "\n".join(lines) + "\n"


def main() -> int:
    samples = ROOT / "sample_data"
    samples.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        application = Application(AppConfig(home=Path(folder)))
        try:
            outcomes = [run_case(application, case, samples) for case in CASES]
        finally:
            application.close()
    target = ROOT / "docs" / "SCENARIO_RESULTS.md"
    target.parent.mkdir(exist_ok=True)
    target.write_text(document(outcomes), encoding="utf-8", newline="\n")
    for item in outcomes:
        verdict = "FAIL " + "; ".join(item.problems) if item.problems else "PASS"
        print(f"{item.case.number} {item.case.key}: {actual(item)} -> {verdict}")
    return int(any(item.problems for item in outcomes))


if __name__ == "__main__":
    sys.exit(main())
