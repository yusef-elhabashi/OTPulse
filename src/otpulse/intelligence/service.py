"""Run the analysis of one data source and store its results.

Results are matched to earlier ones by fingerprint, so repeating an analysis keeps the ids
that links and reports refer to. Results that no longer hold are removed. Everything happens
in one transaction: readers see either the previous analysis or the new one.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Any

from sqlalchemy import delete, insert, select, update
from sqlalchemy.orm import Session

from otpulse.correlation.engine import Correlation, correlate
from otpulse.correlation.params import CorrelationParams
from otpulse.db.base import utc_now
from otpulse.db.engine import Database
from otpulse.db.models import (
    AnalysisRun,
    DataSource,
    DetectionEvidence,
    DetectionResult,
    EventCorrelation,
    EventCorrelationMember,
)
from otpulse.detection.engine import run_detectors
from otpulse.detection.findings import Finding
from otpulse.detection.params import DetectionParams
from otpulse.errors import NotFoundError
from otpulse.intelligence.events import load_event_views
from otpulse.intelligence.rules import enabled_specs
from otpulse.system.settings import load_settings

logger = logging.getLogger(__name__)
_CHUNK = 500


@dataclass(frozen=True, slots=True)
class AnalysisSummary:
    run_id: int
    events: int
    detections: int
    correlations: int
    seconds: float


class IntelligenceService:
    def __init__(self, database: Database) -> None:
        self._database = database

    def analyse(self, data_source_id: int, username: str | None = None) -> AnalysisSummary:
        """Detect patterns and correlate events using the current settings and rules."""
        began = time.perf_counter()
        with self._database.session() as session:
            source = session.get(DataSource, data_source_id)
            if source is None:
                raise NotFoundError("That data source no longer exists.")
            detection = load_settings(session, DetectionParams)
            correlation = load_settings(session, CorrelationParams)
            rules = enabled_specs(session)
            events = load_event_views(session, data_source_id)
            horizon = source.horizon or utc_now()

            findings = run_detectors(events, horizon, detection, rules)
            correlations = correlate(events, horizon, correlation)

            run = AnalysisRun(
                data_source_id=data_source_id,
                horizon=source.horizon,
                parameters={
                    "detection": detection.model_dump(mode="json"),
                    "correlation": correlation.model_dump(mode="json"),
                    "rules": [rule.model_dump(mode="json") for rule in rules],
                },
                event_count=len(events),
                detection_count=len(findings),
                correlation_count=len(correlations),
                username=username,
            )
            session.add(run)
            session.flush()
            _save_findings(session, data_source_id, run.id, findings)
            _save_correlations(session, data_source_id, run.id, correlations, correlation)
            run.finished_at = utc_now()
            source.revision += 1
            summary = AnalysisSummary(
                run.id, len(events), len(findings), len(correlations), time.perf_counter() - began
            )
        logger.info(
            "Analysis finished",
            extra={"data_source_id": data_source_id, "events": summary.events,
                   "detections": summary.detections, "correlations": summary.correlations,
                   "seconds": round(summary.seconds, 3)},
        )  # fmt: skip
        return summary


def _save_findings(
    session: Session, source_id: int, run_id: int, findings: Sequence[Finding]
) -> None:
    rows = [
        {
            "data_source_id": source_id,
            "run_id": run_id,
            "fingerprint": item.fingerprint,
            "algorithm": item.algorithm,
            "severity": item.severity,
            "subject": item.subject[:300],
            "definition_id": item.definition_id,
            "equipment_id": item.equipment_id,
            "area_id": item.area_id,
            "window_start": item.window_start,
            "window_end": item.window_end,
            "triggered_at": item.triggered_at,
            "ongoing": item.ongoing,
            "thresholds": item.thresholds,
            "metrics": item.metrics,
            "explanation": item.explanation,
            "event_count": len(item.evidence),
        }
        for item in findings
    ]
    ids = _upsert(session, DetectionResult, source_id, rows)
    _replace_children(
        session,
        DetectionEvidence,
        DetectionEvidence.detection_id,
        ids,
        [
            {
                "detection_id": ids[item.fingerprint],
                "event_id": evidence.event_id,
                "position": position,
                "occurred_at": evidence.occurred_at,
                "note": evidence.note,
            }
            for item in findings
            for position, evidence in enumerate(item.evidence)
        ],
    )


def _save_correlations(
    session: Session,
    source_id: int,
    run_id: int,
    correlations: Sequence[Correlation],
    params: CorrelationParams,
) -> None:
    parameters = params.model_dump(mode="json", exclude={"enabled"})
    rows = [
        {
            "data_source_id": source_id,
            "run_id": run_id,
            "fingerprint": item.fingerprint,
            "method": item.method,
            "title": item.title[:400],
            "shared_equipment_id": item.shared_equipment_id,
            "shared_area_id": item.shared_area_id,
            "window_start": item.window_start,
            "window_end": item.window_end,
            "strength": item.strength,
            "strength_parts": item.strength_parts,
            "parameters": parameters,
            "metrics": item.metrics,
            "explanation": item.explanation,
            "event_count": len(item.members),
        }
        for item in correlations
    ]
    ids = _upsert(session, EventCorrelation, source_id, rows)
    _replace_children(
        session,
        EventCorrelationMember,
        EventCorrelationMember.correlation_id,
        ids,
        [
            {
                "correlation_id": ids[item.fingerprint],
                "event_id": member.event_id,
                "position": position,
                "group_index": member.group_index,
                "offset_seconds": member.offset_seconds,
                "role": member.role,
            }
            for item in correlations
            for position, member in enumerate(item.members)
        ],
    )


def _upsert(
    session: Session, model: Any, source_id: int, rows: list[dict[str, Any]]
) -> dict[str, int]:
    """Make the stored results equal ``rows``; return ids by fingerprint."""
    stored: dict[str, int] = dict(
        session.execute(
            select(model.fingerprint, model.id).where(model.data_source_id == source_id)
        ).all()
    )
    wanted = {row["fingerprint"] for row in rows}
    gone = [item_id for fingerprint, item_id in stored.items() if fingerprint not in wanted]
    for chunk in batched(gone, _CHUNK):
        session.execute(delete(model).where(model.id.in_(chunk)))
    changed = [{"id": stored[row["fingerprint"]], **row} for row in rows
               if row["fingerprint"] in stored]  # fmt: skip
    if changed:
        session.execute(update(model), changed)
    new = [row for row in rows if row["fingerprint"] not in stored]
    if new:
        ids = session.scalars(insert(model).returning(model.id, sort_by_parameter_order=True), new)
        stored.update(zip((row["fingerprint"] for row in new), ids, strict=True))
    return {fingerprint: stored[fingerprint] for fingerprint in wanted}


def _replace_children(
    session: Session, model: Any, parent: Any, ids: dict[str, int], rows: list[dict[str, Any]]
) -> None:
    for chunk in batched(ids.values(), _CHUNK):
        session.execute(delete(model).where(parent.in_(chunk)))
    if rows:
        session.execute(insert(model), rows)
