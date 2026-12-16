"""Read model of Research -> Day review, plus the owner's per-setup feedback.

Prices are decimal strings (exact, as stored). R values are floats. Simulated results ignore
fees and funding; real results come from the Journal.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

Outcome = Literal["traded", "turned_down", "never_confirmed"]
Verdict = Literal["good_call", "bot_wrong"]
ChartTimeframe = Literal["5m", "15m", "30m", "1h", "4h", "1d"]


class DayReviewLadder(BaseModel):
    """The live ladder switches the simulation used (read from settings when computed)."""

    ladder_families: list[str]
    tp1_r: str
    nested_targets: str
    breakeven: bool
    runner_lookback_bars: int


class DayReviewSummary(BaseModel):
    setups: int
    reached_final_check: int
    traded: int
    turned_down: int
    never_confirmed: int
    all_eligible_simulated: int
    all_eligible_r: float = Field(
        description="Simulated R of every setup that reached the final check"
    )
    all_eligible_open: int
    coins: list[str]
    truncated: bool = Field(
        default=False,
        description="The day held more setup records than the review reads; only the earliest "
        "ones are shown (and counted here)",
    )
    setup_row_limit: int | None = Field(
        default=None, description="How many setup records the review reads at most"
    )


class DayReviewPlan(BaseModel):
    confirmed_at: datetime
    entry: str | None = Field(description="Detector entry; the simulation fills at market")
    stop: str
    targets: list[str]


class DayReviewMarker(BaseModel):
    kind: str = Field(description="pattern_start | impulse | pullback | confirmation")
    time: datetime
    price: str | None = None


class DayReviewReal(BaseModel):
    status: Literal["open", "closed"]
    r: float | None = Field(description="Journal R after fees; null while open or unknown")


class DayReviewTarget(BaseModel):
    label: str
    price: str
    fraction: str


class DayReviewSimEvent(BaseModel):
    kind: str = Field(description="entry | tp1 | tp2 | tp3 | stop | breakeven | trail | open")
    time: datetime
    price: str
    fraction: str


class DayReviewSim(BaseModel):
    status: Literal["closed", "open", "not_simulated"]
    reason: str | None = None
    entry: str | None = None
    entry_time: datetime | None = None
    stop: str | None = None
    targets: list[DayReviewTarget] = Field(default_factory=list)
    runner_fraction: str | None = None
    ladder_rule: str | None = None
    r: float | None = None
    exit_time: datetime | None = None
    last_price: str | None = None
    events: list[DayReviewSimEvent] = Field(default_factory=list)


class DayReviewFeedback(BaseModel):
    verdict: Verdict
    note: str | None = None
    updated_at: datetime


class DayReviewSetup(BaseModel):
    key: str
    symbol: str
    timeframe: str
    direction: str
    family: Literal["nested", "sfp", "d_line"]
    stage: str
    observed_at: datetime
    state: str
    outcome: Outcome
    reached_final_check: bool
    skip_reason: str | None = Field(description="Recorded reason code; the app shows plain words")
    gate: str | None
    duplicates: int
    plan: DayReviewPlan | None
    markers: list[DayReviewMarker]
    real: DayReviewReal | None
    sim: DayReviewSim | None
    feedback: DayReviewFeedback | None = None


class DayReviewGate(BaseModel):
    gate: str
    label: str
    refused: int
    simulated: int
    wins: int
    losses: int
    open: int
    total_r: float
    setup_keys: list[str]


class DayReviewResponse(BaseModel):
    """One UTC day. ``available`` is false until the worker has computed it; ``sample`` is
    true for a guest demo sandbox (synthetic data, never real)."""

    available: bool
    sample: bool
    day: date
    computed_at: datetime | None
    final: bool
    sim_version: str | None
    candle_source: str | None
    ladder: DayReviewLadder | None
    summary: DayReviewSummary | None
    setups: list[DayReviewSetup]
    what_if: list[DayReviewGate]


class DayReviewCandle(BaseModel):
    time: int = Field(description="Candle open, UTC epoch seconds")
    open: float
    high: float
    low: float
    close: float


class DayReviewCandles(BaseModel):
    symbol: str
    timeframe: ChartTimeframe
    source: str
    sample: bool
    candles: list[DayReviewCandle]


class DayReviewFeedbackWrite(BaseModel):
    day: date
    verdict: Verdict
    note: str | None = Field(default=None, max_length=280)
