"""Measure OTPulse on growing datasets. Close other programs first for clean numbers.

    .venv\\Scripts\\python.exe scripts\\measure_performance.py [weeks ...]

Each size is a number of simulated plant weeks, imported from one CSV file. Every size runs in its
own process, so the peak memory belongs to that size. Dashboard pages are timed in Microsoft Edge
against a separate server. Results go to ``docs/performance_results.json``.
"""

from __future__ import annotations

import csv
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_WEEKS = (1, 10, 50, 100)
START = datetime(2024, 1, 1, tzinfo=UTC)
REPEATS = 5
PAGES = ("Alarm Center", "Event Timeline", "Equipment", "Intelligence Center", "Analytics")


def write_log(path: Path, weeks: int) -> int:
    """One CSV with consecutive plant weeks, each from its own seed."""
    from otpulse.cli import SAMPLE_COLUMNS, sample_row
    from otpulse.simulator.scenarios import get_scenario

    scenario, rows = get_scenario("plant_week"), 0
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(SAMPLE_COLUMNS)
        for week in range(weeks):
            records = scenario.generate(42 + week, START + timedelta(weeks=week))
            writer.writerows(sample_row(record) for record in records)
            rows += len(records)
    return rows


def timed[T](action: Callable[[], T]) -> tuple[float, T]:
    began = time.perf_counter()
    result = action()
    return round(time.perf_counter() - began, 3), result


def median_of(action: Callable[[], Any]) -> float:
    return round(statistics.median(timed(action)[0] for _ in range(REPEATS)), 4)


def peak_memory_mb() -> float:
    import psutil

    info = psutil.Process().memory_info()
    return round(getattr(info, "peak_wset", info.rss) / 1_048_576, 1)


def measure(weeks: int, home: Path) -> dict[str, Any]:
    """Everything that does not need a browser. Runs in its own process."""
    from tests.e2e.live_app import prepare_home

    from otpulse.alarms.queries import AlarmFilter, filter_alarms
    from otpulse.analytics.equipment import rank_equipment
    from otpulse.analytics.kpis import compute_kpis
    from otpulse.application import Application
    from otpulse.config import AppConfig
    from otpulse.ingestion.normalizer import ImportOptions
    from otpulse.reporting.service import ReportFormat, ReportRequest
    from otpulse.security.permissions import LOCAL_OPERATOR

    prepare_home(home, scenario=None)
    log = home / "simulated.csv"
    rows = write_log(log, weeks)
    application = Application(AppConfig(home=home))
    result: dict[str, Any] = {"weeks": weeks, "rows": rows}
    result["file_mb"] = round(log.stat().st_size / 1_048_576, 2)
    result["memory_start_mb"] = peak_memory_mb()
    content = log.read_bytes()
    result["read_s"], draft = timed(
        lambda: application.read_file(LOCAL_OPERATOR, content, log.name)
    )
    options, name = ImportOptions(timezone="UTC"), "Simulated performance data"
    mapping = draft.suggested_mapping
    result["preview_s"], _ = timed(
        lambda: application.preview_import(draft, mapping, options, name)
    )
    result["import_and_analysis_s"], job = timed(
        lambda: application.import_file(LOCAL_OPERATOR, draft, mapping, options, name)
    )
    if job.accepted_records != rows or job.rejected_rows:
        raise RuntimeError(f"{job.accepted_records} of {rows} rows accepted")
    source = job.data_source_id
    result["alarm_events"] = job.events_created
    result["analysis_s"], summary = timed(lambda: application.analyse(LOCAL_OPERATOR, source))
    result |= {"detections": summary.detections, "correlations": summary.correlations}
    result["memory_import_mb"] = peak_memory_mb()
    result["load_snapshot_s"] = median_of(lambda: application.snapshot(source))
    snapshot = application.snapshot(source)
    period = snapshot.full_period()
    events, found = snapshot.events, snapshot.detections
    result["kpis_s"] = median_of(lambda: compute_kpis(events, found, period, snapshot.horizon))
    result["equipment_ranking_s"] = median_of(lambda: rank_equipment(events, found, period))
    wanted = AlarmFilter(search="P-101")
    result["search_s"] = median_of(lambda: filter_alarms(events, period, wanted))
    for kind in ReportFormat:
        request = ReportRequest(source_id=source, period=period, report_format=kind)
        seconds, report = timed(
            lambda request=request: application.create_report(LOCAL_OPERATOR, request)
        )
        result[f"report_{kind.value}_s"] = seconds
        result[f"report_{kind.value}_mb"] = round(len(report.content) / 1_048_576, 2)
    result["memory_peak_mb"] = peak_memory_mb()
    application.close()
    result["database_mb"] = round((home / "data" / "otpulse.db").stat().st_size / 1_048_576, 1)
    return result


def measure_pages(home: Path) -> dict[str, float]:
    """Seconds from a click until the page has finished drawing, with all data selected."""
    from tests.e2e.live_app import edge, serve, set_period, settle, sign_in, visit

    calm = 0.7  # settle() waits this long to be sure that nothing follows
    seconds: dict[str, float] = {}
    with serve(home) as url, edge() as browser:
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.set_default_timeout(180_000)
        sign_in(page, url, "admin")
        set_period(page, "All data")
        page.reload()
        settle(page, 180_000)
        set_period(page, "All data")
        for name in PAGES:
            samples = []
            for _ in range(3):
                visit(page, "Reports")
                samples.append(timed(lambda name=name: visit(page, name))[0] - calm)
            seconds[name] = round(statistics.median(samples), 2)
        samples = []
        for _ in range(3):
            visit(page, "Reports")
            samples.append(timed(lambda: visit(page, "Overview"))[0] - calm)
        seconds["Overview"] = round(statistics.median(samples), 2)
    return seconds


def main() -> int:
    if sys.argv[1:2] == ["--one"]:
        print(json.dumps(measure(int(sys.argv[2]), Path(sys.argv[3]))))
        return 0
    results = []
    for weeks in [int(item) for item in sys.argv[1:]] or DEFAULT_WEEKS:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            answer = subprocess.run(
                [sys.executable, __file__, "--one", str(weeks), folder],
                capture_output=True,
                text=True,
                check=False,
            )
            if answer.returncode:
                print(answer.stderr[-3000:], file=sys.stderr)
                return 1
            result = json.loads(answer.stdout.splitlines()[-1])
            result["pages_s"] = measure_pages(Path(folder))
        results.append(result)
        print(json.dumps(result), flush=True)
    import psutil

    summary = {
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "system": f"{platform.system()} {platform.version()}",
        "processor": platform.processor(),
        "logical_processors": psutil.cpu_count(),
        "memory_gb": round(psutil.virtual_memory().total / 1024**3, 1),
        "python": platform.python_version(),
        "data": "simulated plant weeks, seeds from 42",
        "results": results,
    }
    target = ROOT / "docs" / "performance_results.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
