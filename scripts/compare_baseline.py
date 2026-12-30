"""Compare the scenario results with a recorded earlier state.

    .venv\\Scripts\\python.exe scripts\\compare_baseline.py [baseline file]
    .venv\\Scripts\\python.exe scripts\\compare_baseline.py --save <new baseline file>

Prints a Markdown table: the baseline against the current code. Without a file it uses
``docs/baseline_before_fixes.json``, the state before the first round of fixes. The database is
temporary, and only ``--save`` writes a file. The exit code is 1 when a scenario detects something
else than before. Correlations and candidates may differ, because the fixes are about them.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.validate_scenarios import CASES, Case, run_case  # noqa: E402

from otpulse.application import Application  # noqa: E402
from otpulse.config import AppConfig  # noqa: E402
from otpulse.domain.enums import CorrelationMethod, DetectionAlgorithm  # noqa: E402

BASELINE = ROOT / "docs" / "baseline_before_fixes.json"
METHODS = ("EQUIPMENT", "AREA", "TIME", "SEQUENCE")


def measure(case: Case, folder: Path) -> dict[str, Any]:
    """The figures of one scenario, in the form that the baseline file uses."""
    application = Application(AppConfig(home=folder))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            run_case(application, case, folder)
        snapshot = application.snapshot(application.data_sources()[0].id)
        found, linked = snapshot.detections, snapshot.correlations
        names = snapshot.events.set_index("event_id")["alarm"]
        floods = found[found["algorithm"] == DetectionAlgorithm.ALARM_FLOOD.value]
        floods = floods.sort_values("window_start")
        listed_first = [
            str(names[application.detection(int(flood))[1][0].event_id]) for flood in floods["id"]
        ]
        candidates = []
        chosen = linked[linked["method"] == CorrelationMethod.CAUSAL_CANDIDATE.value]
        for rank, row in enumerate(chosen.itertuples(), start=1):
            _, members = application.correlation(int(row.id))
            candidates.append(
                {
                    "rank": rank,
                    "strength": row.strength,
                    "start": row.window_start.isoformat(),
                    "alarms": [str(names[item.event_id]) for item in members],
                }
            )
    finally:
        application.close()
    ordered = found.sort_values(["window_start", "algorithm", "subject"])
    return {
        "scenario": case.key,
        "detections": len(found),
        "detections_by_type": found["algorithm"].value_counts().sort_index().to_dict(),
        "correlations_by_method": {
            method: int((linked["method"] == method).sum()) for method in METHODS
        },
        "candidates": len(candidates),
        "incident_rank": incident_rank(case, candidates),
        "first_named_alarm": candidates[0]["alarms"][0] if candidates else None,
        "flood_first_listed": listed_first,
        "flood_first_out": [metrics.get("first_out") for metrics in floods["metrics"]],
        "candidate_list": candidates,
        "findings": [
            [row.algorithm, row.subject, row.window_start.isoformat(), row.window_end.isoformat()]
            for row in ordered.itertuples()
        ],
    }


def incident_rank(case: Case, candidates: list[dict[str, Any]]) -> int | None:
    """The rank of the best candidate that holds every alarm of the incident."""
    wanted = set(case.incident)
    ranks = (item["rank"] for item in candidates if wanted and wanted <= set(item["alarms"]))
    return next(ranks, None)


def table(before: dict[str, Any], after: dict[str, Any], cases: tuple[Case, ...] = CASES) -> str:
    """Every cell reads "before → after"."""
    lines = [
        "| ID | Detections | Equipment | Area | Time | Sequence | Candidates | Incident rank "
        "| First alarm of the top candidate | Alarm named first in each flood |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for case in cases:
        old, new = before.get(case.number), after[case.number]
        cells = [_change(old, new, "detections")]
        cells += [
            _change(old and old["correlations_by_method"], new["correlations_by_method"], method)
            for method in METHODS
        ]
        cells.append(_change(old, new, "candidates"))
        cells.append(_change(old, new, "incident_rank") if case.incident else "no incident")
        cells.append(_change(old, new, "first_named_alarm"))
        listed = old["flood_first_listed"] if old else []
        outs = [name or "none" for name in new["flood_first_out"]]
        floods = [f"{was} → {now}" for was, now in zip(listed, outs, strict=True)]
        cells.append("; ".join(floods) or "no flood")
        lines.append(f"| {case.number} | {' | '.join(cells)} |")
    return "\n".join(lines)


def _change(old: dict[str, Any] | None, new: dict[str, Any], name: str) -> str:
    """A scenario without a baseline is new."""
    before = "new" if old is None else "none" if old[name] is None else old[name]
    return f"{before} → {'none' if new[name] is None else new[name]}"


def main() -> int:
    after = {}
    for case in CASES:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            after[case.number] = measure(case, Path(folder))
    if sys.argv[1:2] == ["--save"]:
        content = {"what": "Simulated scenarios, seed 42, default settings.", "scenarios": after}
        text = json.dumps(content, indent=1, ensure_ascii=False)
        Path(sys.argv[2]).write_text(text + "\n", encoding="utf-8", newline="\n")
        return 0
    baseline = Path(sys.argv[1]) if len(sys.argv) > 1 else BASELINE
    before = json.loads(baseline.read_text(encoding="utf-8"))["scenarios"]
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    print(table(before, after))
    changed = [
        number for number, old in before.items() if old["findings"] != after[number]["findings"]
    ]
    print(f"\nChanged detections: {', '.join(changed) or 'none'}")
    return int(bool(changed))


if __name__ == "__main__":
    sys.exit(main())
