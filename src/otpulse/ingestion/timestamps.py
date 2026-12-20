"""Strict timestamp parsing.

Only complete, recognisable date-times are accepted. A permissive parser would turn "10"
into the tenth of the current month, and a wrong time is worse than a rejected row.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

import pandas as pd

from otpulse.errors import InputError


class DateOrder(StrEnum):
    """How dates such as 03/04/2026 are read."""

    AUTO = "AUTO"
    DAY_FIRST = "DAY_FIRST"
    MONTH_FIRST = "MONTH_FIRST"


_ISO = (
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d{1,9})?)?"
    r"(?:\s?(?:Z|[+-]\d{2}:?\d{2}))?$"
)
_OFFSET = r"(?:Z|[+-]\d{2}:?\d{2})$"
_EPOCH = r"^\d{10}(?:\d{3})?$"
_CLOCKS = ("%H:%M:%S", "%H:%M:%S.%f", "%H:%M", "%I:%M:%S %p", "%I:%M %p")
_DAY_FIRST = ("%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y")
_MONTH_FIRST = ("%m/%d/%Y", "%m.%d.%Y", "%m-%d-%Y")
_FIXED = ("%Y/%m/%d", "%d-%b-%Y", "%d %b %Y")


@dataclass(slots=True)
class ParsedTimes:
    """UTC times (NaT where unreadable) and the rows that needed an assumption."""

    utc: pd.Series
    ambiguous_order: bool = False
    repeated_hour: list[int] = field(default_factory=list)
    skipped_hour: list[int] = field(default_factory=list)


def parse_times(
    values: pd.Series, timezone: str, order: DateOrder, custom_format: str | None = None
) -> ParsedTimes:
    """Parse text timestamps. ``values`` must have a default integer index."""
    text = values.str.strip()
    utc = pd.Series(pd.NaT, index=text.index, dtype="datetime64[ns, UTC]")
    naive = pd.Series(pd.NaT, index=text.index, dtype="datetime64[ns]")
    ambiguous_order = False

    if custom_format:
        with_offset = "%z" in custom_format
        try:
            parsed = pd.to_datetime(text, format=custom_format, errors="coerce", utc=with_offset)
        except ValueError as error:
            raise InputError(f'"{custom_format}" is not a valid timestamp format.') from error
        if with_offset:
            return ParsedTimes(parsed.astype("datetime64[ns, UTC]"))
        naive = parsed.astype("datetime64[ns]")
    else:
        iso = text.str.match(_ISO)
        has_offset = iso & text.str.contains(_OFFSET, regex=True)
        if has_offset.any():
            utc[has_offset] = pd.to_datetime(
                text[has_offset], format="ISO8601", errors="coerce", utc=True
            ).astype("datetime64[ns, UTC]")
        local = iso & ~has_offset
        if local.any():
            naive[local] = pd.to_datetime(text[local], format="ISO8601", errors="coerce").astype(
                "datetime64[ns]"
            )
        epoch = text.str.match(_EPOCH)
        if epoch.any():
            numbers = text[epoch].astype("int64")
            millis = numbers.where(text[epoch].str.len() == 13, numbers * 1000)
            utc[epoch] = pd.to_datetime(millis, unit="ms", utc=True).astype("datetime64[ns, UTC]")
        rest = ~iso & ~epoch & (text != "")
        if rest.any():
            naive[rest], ambiguous_order = _parse_regional(text[rest], order)

    result = ParsedTimes(utc, ambiguous_order)
    _localise(naive, timezone, result)
    return result


def _parse_regional(text: pd.Series, order: DateOrder) -> tuple[pd.Series, bool]:
    if order is not DateOrder.AUTO:
        dates = _DAY_FIRST if order is DateOrder.DAY_FIRST else _MONTH_FIRST
        return _try_formats(text, (*_FIXED, *dates)), False
    day_first = _try_formats(text, (*_FIXED, *_DAY_FIRST))
    month_first = _try_formats(text, (*_FIXED, *_MONTH_FIRST))
    if month_first.notna().sum() > day_first.notna().sum():
        return month_first, False
    tied = month_first.notna().sum() == day_first.notna().sum()
    return day_first, bool(tied and (day_first.dropna() != month_first.dropna()).any())


def _try_formats(text: pd.Series, dates: tuple[str, ...]) -> pd.Series:
    parsed = pd.Series(pd.NaT, index=text.index, dtype="datetime64[ns]")
    for date_format in dates:
        for clock in _CLOCKS:
            missing = parsed.isna()
            if not missing.any():
                return parsed
            parsed[missing] = pd.to_datetime(
                text[missing], format=f"{date_format} {clock}", errors="coerce"
            ).astype("datetime64[ns]")
    return parsed


def _localise(naive: pd.Series, timezone: str, result: ParsedTimes) -> None:
    """Attach the timezone, noting local times that occur twice or not at all."""
    present = naive.dropna()
    if present.empty:
        return
    try:
        strict = present.dt.tz_localize(timezone, ambiguous="NaT", nonexistent="NaT")
    except (KeyError, ValueError, OSError) as error:
        raise InputError(f'"{timezone}" is not a known timezone.') from error
    unclear = strict.isna()
    if unclear.any():
        first = present[unclear].dt.tz_localize(
            timezone, ambiguous=[True] * int(unclear.sum()), nonexistent="NaT"
        )
        result.repeated_hour = list(first[first.notna()].index)
        result.skipped_hour = list(first[first.isna()].index)
        strict[unclear] = present[unclear].dt.tz_localize(
            timezone, ambiguous=[True] * int(unclear.sum()), nonexistent="shift_forward"
        )
    result.utc[present.index] = strict.dt.tz_convert("UTC").astype("datetime64[ns, UTC]")
