"""What a log says about an alarm being suppressed, bypassed or under maintenance."""

from __future__ import annotations

from typing import NamedTuple

from otpulse.domain.enums import StandingClass

_WORDS = {
    "suppressed": "suppressed",
    "bypassed": "bypassed",
    "maintenance": "under maintenance",
    "out_of_service": "out of service",
}


class Inhibits(NamedTuple):
    """One flag per kind. None means that the log does not say, which is not the same as no."""

    suppressed: bool | None = None
    bypassed: bool | None = None
    maintenance: bool | None = None
    out_of_service: bool | None = None

    def merged(self, other: Inhibits) -> Inhibits:
        """Combine what two records of one alarm event say. A yes on either of them counts."""
        if other is NOT_STATED or other == self:
            return self
        return Inhibits(
            *(
                True if True in pair else False if False in pair else None
                for pair in zip(self, other, strict=True)
            )
        )

    def columns(self) -> dict[str, bool | None]:
        """The values by column name."""
        return dict(zip(FLAGS, self, strict=True))

    def words(self, value: bool) -> list[str]:
        """The kinds that the log answers with ``value``, in words."""
        return [_WORDS[name] for name, given in self.columns().items() if given is value]

    @property
    def classification(self) -> StandingClass:
        """Based on the flags alone. Duration and priority are never used to guess it."""
        if True in self:
            return StandingClass.MAINTENANCE
        return StandingClass.OPERATIONAL if False in self else StandingClass.UNKNOWN


FLAGS = Inhibits._fields
NOT_STATED = Inhibits()
