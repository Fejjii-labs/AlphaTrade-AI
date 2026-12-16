"""Read model of the weekly Loss review (Trades -> Stats). Read-only; no ids."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field


class LossReviewTally(BaseModel):
    """Counts over the losing and break-even trades of a group. ``*_known`` is the
    denominator: trades where the answer could be decided."""

    n: int
    net_r: float
    half_r_known: int
    half_r_reached: int
    half_r_positive: int
    swing_known: int
    swing_reached: int
    swing_positive: int
    original_stop_known: int
    original_stop_positive: int
    trend_known: int
    against_trend: int


class LossReviewGroup(BaseModel):
    name: str
    tally: LossReviewTally


class LossReviewTrade(BaseModel):
    exit_time: datetime
    coin: str
    direction: str
    strategy_family: str
    timeframe: str
    outcome: str = Field(description="loss or breakeven")
    net_r: float = Field(description="R after estimated taker fees")
    best_r: float | None = None
    reached_half_r: bool | None = None
    trend: str = Field(description="with, against or unknown (4h trend at entry)")
    vol_percentile: int | None = None
    swing_what_if_positive: bool | None = None
    half_r_what_if_positive: bool | None = None
    original_stop_what_if_positive: bool | None = None
    sentence: str


class LossReviewResponse(BaseModel):
    available: bool = Field(description="False for guest sandboxes, which are never reviewed.")
    week_start: date
    week_end: date
    headline: str
    overall: LossReviewTally
    by_strategy: list[LossReviewGroup]
    by_timeframe: list[LossReviewGroup]
    by_coin: list[LossReviewGroup]
    trades: list[LossReviewTrade]
