"""Import workflow: read a file, preview the outcome, then commit it with full history."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from otpulse.alarms.store import store_records, stored_fingerprints
from otpulse.db.base import utc_now
from otpulse.db.engine import Database
from otpulse.db.models import DataSource, ImportIssue, ImportJob
from otpulse.domain.enums import DataOrigin, ImportKind, ImportStatus, IssueSeverity
from otpulse.errors import IngestionError
from otpulse.ingestion.mapping import ColumnMapping, suggest_mapping
from otpulse.ingestion.normalizer import ImportOptions, Issue, NormalizedImport, normalize
from otpulse.ingestion.readers import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_ROWS,
    SourceTable,
    read_table,
)

logger = logging.getLogger(__name__)

MAX_LISTED_DUPLICATES = 1000
"""Duplicates are always counted; only this many are listed one by one per import."""
MAX_SOURCE_NAME = 120


@dataclass(frozen=True, slots=True)
class ImportDraft:
    """An uploaded file that was read but not yet validated or stored."""

    table: SourceTable
    suggested_mapping: ColumnMapping


@dataclass(frozen=True, slots=True)
class ImportPreview:
    normalized: NormalizedImport
    already_stored: int
    """Records the chosen data source already contains."""
    previous_import: datetime | None
    """When the identical file was last imported into it."""


class ImportService:
    def __init__(
        self,
        database: Database,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_rows: int = DEFAULT_MAX_ROWS,
    ) -> None:
        self._database = database
        self._max_bytes = max_bytes
        self._max_rows = max_rows

    def read(self, data: bytes, file_name: str) -> ImportDraft:
        table = read_table(data, file_name, max_bytes=self._max_bytes, max_rows=self._max_rows)
        return ImportDraft(table, suggest_mapping(table.columns))

    def preview(
        self, draft: ImportDraft, mapping: ColumnMapping, options: ImportOptions, source_name: str
    ) -> ImportPreview:
        """Validate without storing anything."""
        normalized = normalize(draft.table, mapping, options)
        with self._database.reader() as session:
            source = _find_source(session, source_name)
            if source is None:
                return ImportPreview(normalized, 0, None)
            stored = stored_fingerprints(
                session, source.id, (record.fingerprint() for record in normalized.records)
            )
            return ImportPreview(
                normalized, len(stored), _last_import(session, source.id, draft.table.sha256)
            )

    def commit(
        self,
        draft: ImportDraft,
        mapping: ColumnMapping,
        options: ImportOptions,
        source_name: str,
        username: str | None,
    ) -> ImportJob:
        """Store the file's valid records in one transaction and return the import job.

        When nothing can be stored, a failed job with the reasons is kept in the history and
        :class:`IngestionError` is raised.
        """
        started = utc_now()
        normalized = normalize(draft.table, mapping, options)

        def new_job(source: DataSource) -> ImportJob:
            return ImportJob(
                data_source_id=source.id,
                kind=ImportKind.FILE,
                status=ImportStatus.COMPLETED,
                file_name=draft.table.file_name,
                file_format=draft.table.file_format,
                file_sha256=draft.table.sha256,
                mapping=dict(mapping),
                options=options.model_dump(mode="json"),
                total_rows=normalized.total_rows,
                rejected_rows=normalized.rejected_rows,
                duplicate_records=normalized.duplicate_records,
                started_at=started,
                username=username,
            )

        failure: str | None = None
        if not normalized.records:
            failure = "No valid records were found in the file."
        else:
            try:
                with self._database.session() as session:
                    source = _find_or_create_source(session, source_name)
                    job = new_job(source)
                    session.add(job)
                    session.flush()
                    self._store(session, source, job, normalized)
                logger.info("Import committed", extra={"import_job_id": job.id})
                return job
            except IngestionError:
                raise
            except Exception:
                logger.exception("Import failed", extra={"file_name": draft.table.file_name})
                failure = "The import was rolled back because of an internal error. See the log."

        with self._database.session() as session:
            job = new_job(_find_or_create_source(session, source_name))
            job.status = ImportStatus.FAILED
            job.error_message = failure
            job.finished_at = utc_now()
            session.add(job)
            session.flush()
            _save_issues(session, job, normalized.issues)
        raise IngestionError(failure)

    @staticmethod
    def _store(
        session: Session, source: DataSource, job: ImportJob, normalized: NormalizedImport
    ) -> None:
        summary = store_records(session, source, job, normalized.records)
        issues = list(normalized.issues)
        for record in summary.duplicates[:MAX_LISTED_DUPLICATES]:
            issues.append(
                Issue(
                    IssueSeverity.DUPLICATE,
                    "ALREADY_STORED",
                    f"{record.tag} {record.action.value.lower()} "
                    f"at {record.occurred_at:%Y-%m-%d %H:%M:%S} UTC is already stored.",
                    row_number=record.row_number,
                )
            )
        _save_issues(session, job, issues)
        job.accepted_records = summary.accepted
        job.duplicate_records += len(summary.duplicates)
        job.events_created = summary.events_created
        job.warning_count = sum(item.severity is IssueSeverity.WARNING for item in issues)
        job.first_record_at = normalized.records[0].occurred_at
        job.last_record_at = normalized.records[-1].occurred_at
        job.finished_at = utc_now()
        if issues:
            job.status = ImportStatus.COMPLETED_WITH_ISSUES


def _find_source(session: Session, name: str) -> DataSource | None:
    return session.scalar(select(DataSource).where(DataSource.name == name.strip()))


def _find_or_create_source(session: Session, name: str) -> DataSource:
    if not name.strip():
        raise IngestionError("Name the data source these records belong to.")
    if len(name.strip()) > MAX_SOURCE_NAME:
        raise IngestionError(f"Use a data source name of up to {MAX_SOURCE_NAME} characters.")
    source = _find_source(session, name)
    if source is None:
        source = DataSource(name=name.strip(), origin=DataOrigin.IMPORTED)
        session.add(source)
        session.flush()
    elif source.origin is not DataOrigin.IMPORTED:
        raise IngestionError(
            f'"{source.name}" holds {source.origin.label.lower()}. Imported files need a data '
            "source of their own so that simulated and real records never mix."
        )
    return source


def _last_import(session: Session, source_id: int, sha256: str) -> datetime | None:
    return session.scalar(
        select(ImportJob.finished_at)
        .where(
            ImportJob.data_source_id == source_id,
            ImportJob.file_sha256 == sha256,
            ImportJob.status != ImportStatus.FAILED,
        )
        .order_by(ImportJob.id.desc())
        .limit(1)
    )


def _save_issues(session: Session, job: ImportJob, issues: Iterable[Issue]) -> None:
    rows = [
        {
            "import_job_id": job.id,
            "row_number": issue.row_number,
            "severity": issue.severity,
            "code": issue.code,
            "field": issue.field,
            "message": issue.message,
            "raw_record": issue.raw_record,
        }
        for issue in issues
    ]
    if rows:
        session.execute(insert(ImportIssue), rows)
