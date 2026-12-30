"""Stored detections and correlations: persistence, evidence links and stable ids."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from otpulse.alarms.store import store_records
from otpulse.correlation.params import CorrelationParams
from otpulse.db import models
from otpulse.db.engine import Database
from otpulse.detection.params import ChatteringParams, DetectionParams
from otpulse.domain.enums import (
    DataOrigin,
    DetectionAlgorithm,
    ImportKind,
    ImportStatus,
    Priority,
    ThresholdMetric,
)
from otpulse.errors import InputError
from otpulse.intelligence.rules import save_rule
from otpulse.intelligence.service import IntelligenceService
from otpulse.system.settings import load_settings, save_settings
from tests.factories import OFF, rec


@pytest.fixture
def source_id(database: Database) -> int:
    """A chattering alarm followed by related alarms on the same pump."""
    records = []
    for cycle in range(6):
        records += [rec(cycle * 10), rec(cycle * 10 + 4, OFF)]
    records += [rec(70, tag="P-101.FLOW"), rec(90, tag="P-101.TEMP")]
    with database.session() as session:
        source = models.DataSource(name="Plant", origin=DataOrigin.IMPORTED)
        session.add(source)
        session.flush()
        job = models.ImportJob(
            data_source_id=source.id, kind=ImportKind.FILE, status=ImportStatus.COMPLETED
        )
        session.add(job)
        session.flush()
        store_records(session, source, job, records)
        return source.id


def detections(database: Database) -> list[models.DetectionResult]:
    with database.session() as session:
        return list(session.scalars(select(models.DetectionResult)))


def test_results_link_to_the_events_that_support_them(database: Database, source_id: int) -> None:
    summary = IntelligenceService(database).analyse(source_id, "tester")
    assert summary.detections == len(detections(database)) > 0
    with database.session() as session:
        chatter = session.scalars(
            select(models.DetectionResult).where(
                models.DetectionResult.algorithm == DetectionAlgorithm.CHATTERING
            )
        ).one()
        assert chatter.event_count == len(chatter.evidence) == 6
        for item in chatter.evidence:
            event = session.get(models.AlarmEvent, item.event_id)
            assert event is not None
            assert event.activated_at == item.occurred_at
        correlation = session.scalars(select(models.EventCorrelation)).first()
        assert correlation is not None
        assert len(correlation.members) == correlation.event_count


def test_repeating_the_analysis_keeps_ids(database: Database, source_id: int) -> None:
    service = IntelligenceService(database)
    service.analyse(source_id)
    before = {item.fingerprint: item.id for item in detections(database)}
    service.analyse(source_id)
    assert {item.fingerprint: item.id for item in detections(database)} == before
    with database.session() as session:
        evidence = session.scalars(select(models.DetectionEvidence)).all()
    assert len(evidence) == sum(item.event_count for item in detections(database))


def test_changed_thresholds_replace_results_and_are_recorded(
    database: Database, source_id: int
) -> None:
    service = IntelligenceService(database)
    service.analyse(source_id)
    strict = DetectionParams(chattering=ChatteringParams(min_activations=50))
    with database.session() as session:
        save_settings(session, strict, "tester")
    service.analyse(source_id)
    assert DetectionAlgorithm.CHATTERING not in {item.algorithm for item in detections(database)}
    with database.session() as session:
        runs = session.scalars(select(models.AnalysisRun).order_by(models.AnalysisRun.id)).all()
    assert [run.parameters["detection"]["chattering"]["min_activations"] for run in runs] == [3, 50]


def test_rules_are_validated_and_applied(database: Database, source_id: int) -> None:
    rule = models.ThresholdRule(
        name=" Pump alarms ",
        metric=ThresholdMetric.ALARM_COUNT,
        threshold=5,
        window_minutes=5,
        equipment="P-101",
        severity=Priority.LOW,
        enabled=True,
    )
    with database.session() as session:
        assert save_rule(session, rule).name == "Pump alarms"
    IntelligenceService(database).analyse(source_id)
    (found,) = [d for d in detections(database) if d.algorithm is DetectionAlgorithm.THRESHOLD]
    assert (found.subject, found.severity) == ("Pump alarms", Priority.LOW)
    bad = models.ThresholdRule(
        name="No window", metric=ThresholdMetric.ALARM_COUNT, threshold=5, severity=Priority.LOW
    )
    with pytest.raises(InputError, match="time window"), database.session() as session:
        save_rule(session, bad)


def test_settings_round_trip_and_fall_back_to_defaults(database: Database) -> None:
    with database.session() as session:
        assert load_settings(session, DetectionParams) == DetectionParams()
        session.add(models.SystemSetting(key="detection", value={"flood": {"start_count": -1}}))
    with database.session() as session:
        assert load_settings(session, DetectionParams) == DetectionParams()


def test_settings_saved_by_an_earlier_version_are_kept(database: Database) -> None:
    """New settings take their defaults; the ones that were stored stay as they were."""
    detection = DetectionParams().model_dump(mode="json")
    detection["flood"].pop("dedup_minutes")
    detection["flood"]["start_count"] = 12
    correlation = CorrelationParams().model_dump(mode="json")
    for name in ("max_group_size", "candidate_min_alarms", "candidate_max_unrelated"):
        correlation.pop(name)
    correlation["window_seconds"] = 90
    with database.session() as session:
        session.add(models.SystemSetting(key="detection", value=detection))
        session.add(models.SystemSetting(key="correlation", value=correlation))
    with database.session() as session:
        flood = load_settings(session, DetectionParams).flood
        linking = load_settings(session, CorrelationParams)
    assert (flood.start_count, flood.dedup_minutes) == (12, 10)
    assert (linking.window_seconds, linking.candidate_min_alarms) == (90, 3)
