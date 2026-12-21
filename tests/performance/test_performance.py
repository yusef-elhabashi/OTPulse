"""Guards against large slowdowns. Run on its own: pytest -m performance.

The limits are several times what was measured, so they fail for a wrong algorithm and not for a
busy computer. scripts/measure_performance.py produces the detailed numbers.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.measure_performance import measure

pytestmark = pytest.mark.performance


def test_ten_plant_weeks_stay_responsive(tmp_path: Path) -> None:
    result = measure(10, tmp_path)
    assert result["alarm_events"] > 4_000
    assert result["import_and_analysis_s"] < 60
    assert result["analysis_s"] < 20
    assert result["load_snapshot_s"] < 2
    assert result["kpis_s"] < 0.5
    assert result["report_pdf_s"] < 15
