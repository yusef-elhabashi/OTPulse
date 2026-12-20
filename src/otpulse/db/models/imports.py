"""Import history and everything an import could not accept."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from otpulse.db.base import Base, utc_now
from otpulse.db.models.assets import DataSource
from otpulse.db.types import enum_column
from otpulse.domain.enums import ImportKind, ImportStatus, IssueSeverity


class ImportJob(Base):
    __tablename__ = "import_jobs"
    __table_args__ = (
        Index("ix_import_jobs_data_source_id", "data_source_id"),
        Index("ix_import_jobs_file_sha256", "file_sha256"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    data_source_id: Mapped[int] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"))
    kind: Mapped[ImportKind] = mapped_column(enum_column(ImportKind, "kind"))
    status: Mapped[ImportStatus] = mapped_column(enum_column(ImportStatus, "status"))
    file_name: Mapped[str | None] = mapped_column(String(255))
    file_format: Mapped[str | None] = mapped_column(String(16))
    file_sha256: Mapped[str | None] = mapped_column(String(64))
    mapping: Mapped[dict[str, Any] | None]
    options: Mapped[dict[str, Any] | None]
    total_rows: Mapped[int] = mapped_column(default=0)
    accepted_records: Mapped[int] = mapped_column(default=0)
    rejected_rows: Mapped[int] = mapped_column(default=0)
    duplicate_records: Mapped[int] = mapped_column(default=0)
    warning_count: Mapped[int] = mapped_column(default=0)
    events_created: Mapped[int] = mapped_column(default=0)
    first_record_at: Mapped[datetime | None]
    last_record_at: Mapped[datetime | None]
    started_at: Mapped[datetime] = mapped_column(default=utc_now)
    finished_at: Mapped[datetime | None]
    username: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)

    data_source: Mapped[DataSource] = relationship()


class ImportIssue(Base):
    """A rejected row, a warning or a duplicate, with the source row kept as evidence."""

    __tablename__ = "import_issues"
    __table_args__ = (Index("ix_import_issues_import_job_id", "import_job_id", "severity"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    import_job_id: Mapped[int] = mapped_column(ForeignKey("import_jobs.id", ondelete="CASCADE"))
    row_number: Mapped[int | None]
    severity: Mapped[IssueSeverity] = mapped_column(enum_column(IssueSeverity, "severity"))
    code: Mapped[str] = mapped_column(String(48))
    field: Mapped[str | None] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    raw_record: Mapped[dict[str, Any] | None]
