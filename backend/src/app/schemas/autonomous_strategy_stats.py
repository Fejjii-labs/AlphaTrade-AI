"""Read-only per-strategy trade stats for the Autonomous Trading page."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import JournalDashboardScope


class StrategyTradeStats(BaseModel):
    """Journal-trade totals for one strategy (or for trades with no strategy)."""

    model_config = ConfigDict(extra="forbid")

    # Filled and closed trades only (cancelled / unfilled orders are not trades).
    closed_trades: int = 0
    wins: int = 0
    losses: int = 0
    breakeven: int = 0
    # wins / (wins + losses), the same definition as the Dashboard and Trades -> Stats;
    # None until a trade has a win or a loss.
    win_rate: float | None = None
    # None when no counted trade has a recorded net P&L (never shown as zero).
    net_pnl: Decimal | None = None
    open_positions: int = 0
    last_trade_at: datetime | None = None


class StrategyStatsRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_id: UUID
    name: str
    setup_type: str
    enabled: bool
    paper_eligible: bool
    # True when this is the strategy saved in the autonomous bot settings.
    bot_selected: bool
    # Newest scanner detection for this strategy's setup type (organization scope).
    last_setup_at: datetime | None = None
    stats: StrategyTradeStats


class AutonomousStrategyStatsView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategies: list[StrategyStatsRow] = Field(default_factory=list)
    # Journal trades with no linked strategy, or linked to a strategy the caller
    # does not own in this organization (deleted/foreign), so totals still add up.
    unattributed: StrategyTradeStats
    # Account scope the figures are for (same scopes as the Dashboard calendar).
    scope: JournalDashboardScope = JournalDashboardScope.DEMO
    # Journal sources left out of every total.
    excluded_sources: list[str] = Field(default_factory=list)
    # Allowlist of journal sources counted in the totals.
    counted_sources: list[str] = Field(default_factory=list)
