"""Audit trail. Entries are added and read; the application offers no way to change them."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from otpulse.db.models import AuditLog


def record(
    session: Session,
    username: str | None,
    action: str,
    target: str | None = None,
    *,
    succeeded: bool = True,
    details: dict[str, Any] | None = None,
) -> None:
    """Add one entry in the caller's transaction. Never pass secrets in ``details``."""
    session.add(
        AuditLog(
            username=username and username[:64],
            action=action,
            target=target and target[:255],
            succeeded=succeeded,
            details=details,
        )
    )


def list_entries(
    session: Session, *, limit: int = 500, action: str = "", username: str = ""
) -> list[AuditLog]:
    """Newest entries first, optionally for one action prefix or user."""
    query = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if action:
        query = query.where(AuditLog.action.startswith(action, autoescape=True))
    if username:
        query = query.where(AuditLog.username == username)
    return list(session.scalars(query))
