"""Insert many rows and learn their ids."""

from __future__ import annotations

from itertools import batched
from typing import Any

from sqlalchemy import insert
from sqlalchemy.orm import Session

_CHUNK = 1000
"""SQLAlchemy joins the answers of one call in quadratic time, so calls have to stay small."""


def insert_returning_ids(session: Session, model: Any, rows: list[dict[str, Any]]) -> list[int]:
    """Insert ``rows`` and return the new ids in the same order."""
    statement = insert(model).returning(model.id, sort_by_parameter_order=True)
    return [
        item_id
        for chunk in batched(rows, _CHUNK)
        for item_id in session.scalars(statement, list(chunk))
    ]
