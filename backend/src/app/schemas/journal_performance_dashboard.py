"""Journal performance dashboard contract — calendar, curve, and score read model.

Deterministic, record-only aggregates over the caller's CLOSED canonical
``journal_trades``. ``None`` means "not computable from recorded data" and is
never reported as zero. No field here is estimated, fetched, or sampled.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import Field

from app.schemas.common import JournalDashboardScope as JournalDashboardScope  # re-export
from app.schemas.common import JournalTradeSource, StrictModel
from app.schemas.journal_statistics import SampleConfidence


class JournalDashboardFilters(StrictModel):
    """Filters echoed back so the response is self-describing."""

    scope: JournalDashboardScope
    scope_label: str = Field(description='Display label, e.g. "Demo trades (BloFin demo)".')
    date_from: date | None = None
    date_to: date | None = None
    timezone: str
    source: JournalTradeSource | None = Field(
        default=None, description="Optional single-source narrowing inside the scope."
    )
    included_sources: list[JournalTradeSource] = Field(
        default_factory=list,
        description="Sources the scope reads; venue-split sources are filtered further.",
    )


class JournalDashboardSummary(StrictModel):
    """Headline KPIs over the filtered closed trades."""

    trade_count: int = 0
    pnl_sample_count: int = 0
    pnl_trade_coverage: str | None = None
    # Closed trades whose P&L is pending from BloFin (no recorded net PnL). They
    # count as trades but are in no P&L figure; P&L is never derived from prices.
    pnl_pending_count: int = 0
    wins: int = 0
    losses: int = 0
    breakeven: int = 0
    # wins / (wins + losses); breakevens excluded. Counts and average win/loss share
    # one classifier (net-PnL sign when recorded, else the recorded result).
    win_rate: float | None = None
    net_pnl: Decimal | None = None
    # Liquidated closes. Net P&L, win rate and the other figures still include them; the
    # exclusion figure is set only when the count is above 0.
    liquidation_count: int = 0
    liquidation_net_pnl: Decimal | None = None
    full_margin_loss_count: int = 0
    full_margin_loss_net_pnl: Decimal | None = None
    # Net P&L without liquidations and full-margin losses; set only when either count is above 0.
    net_pnl_excluding_liquidations: Decimal | None = None
    gross_profit: Decimal | None = None
    gross_loss: Decimal | None = None  # negative or zero
    profit_factor: float | None = None  # None without losing trades
    average_win: Decimal | None = None
    average_loss: Decimal | None = None  # negative
    win_loss_ratio: float | None = None  # avg win / |avg loss|
    # Net PnL per closed trade with recorded PnL:
    # (win% x avg win) - (loss% x |avg loss|) = net PnL / pnl_sample_count,
    # with win%/loss% over the PnL sample (breakevens count in the denominator).
    expectancy: Decimal | None = None


class JournalDashboardDayTrade(StrictModel):
    """One closed trade on a calendar day, for the day's hover list."""

    trade_id: uuid.UUID
    coin: str
    direction: str
    strategy: str | None = None
    timeframe: str
    result: str
    net_pnl: Decimal | None = None
    r_multiple: Decimal | None = None
    exit_reason: str | None = None


class JournalDashboardDay(StrictModel):
    """One local calendar day with at least one closed trade."""

    date: date
    net_pnl: Decimal | None = None  # None when no trade that day recorded PnL
    trade_count: int
    wins: int
    losses: int
    breakeven: int
    win_rate: float | None = None
    pnl_pending_count: int = 0  # trades that day whose P&L is pending from BloFin
    trades: list[JournalDashboardDayTrade] = Field(default_factory=list)  # oldest first, capped


class JournalDashboardCurvePoint(StrictModel):
    """End-of-day cumulative net PnL (days with recorded PnL only)."""

    date: date
    daily_net_pnl: Decimal
    cumulative_net_pnl: Decimal


class JournalDashboardRisk(StrictModel):
    """Drawdown family over the per-trade cumulative net PnL curve (baseline 0)."""

    max_drawdown: Decimal | None = None  # positive magnitude; 0 when never below a peak
    recovery_factor: float | None = None  # net PnL / max drawdown; None without drawdown
    # 1 - (largest winning day / sum of winning days); None with < 2 winning days.
    consistency: float | None = None
    winning_days: int = 0
    losing_days: int = 0


class JournalDashboardScoreComponent(StrictModel):
    """One radar axis, normalized 0-100 against a configured target."""

    key: str
    label: str
    value: float | None = None  # raw metric value (ratio/fraction)
    score: float | None = Field(default=None, ge=0, le=100)
    target: float | None = None
    note: str | None = None


class JournalDashboardScore(StrictModel):
    """Equal-weight mean of the computable components.

    ``overall`` is None when no component is computable or when sample
    confidence is insufficient (< 5 closed trades); components stay populated.
    """

    overall: float | None = Field(default=None, ge=0, le=100)
    components: list[JournalDashboardScoreComponent]
    missing_components: list[str] = Field(default_factory=list)


class JournalPerformanceDashboardResponse(StrictModel):
    filters: JournalDashboardFilters
    summary: JournalDashboardSummary
    days: list[JournalDashboardDay]
    cumulative: list[JournalDashboardCurvePoint]
    risk: JournalDashboardRisk
    score: JournalDashboardScore
    confidence: SampleConfidence
    truncated: bool
    max_rows: int
    # Local date of the oldest trade in the capped (newest-first) window; set
    # only when truncated, so earlier trades in range are not counted.
    oldest_covered_date: date | None = None
    # OPEN trades in scope and range. Realised P&L from their partial exits is
    # not recorded on journal_trades, so it is not in any figure until close.
    open_trades_excluded: int = 0
    warnings: list[str] = Field(default_factory=list)
    generated_at: datetime
