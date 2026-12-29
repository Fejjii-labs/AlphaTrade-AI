"""Read-only view of the limits the demo bot actually trades under, in percent of equity."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field

from app.schemas.common import StrictModel


class TradingLimitsOverview(StrictModel):
    # True for a guest demo sandbox: fixed sample values, never a real account.
    is_sample: bool = False
    # demo_v2: the BloFin demo bot's own settings and ledger. legacy: risk model v2
    # is off or this is not the demo bot's organization, so only the book stop applies.
    risk_model: Literal["demo_v2", "legacy"] = "legacy"
    # True when this workspace is the one the BloFin practice (demo) account belongs to.
    practice_account_linked: bool = False
    # True only for the configured risk owner, the one person the bot's risk row
    # accepts edits from (PUT /risk-policy/demo-bot-settings refuses everyone else).
    can_edit_risk: bool = False
    # Newest demo venue equity the worker stored, and when it read it.
    equity: Decimal | None = None
    equity_as_of: datetime | None = None
    equity_source: Literal["blofin_demo", "sample"] | None = None
    equity_stale: bool = False
    # Equity at 00:00 UTC and the change since (open positions included).
    day_start_equity: Decimal | None = None
    pnl_today: Decimal | None = None
    pnl_today_percent: Decimal | None = None
    risk_per_trade_percent: Decimal | None = None
    grade_risk_overrides: dict[str, Decimal] = Field(default_factory=dict)
    grades_gate_entries: bool = False
    # SFP forward test trades at this (smaller) percent; None when SFP is off.
    sfp_risk_percent: Decimal | None = None
    # D-line half size trades at this (smaller) percent; None when not configured.
    dline_risk_percent: Decimal | None = None
    # Enforced: a new trade is refused when used + its own risk would pass the budget.
    daily_loss_budget_percent: Decimal | None = None
    # Today's realized losses plus risk reserved by open trades, and the same in
    # percent of equity.
    daily_loss_used: Decimal | None = None
    daily_loss_used_percent: Decimal | None = None
    daily_budget_reached: bool | None = None
    # The claim check's own rule: False when used + one full trade's risk would
    # pass the budget, so a full-size trade would be refused now.
    room_for_full_trade: bool | None = None
    # Equity drop from the day's start that switches the kill switch on.
    kill_switch_threshold_percent: Decimal | None = None
    kill_switch_basis: Literal["demo_equity", "simulator_books"] = "simulator_books"
    kill_switch_tripped_today: bool = False
    # ACCOUNT_EQUITY_STOP_THRESHOLD_PERCENT: the stop on the paper simulator's books.
    simulator_equity_stop_percent: Decimal
    limitations: list[str] = Field(default_factory=list)
