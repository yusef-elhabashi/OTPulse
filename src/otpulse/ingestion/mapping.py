"""Suggest which source column feeds which canonical field."""

from __future__ import annotations

import re
from collections.abc import Sequence

from otpulse.ingestion.schema import FIELDS

ColumnMapping = dict[str, str]
"""Canonical field name -> source column name. Unmapped fields are absent."""


def _normalise(name: str) -> str:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return re.sub(r"[^a-z0-9]+", " ", spaced.lower()).strip()


def suggest_mapping(columns: Sequence[str]) -> ColumnMapping:
    """Match column names against each field's synonyms, best synonym first.

    Each source column is used at most once. The result is a proposal: the import page
    shows it for correction before anything is stored.
    """
    available = {_normalise(column): column for column in reversed(columns)}
    mapping: ColumnMapping = {}
    for spec in FIELDS:
        for synonym in (spec.name.replace("_", " "), *spec.synonyms):
            column = available.pop(_normalise(synonym), None)
            if column is not None:
                mapping[spec.name] = column
                break
    return mapping
