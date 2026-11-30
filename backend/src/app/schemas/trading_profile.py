"""Trading profile read model: how the owner trades and decides (28 Nov 2026)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class RStat(BaseModel):
    """Outcomes in R. ``average_r`` / ``win_rate`` stay null below ``min_sample``."""

    count: int = Field(description="Outcomes measured in R (the sample size).")
    enough: bool = Field(description="True when count reaches the minimum sample.")
    average_r: float | None = None
    win_rate: float | None = Field(default=None, description="Share above 0R, 0..1.")


class ReasonOutcome(BaseModel):
    reason: str
    label: str
    skipped: int
    outcome: RStat


class Bucket(BaseModel):
    """Take/Skip calls for one coin, direction or level type."""

    key: str
    label: str
    taken: int
    skipped: int


class CodeCount(BaseModel):
    code: str
    label: str
    count: int


class SfpProfile(BaseModel):
    """The owner's "would you have taken it?" ratings; skip reasons and notes are legacy."""

    alerted: int
    taken: int = Field(description="Setups rated Take.")
    skipped: int = Field(description="Setups rated Skip.")
    unanswered: int
    real_outcomes: int = Field(description="Rated setups whose outcome is a real demo trade.")
    notes: int
    taken_outcome: RStat
    skipped_outcome: RStat
    skip_reasons: list[ReasonOutcome]
    coins: list[Bucket]
    directions: list[Bucket]
    levels: list[Bucket]


class HandProfile(BaseModel):
    closed: int
    decided: int = Field(description="Closed trades with a win/loss/breakeven result.")
    win_rate: float | None = Field(default=None, description="Null below the minimum sample.")
    outcome: RStat = Field(description="R from entry, exit and planned stop.")
    review_codes: list[CodeCount]
    sfp_trades: int
    sfp_levels: list[CodeCount]


class TradingProfile(BaseModel):
    """Computed from recorded data on read. Read-only; no model call."""

    generated_at: datetime
    min_sample: int
    sfp: SfpProfile
    hand: HandProfile
    bot_reviewed: int
    bot_review_codes: list[CodeCount]
    accepted_lessons: int
    lessons: list[str] = Field(description="Most recent accepted lessons, shortened.")
    lines: list[str] = Field(description="The same figures in plain words.")
