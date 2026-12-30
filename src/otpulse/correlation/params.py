"""Correlation parameters. Titles and descriptions double as settings-page labels."""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CorrelationParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(True, title="Enabled")
    window_seconds: float = Field(
        120,
        gt=0,
        le=3600,
        title="Gap (seconds)",
        description="Longest pause between consecutive alarms of one group, and the time within "
        "which a follower must activate.",
    )
    max_span_minutes: float = Field(
        10,
        gt=0,
        le=1440,
        title="Longest group (minutes)",
        description="A longer upset is split into several groups.",
    )
    max_group_size: int = Field(
        10,
        ge=3,
        le=1000,
        title="Largest group (alarms)",
        description="A group with more different alarms is split into several groups.",
    )
    time_window_seconds: float = Field(
        30,
        gt=0,
        le=3600,
        title="Gap for time groups (seconds)",
        description="Stricter gap for alarms of one area that are grouped by time alone.",
    )
    min_occurrences: int = Field(
        3,
        ge=2,
        le=1000,
        title="Sequence occurrences",
        description="How often a sequence must occur before it counts as recurring.",
    )
    min_consistency: float = Field(
        0.6,
        gt=0,
        le=1,
        title="Sequence consistency",
        description="Share of the first alarm's activations that the follower must follow.",
    )
    min_lift: float = Field(
        2.0,
        ge=1,
        le=100,
        title="Better than chance by",
        description="The follower must follow this many times more often than chance alone "
        "would produce.",
    )
    candidate_strength: float = Field(
        0.5,
        ge=0,
        le=1,
        title="Candidate strength",
        description="Minimum strength before the first alarm of a group is named a potential "
        "root cause candidate.",
    )
    candidate_min_alarms: int = Field(
        3,
        ge=2,
        le=1000,
        title="Candidate size (alarms)",
        description="Fewest different alarms in a group before its first alarm can be named.",
    )
    candidate_max_unrelated: float = Field(
        0.5,
        ge=0,
        le=1,
        title="Unrelated alarms around a candidate",
        description="Largest share of alarms on unrelated equipment at the same time. Above it, "
        "the group may be a coincidence within a wider upset. 1 switches the check off.",
    )
    candidate_chance_weeks: float = Field(
        100,
        ge=0,
        le=1_000_000,
        title="Weeks between chance groups",
        description="Without a recurring sequence, a group is named only when coincidence would "
        "produce one like it less than once in this many weeks. 0 switches the check off.",
    )
    weight_closeness: float = Field(0.4, ge=0, le=1, title="Weight: closeness in time")
    weight_relation: float = Field(0.3, ge=0, le=1, title="Weight: shared equipment or area")
    weight_recurrence: float = Field(0.3, ge=0, le=1, title="Weight: recurrence")

    @model_validator(mode="after")
    def _weights_sum_to_one(self) -> Self:
        total = self.weight_closeness + self.weight_relation + self.weight_recurrence
        if abs(total - 1) > 0.001:
            raise ValueError("The three strength weights must add up to 1.")
        return self

    @model_validator(mode="after")
    def _candidates_fit(self) -> Self:
        if self.candidate_min_alarms > self.max_group_size:
            raise ValueError("The candidate size cannot be above the largest group.")
        return self
