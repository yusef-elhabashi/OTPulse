"""Create report files."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from otpulse.analytics.period import Period
from otpulse.analytics.snapshot import load_snapshot
from otpulse.db.base import utc_now
from otpulse.db.engine import Database
from otpulse.db.models import (
    AlarmDefinition,
    AlarmEvent,
    DetectionEvidence,
    DetectionResult,
    EventCorrelation,
    EventCorrelationMember,
)
from otpulse.domain.references import correlation_ref, detection_ref
from otpulse.reporting.content import EvidenceRow, ReportContent, build_content
from otpulse.reporting.csv_bundle import write_csv_bundle
from otpulse.reporting.excel import write_excel
from otpulse.reporting.pdf import write_pdf

logger = logging.getLogger(__name__)


class ReportFormat(StrEnum):
    PDF = "pdf"
    XLSX = "xlsx"
    CSV = "csv"

    @property
    def label(self) -> str:
        return {"pdf": "PDF", "xlsx": "Excel workbook", "csv": "CSV files (ZIP)"}[self.value]

    @property
    def extension(self) -> str:
        return "zip" if self is ReportFormat.CSV else self.value

    @property
    def mime_type(self) -> str:
        return {
            "pdf": "application/pdf",
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "csv": "application/zip",
        }[self.value]


_WRITERS: dict[ReportFormat, Callable[[ReportContent], bytes]] = {
    ReportFormat.PDF: write_pdf,
    ReportFormat.XLSX: write_excel,
    ReportFormat.CSV: write_csv_bundle,
}


@dataclass(frozen=True, slots=True)
class ReportRequest:
    source_id: int
    period: Period
    report_format: ReportFormat
    timezone: str = "UTC"
    title: str = "Alarm performance report"
    author: str = ""


@dataclass(frozen=True, slots=True)
class Report:
    file_name: str
    mime_type: str
    content: bytes


class ReportService:
    def __init__(self, database: Database) -> None:
        self._database = database

    def generate(self, request: ReportRequest) -> Report:
        generated_at = utc_now()
        with self._database.reader() as session:
            snapshot = load_snapshot(session, request.source_id)
            evidence = _load_evidence(session, request.source_id)
        content = build_content(
            snapshot,
            evidence,
            title=request.title.strip() or "Alarm performance report",
            author=request.author,
            period=request.period,
            timezone=request.timezone,
            generated_at=generated_at,
        )
        data = _WRITERS[request.report_format](content)
        slug = re.sub(r"[^a-z0-9]+", "-", snapshot.name.lower()).strip("-")[:40] or "report"
        stamp = generated_at.astimezone(content.timezone).strftime("%Y%m%d-%H%M")
        name = f"otpulse-{slug}-{stamp}.{request.report_format.extension}"
        logger.info("Report generated", extra={"report": name, "bytes": len(data)})
        return Report(name, request.report_format.mime_type, data)


def _load_evidence(session: Session, source_id: int) -> list[EvidenceRow]:
    """Evidence of every detection and correlation of the source, in reading order."""

    def alarm(tag: str, condition: str) -> str:
        return tag if condition == "ALARM" else f"{tag} {condition}"

    rows = [
        EvidenceRow(detection_ref(row[0]), row[1], row[2], alarm(row[4], row[5]), row[3])
        for row in session.execute(
            select(
                DetectionResult.id,
                DetectionEvidence.event_id,
                DetectionEvidence.occurred_at,
                DetectionEvidence.note,
                AlarmDefinition.tag,
                AlarmDefinition.condition,
            )
            .join(DetectionEvidence, DetectionEvidence.detection_id == DetectionResult.id)
            .join(AlarmEvent, DetectionEvidence.event_id == AlarmEvent.id)
            .join(AlarmDefinition, AlarmEvent.definition_id == AlarmDefinition.id)
            .where(DetectionResult.data_source_id == source_id)
            .order_by(DetectionResult.id, DetectionEvidence.position)
        )
    ]
    rows += [
        EvidenceRow(
            correlation_ref(row[0]), row[1], row[2], alarm(row[5], row[6]),
            f"{row[3]}, {row[4]:+.1f} s from the first event",
        )
        for row in session.execute(
            select(
                EventCorrelation.id,
                EventCorrelationMember.event_id,
                AlarmEvent.activated_at,
                EventCorrelationMember.role,
                EventCorrelationMember.offset_seconds,
                AlarmDefinition.tag,
                AlarmDefinition.condition,
            )
            .join(
                EventCorrelationMember,
                EventCorrelationMember.correlation_id == EventCorrelation.id,
            )
            .join(AlarmEvent, EventCorrelationMember.event_id == AlarmEvent.id)
            .join(AlarmDefinition, AlarmEvent.definition_id == AlarmDefinition.id)
            .where(EventCorrelation.data_source_id == source_id)
            .order_by(EventCorrelation.id, EventCorrelationMember.position)
        )
    ]  # fmt: skip
    return rows
