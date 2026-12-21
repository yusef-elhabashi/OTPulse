"""Text form of KPI values, shared by the dashboard and the PDF report."""

from __future__ import annotations

from otpulse.analytics.kpis import Kpi
from otpulse.detection.findings import format_span

INSUFFICIENT = "Insufficient Data"


def format_kpi(kpi: Kpi) -> str:
    """The value with the precision its unit needs, or "Insufficient Data"."""
    if kpi.value is None:
        return INSUFFICIENT
    if kpi.unit == "s":
        return format_span(kpi.value)
    if kpi.unit == "%":
        return f"{kpi.value:.1f}%"
    if float(kpi.value).is_integer() and kpi.unit in ("alarms", "floods"):
        return f"{kpi.value:,.0f}"
    return f"{kpi.value:,.2f}"
