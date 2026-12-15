"""Open-trade facts for the Telegram brain: price, P&L, R, take-profits, stop, age.

The figures are the Dashboard's own (``services.dashboard.open_positions``), read from
saved rows only (no BloFin call). They are formatted here as the snapshot formats money
(cents) and R (2 decimals), so the brain quotes numbers instead of doing arithmetic; its
replies are checked against the snapshot. A figure that cannot be read is left out and an
``unavailable`` note says why in plain words. Read-only and best-effort. The result is
cached briefly because the snapshot is built for every message.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.schemas.dashboard_open_positions import OpenPosition

logger = structlog.get_logger(__name__)

CACHE_SECONDS = 20.0
MAX_TRADES = 12
_CENT = Decimal("0.01")

OpenTradesSource = Callable[[], list[dict[str, Any]]]


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _signed(value: Decimal) -> str:
    """Two decimals with an explicit sign ("+945.12", "-12.30", "0.00")."""

    amount = value.quantize(_CENT, rounding=ROUND_HALF_EVEN)
    text = format(abs(amount), "f")
    if amount > 0:
        return "+" + text
    return "-" + text if amount < 0 else text


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def time_in_trade(opened_at: datetime, now: datetime) -> str:
    """ "7 days 4 hours", "5 hours 12 minutes", "12 minutes" (never negative)."""

    minutes = max(int((_utc(now) - _utc(opened_at)).total_seconds() // 60), 0)
    days, rest = divmod(minutes, 1440)
    hours, mins = divmod(rest, 60)

    def unit(count: int, name: str) -> str:
        return f"{count} {name}{'' if count == 1 else 's'}"

    if days:
        return unit(days, "day") + (f" {unit(hours, 'hour')}" if hours else "")
    if hours:
        return unit(hours, "hour") + (f" {unit(mins, 'minute')}" if mins else "")
    return unit(mins, "minute")


def live_facts(position: OpenPosition, *, coin: str, now: datetime) -> dict[str, Any]:
    """The computed facts for one open trade, from the Dashboard's figures."""

    facts: dict[str, Any] = {"strategy": position.strategy}
    if position.opened_at is not None:
        facts["opened_at_utc"] = _utc(position.opened_at).strftime("%Y-%m-%d %H:%M")
        facts["time_in_trade"] = time_in_trade(position.opened_at, now)
    if position.stop_price is not None:
        facts["stop"] = _plain(position.stop_price)
        facts["stop_moved"] = position.stop_moved
    if position.quantity is not None:
        facts["remaining_size"] = _plain(position.quantity)
    if position.realized_pnl is not None:
        facts["realized_pnl_usd"] = _signed(position.realized_pnl)
    if position.targets:
        facts["take_profits_filled"] = [t.label for t in position.targets if t.status == "filled"]
        part = [t.label for t in position.targets if t.status == "partial"]
        if part:
            facts["take_profits_partly_filled"] = part

    reasons: list[str] = []
    price = position.price
    if price.value is None or price.stale or position.unrealized_pnl is None:
        reasons.append(
            f"no fresh price for {coin} right now, so profit, loss and R cannot be given"
        )
    else:
        facts["current_price"] = _plain(price.value)
        if price.as_of is not None:
            facts["price_read_at_utc"] = _utc(price.as_of).strftime("%Y-%m-%d %H:%M")
        pnl = position.unrealized_pnl
        facts["unrealized_pnl_usd"] = _signed(pnl)
        facts["state"] = "winning" if pnl > 0 else "losing" if pnl < 0 else "flat"
        if position.unrealized_pnl_percent is not None:
            facts["move_from_entry_percent"] = _signed(position.unrealized_pnl_percent)
        if position.unrealized_r is not None:
            facts["r_so_far"] = _signed(position.unrealized_r)
        else:
            reasons.append("no planned risk is recorded for this trade, so R cannot be given")
    if reasons:
        facts["unavailable"] = "; ".join(reasons)
    return facts


REF_KEY = "_journal_trade_id"


def read_open_trades(
    session: Session, settings: Settings, *, organization_id: UUID, now: datetime
) -> list[dict[str, Any]]:
    """Open trades of the BloFin demo (practice) account only: Journal trades whose
    execution belongs to the governed demo account, each with the Dashboard's live figures.
    Paper, other-account or hand-placed trades are never shown as "your trades"."""

    from app.db.models import ExecutionCommand, JournalTrade
    from app.schemas.common import JournalTradeStatus

    try:
        demo_org = UUID(settings.governed_blofin_demo_organization_id)
        demo_account = UUID(settings.governed_blofin_demo_account_id)
    except (TypeError, ValueError):
        return []
    if demo_org != organization_id:
        return []
    rows = list(
        session.scalars(
            select(JournalTrade)
            .join(ExecutionCommand, ExecutionCommand.id == JournalTrade.execution_lifecycle_id)
            .where(
                JournalTrade.organization_id == organization_id,
                JournalTrade.status == JournalTradeStatus.OPEN,
                JournalTrade.entry_price.is_not(None),
                ExecutionCommand.organization_id == organization_id,
                ExecutionCommand.account_id == demo_account,
            )
            .order_by(JournalTrade.entry_time.desc())
            .limit(MAX_TRADES)
        )
    )
    positions: dict[UUID, OpenPosition] | None = None
    if rows:
        try:
            from app.telegram_trade_instructions.control_status import read_open_positions

            view = read_open_positions(
                session,
                settings,
                organization_id=organization_id,
                user_id=UUID(settings.governed_blofin_demo_user_id),
            )
            positions = {item.trade_id: item for item in view.items}
        except Exception:
            logger.warning("telegram_conversation_open_trade_figures_failed", exc_info=True)
    trades: list[dict[str, Any]] = []
    for row in rows:
        coin = row.symbol.split("-")[0].split("/")[0].removesuffix("USDT")
        trade: dict[str, Any] = {
            REF_KEY: row.id,  # server-side only: the snapshot moves it out of the model data
            "coin": coin,
            "side": getattr(row.direction, "value", str(row.direction)),
            "entry": None if row.entry_price is None else _plain(row.entry_price),
            "stop": None if row.planned_stop_price is None else _plain(row.planned_stop_price),
        }
        if row.timeframe and row.timeframe != "manual":
            trade["timeframe"] = row.timeframe
        position = positions.get(row.id) if positions is not None else None
        if position is None:
            trade["unavailable"] = (
                f"the live figures for this {coin} trade could not be read right now"
            )
        else:
            trade.update(live_facts(position, coin=coin, now=now))
        trades.append(trade)
    return trades


def open_trades_source(
    session_factory: sessionmaker[Session],
    organization_id: UUID,
    settings: Settings,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    monotonic: Callable[[], float] = time.monotonic,
) -> OpenTradesSource:
    cached: list[tuple[float, list[dict[str, Any]]]] = []

    def read() -> list[dict[str, Any]]:
        tick = monotonic()
        if cached and tick - cached[0][0] < CACHE_SECONDS:
            return cached[0][1]
        with session_factory() as session:
            trades = read_open_trades(
                session, settings, organization_id=organization_id, now=clock()
            )
        cached[:] = [(tick, trades)]
        return trades

    return read
