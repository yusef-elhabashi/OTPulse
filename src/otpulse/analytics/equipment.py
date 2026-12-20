"""Equipment ranking.

The problem score (0 to 100) compares equipment within one period. It adds three shares,
each relative to the highest value found on any equipment:

* 40 points: number of alarms.
* 30 points: priority load, where Critical counts 4, High 3, Medium 2 and Low 1.
* 30 points: chattering, standing and repeated alarm detections.

It orders equipment for attention. It does not measure condition or risk.
"""

from __future__ import annotations

import pandas as pd

from otpulse.analytics.frames import activated_in, overlapping
from otpulse.analytics.period import Period
from otpulse.domain.enums import DetectionAlgorithm, Priority

PRIORITY_WEIGHT = {"critical": 4, "high": 3, "medium": 2, "low": 1}
SCORE_POINTS = {"alarms": 40, "load": 30, "nuisance": 30}
NUISANCE = {
    "chattering": DetectionAlgorithm.CHATTERING,
    "standing": DetectionAlgorithm.STANDING,
    "repeated": DetectionAlgorithm.REPEATED,
}
RANKING_COLUMNS = [
    "equipment_id",
    "equipment",
    "equipment_type",
    "area",
    "score",
    "alarms",
    "share_percent",
    *PRIORITY_WEIGHT,
    *NUISANCE,
    "median_duration_s",
]


def rank_equipment(events: pd.DataFrame, detections: pd.DataFrame, period: Period) -> pd.DataFrame:
    """Equipment with at least one alarm in the period, most problematic first."""
    inside = activated_in(events, period)
    if inside.empty:
        return pd.DataFrame(columns=RANKING_COLUMNS)
    table = (
        inside.groupby("equipment_id")
        .agg(
            equipment=("equipment", "first"),
            equipment_type=("equipment_type", "first"),
            area=("area", "first"),
            alarms=("event_id", "size"),
            median_duration_s=("duration_s", "median"),
        )
        .reset_index()
    )
    for item in Priority:
        counts = inside[inside["priority"] == item.value].groupby("equipment_id").size()
        table[item.value.lower()] = table["equipment_id"].map(counts).fillna(0).astype(int)
    found = overlapping(detections, period)
    for name, algorithm in NUISANCE.items():
        counts = found[found["algorithm"] == algorithm.value].groupby("equipment_id").size()
        table[name] = table["equipment_id"].map(counts).fillna(0).astype(int)

    parts = {
        "alarms": table["alarms"],
        "load": sum(table[name] * weight for name, weight in PRIORITY_WEIGHT.items()),
        "nuisance": table[list(NUISANCE)].sum(axis=1),
    }
    table["score"] = sum(
        points * parts[name] / max(parts[name].max(), 1) for name, points in SCORE_POINTS.items()
    )
    table["share_percent"] = 100 * table["alarms"] / table["alarms"].sum()
    ordered = table.sort_values(["score", "alarms", "equipment"], ascending=[False, False, True])
    return ordered[RANKING_COLUMNS].reset_index(drop=True)
