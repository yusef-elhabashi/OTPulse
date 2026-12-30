"""Reports carry the same numbers as the dashboard, with evidence and limitations."""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import timedelta

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import select

from otpulse.alarms.queries import AlarmFilter, filter_alarms, get_alarm
from otpulse.alarms.store import store_records
from otpulse.analytics.equipment import rank_equipment
from otpulse.analytics.kpis import KpiStatus, compute_kpis
from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import Snapshot, load_snapshot
from otpulse.db import models
from otpulse.db.engine import Database
from otpulse.domain.enums import (
    AlarmAction,
    AlarmState,
    DataOrigin,
    ImportKind,
    ImportStatus,
    Priority,
)
from otpulse.domain.inhibits import Inhibits
from otpulse.errors import InputError
from otpulse.intelligence.service import IntelligenceService
from otpulse.reporting.service import ReportFormat, ReportRequest, ReportService
from tests.factories import ACK, OFF, ON, T0, at, rec

DAY = 86_400


def build_source(database: Database, records, origin=DataOrigin.SIMULATED, name="Demo") -> int:
    with database.session() as session:
        source = models.DataSource(name=name, origin=origin)
        session.add(source)
        session.flush()
        job = models.ImportJob(
            data_source_id=source.id, kind=ImportKind.SIMULATION, status=ImportStatus.COMPLETED
        )
        session.add(job)
        session.flush()
        store_records(session, source, job, records)
        source_id = source.id
    IntelligenceService(database).analyse(source_id)
    return source_id


@pytest.fixture
def source_id(database: Database) -> int:
    records = []
    for hour in range(48):
        start = hour * 3600
        records += [
            rec(start, ON, "P-101.VIB", priority=Priority.CRITICAL, message="Vibration high"),
            rec(start + 20, ACK, "P-101.VIB", priority=Priority.CRITICAL, operator="op1"),
            rec(start + 90, OFF, "P-101.VIB", priority=Priority.CRITICAL),
        ]
    for step in range(15):
        records.append(rec(7200 + step * 10, ON, f"T-{step}.LVL", message="=1+1", area="Storage"))
    for cycle in range(5):
        records += [rec(30_000 + cycle * 8, ON, "V-7.POS"), rec(30_003 + cycle * 8, OFF, "V-7.POS")]
    return build_source(database, records)


@pytest.fixture
def snapshot(database: Database, source_id: int) -> Snapshot:
    with database.session() as session:
        return load_snapshot(session, source_id)


def request(source_id: int, kind: ReportFormat, **extra) -> ReportRequest:
    fields = {"period": Period(T0, at(2 * DAY)), "timezone": "Africa/Cairo", "author": "Tester"}
    return ReportRequest(source_id=source_id, report_format=kind, **(fields | extra))


def test_excel_numbers_equal_the_dashboard_calculations(
    database: Database, source_id: int, snapshot: Snapshot
) -> None:
    report = ReportService(database).generate(request(source_id, ReportFormat.XLSX))
    book = load_workbook(io.BytesIO(report.content))
    period = Period(T0, at(2 * DAY))
    expected = compute_kpis(snapshot.events, snapshot.detections, period, snapshot.horizon)
    sheet = {row[0]: row for row in book["KPIs"].iter_rows(min_row=2, values_only=True)}
    for kpi in expected.values():
        shown = sheet[kpi.label][1]
        if kpi.status is KpiStatus.INSUFFICIENT:
            assert shown == "Insufficient Data"
        else:
            assert shown == pytest.approx(kpi.value)
    ranking = rank_equipment(snapshot.events, snapshot.detections, period)
    equipment = list(book["Equipment"].iter_rows(min_row=2, values_only=True))
    assert [row[0] for row in equipment] == ranking["equipment"].tolist()
    assert book["Alarms"].max_row - 1 == expected["total_events"].value
    trend = list(book["Trend"].iter_rows(min_row=2, values_only=True))
    assert sum(row[1] for row in trend) == expected["total_events"].value


def test_csv_bundle_matches_the_excel_report(database: Database, source_id: int) -> None:
    service = ReportService(database)
    bundle = service.generate(request(source_id, ReportFormat.CSV))
    book = load_workbook(
        io.BytesIO(service.generate(request(source_id, ReportFormat.XLSX)).content)
    )
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        names = set(archive.namelist())
        kpis = list(csv.reader(io.StringIO(archive.read("kpis.csv").decode("utf-8-sig"))))
        evidence = list(csv.reader(io.StringIO(archive.read("evidence.csv").decode("utf-8-sig"))))
    tables = (
        "about",
        "kpis",
        "trend",
        "equipment",
        "detections",
        "evidence",
        "correlations",
        "alarms",
        "limitations",
    )
    assert {f"{name}.csv" for name in tables} <= names
    assert len(kpis) == book["KPIs"].max_row
    assert len(evidence) == book["Evidence"].max_row > 1


def test_pdf_contains_every_required_part(database: Database, source_id: int) -> None:
    report = ReportService(database).generate(request(source_id, ReportFormat.PDF))
    assert report.content.startswith(b"%PDF-")
    assert report.file_name.endswith(".pdf")
    pages = [page.extract_text() for page in PdfReader(io.BytesIO(report.content)).pages]
    text = "\n".join(pages)
    for part in ("Generated", "Period", "Demo", "Key figures", "Alarm activity", "Priority",
                 "Equipment", "Detections", "DET-", "Correlations", "Data source",
                 "Limitations", "Tester"):  # fmt: skip
        assert part in text, part
    assert all("SIMULATED DATA" in page for page in pages)


def test_imported_data_is_not_labelled_simulated(database: Database) -> None:
    source = build_source(database, [rec(0), rec(9, OFF)], DataOrigin.IMPORTED, "Plant")
    report = ReportService(database).generate(request(source, ReportFormat.PDF))
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(report.content)).pages)
    assert "SIMULATED" not in text


def test_spreadsheet_formulas_in_imported_text_are_neutralised(
    database: Database, source_id: int
) -> None:
    service = ReportService(database)
    book = load_workbook(
        io.BytesIO(service.generate(request(source_id, ReportFormat.XLSX)).content)
    )
    cells = [cell for row in book["Alarms"].iter_rows(min_row=2) for cell in row]
    assert not [cell for cell in cells if cell.data_type == "f"]
    with zipfile.ZipFile(
        io.BytesIO(service.generate(request(source_id, ReportFormat.CSV)).content)
    ) as archive:
        rows = csv.reader(io.StringIO(archive.read("alarms.csv").decode("utf-8-sig")))
        assert not [cell for row in rows for cell in row if cell.startswith("=")]


def test_limitations_name_what_is_missing(database: Database) -> None:
    source = build_source(database, [rec(0), rec(30), rec(45, OFF), rec(50, OFF, "X.Y")])
    book = load_workbook(
        io.BytesIO(ReportService(database).generate(request(source, ReportFormat.XLSX)).content)
    )
    notes = " ".join(str(row[0]) for row in book["Limitations"].iter_rows(values_only=True))
    assert "simulated" in notes
    assert "clear was never recorded" in notes
    assert "no acknowledgements" in notes
    assert "not proof of cause" in notes


def test_the_classification_of_a_standing_alarm_is_reported(database: Database) -> None:
    records = [
        rec(0, tag="P-1.SEAL", inhibits=Inhibits(suppressed=True)),
        rec(0, tag="P-2.SEAL"),
        rec(2 * DAY - 60, tag="P-3.VIB"),
    ]
    source = build_source(database, records)
    service = ReportService(database)
    book = load_workbook(io.BytesIO(service.generate(request(source, ReportFormat.XLSX)).content))
    rows = list(book["Detections"].iter_rows(values_only=True))
    subject, shown = rows[0].index("Subject"), rows[0].index("Classification")
    assert {row[subject]: row[shown] for row in rows[1:]} == {
        "P-1.SEAL": "Maintenance or suppressed",
        "P-2.SEAL": "Unknown",
    }
    alarms = list(book["Alarms"].iter_rows(values_only=True))
    column = alarms[0].index("Suppressed")
    assert sorted(str(row[column]) for row in alarms[1:]) == ["None", "None", "Yes"]
    pdf = service.generate(request(source, ReportFormat.PDF)).content
    text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    text = " ".join(text.split())
    assert "Classification: maintenance or suppressed" in text
    assert "Classification: unknown" in text


@pytest.fixture
def two_incidents(database: Database) -> int:
    """Two trips of different size after warning pairs that are stronger than both."""
    records = []
    for hour in range(4):
        records += [rec(hour * 3600, tag="P-1.A"), rec(hour * 3600 + 2, tag="P-1.B")]
        records += [rec(hour * 3600 + 60, OFF, "P-1.A"), rec(hour * 3600 + 60, OFF, "P-1.B")]
    for start, names in ((5 * 3600, "ABC"), (7 * 3600, "ABCDE")):
        for step, name in enumerate(names):
            records.append(rec(start + step * 40, tag=f"P-1.{name}"))
            records.append(rec(start + 900, OFF, f"P-1.{name}"))
    return build_source(database, records)


def test_candidates_lead_the_correlations_in_the_order_of_their_rank(
    database: Database, two_incidents: int
) -> None:
    with database.session() as session:
        linked = load_snapshot(session, two_incidents).correlations
    assert linked["method"].tolist()[:2] == ["CAUSAL_CANDIDATE"] * 2
    assert "CAUSAL_CANDIDATE" not in linked["method"].tolist()[2:]
    assert linked["event_count"].tolist()[:2] == [5, 3]
    assert linked["strength"].iloc[2:].is_monotonic_decreasing


def test_reports_show_rank_and_grouping(database: Database, two_incidents: int) -> None:
    service = ReportService(database)
    book = load_workbook(
        io.BytesIO(service.generate(request(two_incidents, ReportFormat.XLSX)).content)
    )
    rows = list(book["Correlations"].iter_rows(values_only=True))
    rank, grouped = rows[0].index("Rank"), rows[0].index("Grouped by")
    assert [row[rank] for row in rows[1:4]] == [1, 2, None]
    assert [row[grouped] for row in rows[1:3]] == ["Equipment", "Equipment"]
    pdf = service.generate(request(two_incidents, ReportFormat.PDF)).content
    text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    text = " ".join(text.split())
    assert 0 < text.index("Rank 1 of 2") < text.index("Rank 2 of 2")


def test_a_period_without_alarms_is_refused(database: Database, source_id: int) -> None:
    empty = Period(at(90 * DAY), at(91 * DAY))
    with pytest.raises(InputError, match="no alarms"):
        ReportService(database).generate(request(source_id, ReportFormat.PDF, period=empty))


# --- alarm queries used by the Alarm Center ------------------------------------------------


def test_filters_combine(snapshot: Snapshot) -> None:
    period = Period(T0, at(2 * DAY))
    everything = filter_alarms(snapshot.events, period, AlarmFilter())
    assert len(everything) == 48 + 15 + 5
    assert everything["activated_at"].is_monotonic_decreasing
    storage = filter_alarms(snapshot.events, period, AlarmFilter(areas=("Storage",)))
    assert set(storage["area"]) == {"Storage"}
    active = filter_alarms(
        snapshot.events, period, AlarmFilter(states=(AlarmState.ACTIVE_UNACK,), search="t-1")
    )
    assert set(active["equipment"]) == {"T-1", "T-10", "T-11", "T-12", "T-13", "T-14"}
    critical = filter_alarms(
        snapshot.events, period, AlarmFilter(priorities=(Priority.CRITICAL,), search="vibration")
    )
    assert len(critical) == 48


def test_search_treats_special_characters_literally(snapshot: Snapshot) -> None:
    period = Period(T0, at(2 * DAY))
    assert filter_alarms(snapshot.events, period, AlarmFilter(search="(.*")).empty


def test_alarm_detail_shows_history_and_evidence(database: Database, source_id: int) -> None:
    with database.session() as session:
        event = session.scalars(
            select(models.AlarmEvent).order_by(models.AlarmEvent.activated_at).limit(1)
        ).one()
        detail = get_alarm(session, event.id)
        chatter_id = session.scalars(
            select(models.DetectionEvidence.event_id)
            .join(models.DetectionResult)
            .where(models.DetectionResult.algorithm == "CHATTERING")
        ).first()
        chatter = get_alarm(session, chatter_id)
    assert [step.action for step in detail.transitions] == [
        AlarmAction.ACTIVATE,
        AlarmAction.ACKNOWLEDGE,
        AlarmAction.CLEAR,
    ]
    assert detail.transitions[1].operator == "op1"
    assert detail.event.cleared_at - detail.event.activated_at == timedelta(seconds=90)
    assert any(item.algorithm == "CHATTERING" for item in chatter.detections)
