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

import pandas as pd

from otpulse import cli
from otpulse.application import Application
from otpulse.config import AppConfig
from otpulse.correlation.params import CorrelationParams
from otpulse.domain.enums import CorrelationMethod, DetectionAlgorithm, StandingClass
from otpulse.domain.references import correlation_ref, detection_ref
from otpulse.ingestion.normalizer import ImportOptions
from otpulse.security.permissions import LOCAL_OPERATOR
from otpulse.simulator.scenarios import SCENARIOS

ROOT = Path(__file__).resolve().parent.parent
SEED = 42
START = "2026-01-05T00:00:00"


PUMP_TRIP = ("P-101.SUCT LO", "P-101.VIB HI", "P-101.VIB HIHI", "M-101.CURR HI", "P-101.RUN TRIP")
VALVE_DRIFT = ("V-101.POS DEV", "FT-101.PV LO", "P-101.SUCT LO", "FT-101.PV LOLO")
UNKNOWN, MAINTENANCE, OPERATIONAL = (
    StandingClass.UNKNOWN, StandingClass.MAINTENANCE, StandingClass.OPERATIONAL
)  # fmt: skip


@dataclass(frozen=True)
class Case:
    number: str
    key: str
    equipment: str
    before: str
    incident: tuple[str, ...] = ()
    """The alarms of the incident that OTPulse can relate, first one first. They must form the
    top-ranked potential root cause candidate. Without them, no candidate at all may be named."""
    group: str = ""
    """The alarm that should come first in a group of related alarms, without being a candidate."""
    first_out: tuple[str | None, ...] = ()
    """The first-out of every flood in time order. None: chattering or standing alarms alone reached
    the threshold."""
    standing: dict[str, StandingClass] = field(default_factory=dict)
    """The classification of every standing alarm."""
    quiet: bool = False
    """Nothing may be detected."""


CASES = (
    Case("SC-01", "normal", "Whole plant", "All equipment healthy, 2.5 unrelated alarms per hour",
         quiet=True),
    Case("SC-02", "pump_failure", "P-101, M-101, FT-101",
         "Intake pump A running with poor suction; four earlier warnings before the trip",
         incident=PUMP_TRIP),
    Case("SC-03", "motor_overload", "M-401, P-401, PT-401",
         "Distribution pump A running; its motor current begins to rise",
         group="M-401.CURR HI"),
    Case("SC-04", "alarm_flood", "Equipment in all four areas",
         "Normal operation until a power dip after 4 hours", first_out=("T-301.LVL LO",)),
    Case("SC-05", "chattering", "T-301", "Clear water tank A level hovering at its high limit",
         first_out=(None, None)),
    Case("SC-06", "high_temperature", "V-201, TT-201", "Cooling water valve sticks",
         group="V-201.POS DEV"),
    Case("SC-07", "low_flow", "V-101, FT-101, P-101", "Intake valve drifts closed three times",
         incident=VALVE_DRIFT),
    Case("SC-08", "standing", "P-402, V-301",
         "Seal leak never cleared; valve deviation lasting 26 hours",
         standing={"P-402.SEAL LEAK": UNKNOWN, "V-301.POS DEV": UNKNOWN}),
    Case("SC-09", "related_events", "P-101, T-201, PT-201, M-401",
         "Pump failure spreads to the treatment area; motor overload two hours later",
         incident=PUMP_TRIP, first_out=("P-101.SUCT LO",)),
    Case("SC-10", "plant_week", "Whole plant", "Seven days that contain every situation above",
         incident=PUMP_TRIP,
         first_out=("V-301.POS DEV", "P-102.SUCT LO", None, "P-101.SUCT LO"),
         standing={"P-402.SEAL LEAK": UNKNOWN, "V-301.POS DEV": UNKNOWN}),
    Case("SC-11", "maintenance", "P-402, V-301, T-302",
         "Seal leak alarm suppressed; valve deviation and low level stand for more than a day",
         standing={"P-402.SEAL LEAK": MAINTENANCE, "V-301.POS DEV": UNKNOWN,
                   "T-302.LVL LO": OPERATIONAL}),
)  # fmt: skip
GROUPS = (
    CorrelationMethod.EQUIPMENT, CorrelationMethod.AREA, CorrelationMethod.TIME,
    CorrelationMethod.SEQUENCE,
)  # fmt: skip


@dataclass
class Outcome:
    case: Case
    records: int
    events: int
    counts: dict[DetectionAlgorithm, int]
    examples: list[str]
    candidates: list[str]
    methods: dict[CorrelationMethod, int]
    largest_group: int
    groups: dict[CorrelationMethod, tuple[int, float]]
    """Size and strength of the groups that the first alarm of the incident leads, by method."""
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
        rows = found[found["algorithm"] == algorithm.value].sort_values("window_start")
        if algorithm not in (DetectionAlgorithm.ALARM_FLOOD, DetectionAlgorithm.STANDING):
            rows = rows.tail(1)
        for detection_id in rows["id"]:
            result, evidence = application.detection(int(detection_id))
            examples.append(
                f"{detection_ref(result.id)} {algorithm.label}, {result.subject}: "
                f"{result.explanation} ({len(evidence)} evidence events)"
            )
    chosen = linked[linked["method"] == CorrelationMethod.CAUSAL_CANDIDATE.value]
    grouped = linked[linked["method"].isin([GROUPS[0].value, GROUPS[1].value, GROUPS[2].value])]
    leader = case.group or (case.incident[0] if case.incident else "")
    led = grouped[grouped["title"].str.endswith(f"first {leader}")] if leader else grouped[:0]
    if len(chosen):
        led = led[led["window_start"] == chosen.iloc[0]["window_start"]]
    outcome = Outcome(
        case,
        job.accepted_records,
        len(snapshot.events),
        counts,
        examples,
        [
            f"rank {row.rank}: {correlation_ref(row.id)} {row.title} (strength "
            f"{row.strength:.3f}, grouped by {row.metrics['grouped_by']})"
            for row in chosen.itertuples()
        ],
        {item: int((linked["method"] == item.value).sum()) for item in CorrelationMethod},
        int(grouped["event_count"].max()) if len(grouped) else 0,
        {CorrelationMethod(row.method): (int(row.event_count), row.strength)
         for row in led.itertuples()},
    )  # fmt: skip
    outcome.problems += _detection_problems(case, found, counts)
    outcome.problems += _correlation_problems(application, case, snapshot.events, chosen)
    if case.group and not outcome.groups:
        outcome.problems.append(f"{case.group} is not the first alarm of any related group")
    if outcome.largest_group > CorrelationParams().max_group_size:
        outcome.problems.append(f"a group holds {outcome.largest_group} alarms")
    if job.rejected_rows:
        outcome.problems.append(f"{job.rejected_rows} rows rejected")
    if any("(0 evidence" in item for item in examples):
        outcome.problems.append("a detection has no evidence")
    return outcome


def _detection_problems(
    case: Case, found: pd.DataFrame, counts: dict[DetectionAlgorithm, int]
) -> list[str]:
    problems = []
    missing = SCENARIOS[case.key].triggers - counts.keys()
    if missing:
        problems.append("missing: " + ", ".join(sorted(item.label for item in missing)))
    if case.quiet and counts:
        problems.append("something was detected in normal operation")
    floods = found[found["algorithm"] == DetectionAlgorithm.ALARM_FLOOD.value]
    first_outs = tuple(
        metrics["first_out"] for metrics in floods.sort_values("window_start")["metrics"]
    )
    if first_outs != case.first_out:
        problems.append(f"the floods name {first_outs} as first-out, not {case.first_out}")
    standing = found[found["algorithm"] == DetectionAlgorithm.STANDING.value]
    classes = {
        row.subject: StandingClass(row.metrics["classification"]) for row in standing.itertuples()
    }
    if classes != case.standing:
        problems.append(f"the standing alarms are classified as {classes}")
    return problems


def _correlation_problems(
    application: Application, case: Case, events: pd.DataFrame, chosen: pd.DataFrame
) -> list[str]:
    if not case.incident:
        return [f"{len(chosen)} candidates, but none is expected"] if len(chosen) else []
    if chosen.empty:
        return ["the incident has no candidate"]
    problems = []
    if chosen["rank"].tolist() != list(range(1, len(chosen) + 1)):
        problems.append("the candidates are not listed by rank")
    known = events.set_index("event_id")
    _, members = application.correlation(int(chosen.iloc[0]["id"]))
    alarms = [str(known.at[item.event_id, "alarm"]) for item in members]
    if alarms[0] != case.incident[0] or set(alarms) != set(case.incident):
        problems.append(f"the top-ranked candidate is {', '.join(alarms)}, not the incident")
    for row in chosen.itertuples():
        _, members = application.correlation(int(row.id))
        if known.loc[[item.event_id for item in members], "area"].nunique() > 1:
            problems.append(f"{correlation_ref(row.id)} is a candidate across areas")
    return problems


def expected(case: Case) -> str:
    if case.quiet:
        return "No detection, no candidate"
    parts = sorted(item.label for item in SCENARIOS[case.key].triggers)
    parts += [f"{alarm} classified as {kind.label.lower()}" for alarm, kind in
              case.standing.items()]  # fmt: skip
    if case.incident:
        parts.append(f"top-ranked candidate {case.incident[0]} with the {len(case.incident)} "
                     "related alarms of the incident")  # fmt: skip
    if case.group:
        parts.append(f"related alarms with {case.group} first")
    if not case.incident:
        parts.append("no candidate")
    return ", ".join(parts)


def actual(outcome: Outcome) -> str:
    parts = [f"{item.label} ({count})" for item, count in outcome.counts.items()]
    return ", ".join(parts) or "No detection"


def document(outcomes: list[Outcome]) -> str:
    params = CorrelationParams()
    overload = next(item for item in outcomes if item.case.key == "motor_overload")
    area_size, area_strength = overload.groups[CorrelationMethod.AREA]
    asset_size, asset_strength = overload.groups[CorrelationMethod.EQUIPMENT]
    trip = next(item for item in outcomes if item.case.key == "pump_failure")
    trip_size, trip_strength = trip.groups[CorrelationMethod.AREA]
    pump_size, pump_strength = trip.groups[CorrelationMethod.EQUIPMENT]
    lines = [
        "# Scenario results",
        "",
        "**All data on this page is simulated, and so is every number.** It comes from the OTPulse "
        "plant simulator and does not describe real incidents. The plant is a fictional water "
        "treatment works with pump stations, motors, tanks, valves and flow, temperature and "
        "pressure sensors.",
        "",
        f"Generated by `scripts/validate_scenarios.py` with seed {SEED}, plant start {START} UTC "
        "and default thresholds. Each scenario is written to a CSV file, imported like a customer "
        "log and analysed.",
        "",
        "The result is PASS when",
        "",
        "- every expected finding is present and has evidence, and no row was rejected,",
        "- the incident is the top-ranked potential root cause candidate, with exactly its "
        "related alarms, and no candidate at all is named where none is expected,",
        "- every flood names the expected first-out, or says that chattering or standing alarms "
        "alone caused it,",
        "- every standing alarm has the expected classification,",
        f"- no equipment, area or time group holds more than {params.max_group_size} alarms, and "
        "no candidate spans two areas,",
        "- normal operation stays silent.",
        "",
        "Further findings can appear, because a scenario also contains everyday alarms.",
        "",
        "A *potential root cause candidate* is where to start looking, not a confirmed cause. It "
        f"needs at least {params.candidate_min_alarms} alarms on related equipment or in a "
        f"repeated sequence, and strength {params.candidate_strength:g}. It must also start a "
        "recurring sequence, or be a group that coincidence would produce less than once in "
        f"{params.candidate_chance_weeks:g} weeks. Strength is a heuristic, "
        "not a probability of cause. In SC-03 the motor current alarm comes first in the "
        f"{asset_size}-alarm equipment group (strength {asset_strength:.3f}) and in the "
        f"{area_size}-alarm area group (strength {area_strength:.3f}). The sequence happened once, "
        "so both stay below the limit and no candidate is named. In SC-06 the valve and the "
        "temperature sensor share only their area, and the valve alone has two alarms, so no "
        "candidate is named either.",
        "",
        f"In SC-02 the trip raises {trip_size} alarms in the intake area. The candidate holds the "
        f"{pump_size} on the pump and its motor (strength {pump_strength:.3f}). The other "
        f"{trip_size - pump_size}, on the flow sensor FT-101, share only the area with the pump. "
        f"They are listed in the {trip_size}-alarm area group (strength {trip_strength:.3f}).",
        "",
        "| ID | Scenario | Records | Alarm events | Expected | Detected | Candidates | Result |",
        "|---|---|---:|---:|---|---|---:|---|",
    ]
    for item in outcomes:
        lines.append(
            f"| {item.case.number} | {SCENARIOS[item.case.key].name} | {item.records:,} "
            f"| {item.events:,} | {expected(item.case)} | {actual(item)} | {len(item.candidates)} "
            f"| {'FAIL' if item.problems else 'PASS'} |"
        )
    lines += [
        "",
        "## Correlations by method",
        "",
        f"| ID | {' | '.join(item.label for item in GROUPS)} | Candidates | Largest group |",
        f"|---|{'---:|' * (len(GROUPS) + 2)}",
    ]
    for item in outcomes:
        cells = [item.methods[method] for method in GROUPS]
        cells += [len(item.candidates), item.largest_group]
        lines.append(f"| {item.case.number} | {' | '.join(map(str, cells))} |")
    lines += [
        "",
        "The largest group counts different alarms in equipment, area and time groups. A time "
        "group with the same alarms as an area group is left out.",
    ]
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
            lines.append(
                "- **Evidence, every flood and standing alarm, and one example of other types:**"
            )
            lines += [f"  - {text}" for text in item.examples]
        shown = "; ".join(item.candidates) or "none"
        lines.append(f"- **Potential root cause candidates:** {shown}")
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
