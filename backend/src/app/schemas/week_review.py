"""Read model of Research -> Week review: the week's trades, the "what if" numbers per trade,
the week summary and the owner's conclusions.

Prices are decimal strings. R values are floats. "What if" numbers ignore fees and funding.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.db.research_week_review import NOTE_MAX

TradeKind = Literal["bot", "hand"]


class WeekTarget(BaseModel):
    label: str
    price: str


class WeekFill(BaseModel):
    kind: str = Field(description="tp1 | tp2 | tp3 | stop | runner_stop | exit")
    time: datetime
    price: str


class WeekWhatIfTarget(BaseModel):
    label: str
    price: str
    r: float = Field(description="Distance of the target from the entry, in R")
    reached: Literal["during", "after_exit", "not_reached"]
    reached_at: datetime | None = None


class WeekAfterExit(BaseModel):
    candles: int = Field(description="Trigger candles available after the exit (at most N)")
    complete: bool = Field(description="All N candles exist yet")
    best_r: float | None = Field(description="Best price after the exit, in R from the entry")
    worst_r: float | None = Field(description="Worst price after the exit, in R from the entry")


class WeekWiderStop(BaseModel):
    status: Literal[
        "found",
        "closed_before_stop",
        "no_target",
        "tp1_reached_before_exit",
        "tp1_not_reached",
    ]
    stop_r: float | None = None
    stop_price: str | None = None
    tp1_r_at_wider_stop: float | None = None
    tp1_r_at_planned_stop: float | None = None


class WeekWhatIf(BaseModel):
    status: Literal["ok", "unavailable"]
    reason: str | None = None
    mfe_r: float | None = Field(default=None, description="Best move in favour, in R")
    mae_r: float | None = Field(
        default=None, description="Worst move against it before TP1 or the exit, in R (<= 0)"
    )
    targets: list[WeekWhatIfTarget] = Field(default_factory=list)
    after_exit: WeekAfterExit | None = None
    wider_stop: WeekWiderStop | None = None
    ran_further_r: float | None = Field(
        default=None, description="Winners: how much further price ran after the final exit, in R"
    )


class WeekTrade(BaseModel):
    key: str = Field(description="Stable key for the page; never shown")
    kind: TradeKind
    symbol: str
    direction: Literal["long", "short"]
    strategy: str
    timeframe: str
    status: Literal["open", "closed"]
    entry_time: datetime
    entry_price: str
    stop: str | None
    targets: list[WeekTarget]
    exit_time: datetime | None
    exit_price: str | None
    exit_reason: str | None
    r: float | None = Field(description="Result in R: net P&L over planned risk, else price move")
    net_pnl: str | None
    fills: list[WeekFill]
    what_if: WeekWhatIf | None


class WeekBucket(BaseModel):
    trades: int
    wins: int
    losses: int
    open: int
    total_r: float
    net_pnl: str | None


class WeekGroup(WeekBucket):
    name: str


class WeekSummary(WeekBucket):
    analysed: int
    avg_mfe_r: float | None
    avg_mae_r: float | None
    losers_analysed: int
    losers_never_in_profit: int
    losers_in_profit_then_reversed: int
    by_strategy: list[WeekGroup]
    by_coin: list[WeekGroup]


class WeekNote(BaseModel):
    text: str
    updated_at: datetime | None = None


class WeekReviewResponse(BaseModel):
    """One UTC week. ``available`` is false for an organization that is not the bot's;
    ``sample`` is true for a guest demo sandbox (synthetic data, never real)."""

    available: bool
    sample: bool
    week_start: date
    week_end: date
    include_hand: bool
    computed_at: datetime | None
    candle_source: str | None
    after_exit_candles: int = Field(description="N: trigger candles read after each exit")
    sim_version: str | None
    trades: list[WeekTrade]
    summary: WeekSummary | None
    candle_limit_skipped: int = Field(
        default=0, description="Trades left without candle numbers (too many candles this week)"
    )
    truncated: bool = Field(default=False, description="More trades than the page reads")
    note: WeekNote


class WeekNoteWrite(BaseModel):
    week_start: date
    text: str = Field(max_length=NOTE_MAX)
