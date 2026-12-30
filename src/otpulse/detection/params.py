"""Detection parameters.

Defaults follow rules of thumb that are widely used in alarm management practice. They are
starting points to tune per site, not compliance limits. Field titles and descriptions are
also the labels and help texts on the settings page.
"""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from otpulse.domain.enums import Priority, ThresholdMetric


class _Params(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(True, title="Enabled")

    def thresholds(self) -> dict[str, float | int | bool]:
        """The values a finding was judged against."""
        return self.model_dump(exclude={"enabled"})


class FloodParams(_Params):
    """Alarms arrive faster than an operator can handle them."""

    window_minutes: float = Field(
        10, gt=0, le=1440, title="Window (minutes)", description="Length of the trailing window."
    )
    start_count: int = Field(
        10,
        ge=2,
        le=10_000,
        title="Start at (alarms)",
        description="A flood starts when this many alarms activate within the window.",
    )
    end_count: int = Field(
        5,
        ge=1,
        le=10_000,
        title="End below (alarms)",
        description="It ends when the window holds fewer alarms than this.",
    )
    per_area: bool = Field(
        False,
        title="Evaluate each area separately",
        description="Off: one evaluation for the whole data source.",
    )
    dedup_minutes: float = Field(
        10,
        ge=0,
        le=1440,
        title="Count an alarm once per (minutes)",
        description="For the second, deduplicated count in each finding. The raw count still "
        "decides what is a flood. 0 counts every activation.",
    )

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end_count > self.start_count:
            raise ValueError("The end threshold cannot be above the start threshold.")
        return self

    def thresholds(self) -> dict[str, float | int | bool]:
        return self.model_dump(exclude={"enabled", "per_area", "dedup_minutes"})


class ChatteringParams(_Params):
    """One alarm switches on and off repeatedly in a short time."""

    window_seconds: float = Field(
        60, gt=0, le=86_400, title="Window (seconds)", description="Time span that is examined."
    )
    min_activations: int = Field(
        3,
        ge=2,
        le=1000,
        title="Activations",
        description="Activations of the same alarm within the window, each cleared in between.",
    )


class StandingParams(_Params):
    """An alarm stays active for so long that it no longer tells the operator anything."""

    min_hours: float = Field(
        24,
        gt=0,
        le=8760,
        title="Active for (hours)",
        description="Continuous active time, judged at the end of the available data.",
    )


class RepeatedParams(_Params):
    """One alarm keeps returning, too slowly to be chattering."""

    window_minutes: float = Field(
        60, gt=0, le=10_080, title="Window (minutes)", description="Time span that is examined."
    )
    min_occurrences: int = Field(
        5,
        ge=2,
        le=1000,
        title="Occurrences",
        description="Separate occurrences of the same alarm within the window.",
    )
    merge_seconds: float = Field(
        60,
        ge=0,
        le=3600,
        title="Merge within (seconds)",
        description="Activations this close together count as one occurrence, so chattering is "
        "not reported twice.",
    )


class BurstParams(_Params):
    """Several different alarms activate almost at once."""

    window_seconds: float = Field(
        60, gt=0, le=3600, title="Window (seconds)", description="Time span that is examined."
    )
    min_activations: int = Field(
        6, ge=2, le=10_000, title="Activations", description="Activations within the window."
    )
    min_distinct_alarms: int = Field(
        4,
        ge=1,
        le=10_000,
        title="Different alarms",
        description="How many different alarms must take part.",
    )


class DetectionParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    flood: FloodParams = FloodParams()
    chattering: ChatteringParams = ChatteringParams()
    standing: StandingParams = StandingParams()
    repeated: RepeatedParams = RepeatedParams()
    burst: BurstParams = BurstParams()


class ThresholdRuleSpec(BaseModel):
    """A user-defined rule. Filters left empty match every alarm."""

    model_config = ConfigDict(frozen=True)

    rule_id: int
    name: str = Field(min_length=1, max_length=120)
    metric: ThresholdMetric
    threshold: float = Field(gt=0)
    window_minutes: float | None = Field(None, gt=0, le=10_080)
    priority: Priority | None = None
    area: str | None = None
    equipment: str | None = None
    tag_contains: str | None = None
    severity: Priority = Priority.HIGH

    @model_validator(mode="after")
    def _window_present(self) -> Self:
        if self.metric is ThresholdMetric.ALARM_COUNT and self.window_minutes is None:
            raise ValueError("Counting alarms needs a time window.")
        return self
