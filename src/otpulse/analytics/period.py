"""Analysis periods."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from otpulse.errors import InputError


@dataclass(frozen=True, slots=True)
class Period:
    """A half-open time range: ``start`` is included, ``end`` is not."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise InputError("The period must end after it starts.")

    @property
    def length(self) -> timedelta:
        return self.end - self.start

    def previous(self) -> Period:
        """The equally long period immediately before this one."""
        return Period(self.start - self.length, self.start)

    def covered(self, first: datetime, horizon: datetime) -> Period | None:
        """The part of the period that the data covers, or None when there is none.

        A log with a single moment in it covers one second, so its record is still counted.
        """
        if first == horizon:
            horizon = first + timedelta(seconds=1)
        start, end = max(self.start, first), min(self.end, horizon)
        return Period(start, end) if end > start else None
