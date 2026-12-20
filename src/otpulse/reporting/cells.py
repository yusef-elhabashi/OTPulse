"""Make text from alarm logs safe to open in a spreadsheet."""

from __future__ import annotations

import re

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_ILLEGAL_IN_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def safe_text(value: str) -> str:
    """Prefix text that a spreadsheet would run as a formula with an apostrophe."""
    value = _ILLEGAL_IN_XML.sub(" ", value)
    return f"'{value}" if value.startswith(_FORMULA_START) else value
