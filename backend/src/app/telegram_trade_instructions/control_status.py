"""Read-only status replies for the owner's Telegram chat. Database reads only.

- Open positions: the dashboard open-positions service itself
  (``services.dashboard.open_positions``), so every figure matches the dashboard:
  entry, current price, P&L in %, $ and R, stop and the next open target.
- P&L today (UTC): realised = demo trades closed today (net, else gross) plus
  partial exits filled today on trades still open; unrealised = the open positions'
  unrealised $. The % is of today's starting demo equity.
- Daily budget: today's drawdown of demo equity from its 00:00 UTC baseline against
  the daily stop (``bot_risk_settings.daily_stop_pct``, at most 5%), the same figures
  the account equity stop trips the kill switch on.
- Kill switch: the global flag or the organization's kill switch row.
- Watched coins and the price source (Binance, or Bybit as failover) from the
  watcher's saved market monitor rows.

Plain text, no ids; dollars next to every R.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.models import (
    AccountRiskAccountingState,
    BotRiskSettings,
    ExecutionCommand,
    JournalTrade,
    KillSwitchState,
    TradePlanRevision,
)
from app.db.position_exit_events import PositionExitEventRow
from app.schemas.common import JournalTradeSource, JournalTradeStatus, MembershipRole
from app.schemas.dashboard_open_positions import DashboardOpenPositions, OpenPosition
from app.security.tenant import TenantContext

_CENT = Decimal("0.01")
_MANUAL_SOURCES = (
    JournalTradeSource.BLOFIN_DEMO_MANUAL,
    JournalTradeSource.MANUAL_DEMO_TEST,
    JournalTradeSource.MANUAL,
)
_SOURCE_NAMES = {
    "binance_usdm_futures_public": "Binance",
    "bybit_usdt_perpetual_public": "Bybit",
    "replay_fixture": "replay data",
}


@dataclass(frozen=True, slots=True)
class DayPnl:
    realised: Decimal
    unrealised: Decimal
    start_equity: Decimal | None
    budget_used_percent: Decimal | None
    daily_stop_percent: Decimal | None
    kill_switch_on: bool

    @property
    def total(self) -> Decimal:
        return self.realised + self.unrealised


# --------------------------------------------------------------------------- #
# Reads
# --------------------------------------------------------------------------- #


def read_open_positions(
    session: Session, settings: Settings, *, organization_id: UUID, user_id: UUID
) -> DashboardOpenPositions:
    """Exactly what ``GET /dashboard/open-positions`` returns for the owner."""

    from app.services.dashboard.demo_account import demo_account_active
    from app.services.dashboard.open_positions import open_positions

    tenant = TenantContext(
        user_id=user_id,
        organization_id=organization_id,
        email="",
        membership_role=MembershipRole.OWNER,
    )
    configured = settings.governed_blofin_demo_organization_id
    try:
        scoped = not configured or UUID(configured) == organization_id
    except ValueError:
        scoped = False
    demo_marks = demo_account_active(settings) and scoped
    return open_positions(session, settings, tenant, demo_marks=demo_marks)


def read_day_pnl(
    session: Session,
    settings: Settings,
    *,
    organization_id: UUID,
    positions: DashboardOpenPositions,
    now: datetime,
) -> DayPnl:
    start = datetime.combine(now.astimezone(UTC).date(), time(0), tzinfo=UTC)
    realised = _closed_today(session, settings, organization_id, start) + _partials_today(
        session, organization_id, positions.items, start
    )
    unrealised = sum(
        (item.unrealized_pnl for item in positions.items if item.unrealized_pnl is not None),
        Decimal("0"),
    )
    start_equity, used, stop = _budget(session, settings, organization_id, now)
    return DayPnl(
        realised=_money(realised),
        unrealised=_money(unrealised),
        start_equity=start_equity,
        budget_used_percent=used,
        daily_stop_percent=stop,
        kill_switch_on=kill_switch_on(session, settings, organization_id),
    )


def read_trade_venues(session: Session, trade_ids: Sequence[UUID]) -> dict[UUID, str | None]:
    """Where each bot trade runs: "BloFin" (demo venue), "paper" (internal simulator) or None."""

    from app.services.partial_exits.flags import BLOFIN_DEMO_VENUE, PAPER_INTERNAL_VENUE

    if not trade_ids:
        return {}
    names = {BLOFIN_DEMO_VENUE: "BloFin", PAPER_INTERNAL_VENUE: "paper"}
    rows = session.execute(
        select(JournalTrade.id, TradePlanRevision.execution_venue)
        .join(ExecutionCommand, ExecutionCommand.id == JournalTrade.execution_lifecycle_id)
        .join(TradePlanRevision, TradePlanRevision.id == ExecutionCommand.revision_id)
        .where(JournalTrade.id.in_(list(trade_ids)))
    ).all()
    return {trade_id: names.get(str(venue)) for trade_id, venue in rows}


def kill_switch_on(session: Session, settings: Settings, organization_id: UUID) -> bool:
    if settings.global_kill_switch_active:
        return True
    row = session.scalar(
        select(KillSwitchState).where(KillSwitchState.organization_id == organization_id)
    )
    return bool(row is not None and row.active)


def price_sources(session: Session, settings: Settings, coins: Sequence[str]) -> dict[str, str]:
    """Coin -> "Binance" / "Bybit" (fresh) or "no fresh price", from saved monitor rows."""

    from app.market_monitor.persisted import PersistedMarketMonitorReader

    reader = PersistedMarketMonitorReader(session, settings=settings)
    found: dict[str, str] = {}
    for coin in coins:
        try:
            snapshot = reader.view(f"{coin}USDT").snapshot
        except Exception:
            found[coin] = "not followed by the price monitor"
            continue
        quote = snapshot.current_price
        name = _SOURCE_NAMES.get(str(snapshot.source_family), str(snapshot.source_family))
        fresh = (
            quote is not None
            and quote.usable_as_current_market_price
            and snapshot.is_live
            and not snapshot.is_mock
        )
        if not fresh:
            found[coin] = "no fresh price"
        elif snapshot.fallback_used or name == "Bybit":
            found[coin] = f"{name} (failover)"
        else:
            found[coin] = name
    return found


def _governed_scope(settings: Settings) -> tuple[UUID, UUID, UUID] | None:
    try:
        return (
            UUID(settings.governed_blofin_demo_organization_id),
            UUID(settings.governed_blofin_demo_user_id),
            UUID(settings.governed_blofin_demo_account_id),
        )
    except (TypeError, ValueError):
        return None


def _closed_today(
    session: Session, settings: Settings, organization_id: UUID, start: datetime
) -> Decimal:
    from app.services.blofin_demo_manual_mirror import DEMO_ACCOUNT

    closed = (
        JournalTrade.organization_id == organization_id,
        JournalTrade.status == JournalTradeStatus.CLOSED,
        JournalTrade.exit_time >= start,
    )
    trades: dict[UUID, JournalTrade] = {}
    scope = _governed_scope(settings)
    if scope is not None and scope[0] == organization_id:
        for trade in session.scalars(
            select(JournalTrade)
            .join(ExecutionCommand, ExecutionCommand.id == JournalTrade.execution_lifecycle_id)
            .where(
                *closed,
                ExecutionCommand.organization_id == organization_id,
                ExecutionCommand.account_id == scope[2],
            )
        ):
            trades[trade.id] = trade
    for trade in session.scalars(
        select(JournalTrade).where(
            *closed,
            JournalTrade.source.in_(_MANUAL_SOURCES),
            JournalTrade.exchange == DEMO_ACCOUNT.exchange,
            JournalTrade.external_ref.like(f"{DEMO_ACCOUNT.ref_prefix}%"),
        )
    ):
        trades[trade.id] = trade
    total = Decimal("0")
    for trade in trades.values():
        value = trade.net_pnl if trade.net_pnl is not None else trade.gross_pnl
        if value is not None:
            total += Decimal(str(value))
    return total


def _partials_today(
    session: Session,
    organization_id: UUID,
    items: Sequence[OpenPosition],
    start: datetime,
) -> Decimal:
    """$ of partial exits filled today on positions still open (dashboard math)."""

    from app.services.journal_trade_service import coins_per_contract

    ids = [item.trade_id for item in items if item.kind == "bot"]
    if not ids:
        return Decimal("0")
    rows = session.execute(
        select(JournalTrade, TradePlanRevision)
        .join(ExecutionCommand, ExecutionCommand.id == JournalTrade.execution_lifecycle_id)
        .join(TradePlanRevision, TradePlanRevision.id == ExecutionCommand.revision_id)
        .where(JournalTrade.organization_id == organization_id, JournalTrade.id.in_(ids))
    ).all()
    total = Decimal("0")
    for trade, plan in rows:
        if trade.entry_price is None or trade.execution_lifecycle_id is None:
            continue
        sign = Decimal("1") if str(trade.direction.value).lower() == "long" else Decimal("-1")
        per_contract = coins_per_contract(plan)
        for event in session.scalars(
            select(PositionExitEventRow).where(
                PositionExitEventRow.organization_id == organization_id,
                PositionExitEventRow.execution_lifecycle_id == trade.execution_lifecycle_id,
                PositionExitEventRow.event_kind == "fill",
                PositionExitEventRow.occurred_at >= start,
            )
        ):
            if event.quantity is None or event.price is None:
                continue
            quantity = Decimal(str(event.quantity)) * per_contract
            total += (Decimal(str(event.price)) - trade.entry_price) * sign * quantity
    return total


def _budget(
    session: Session, settings: Settings, organization_id: UUID, now: datetime
) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    """(today's starting equity, % of it lost so far today, daily stop %)."""

    config = session.get(BotRiskSettings, 1)
    stop = None if config is None else Decimal(str(config.daily_stop_pct))
    scope = _governed_scope(settings)
    if scope is None or scope[0] != organization_id:
        return None, None, stop
    accounting = session.scalar(
        select(AccountRiskAccountingState).where(
            AccountRiskAccountingState.organization_id == organization_id,
            AccountRiskAccountingState.account_id == scope[2],
        )
    )
    if accounting is None:
        return None, None, stop
    from app.services.risk_policy.equity_stop import evaluate_equity_stop

    last, last_at = accounting.demo_equity_last, accounting.demo_equity_last_at
    today = now.astimezone(UTC).date()
    fresh = last if last_at is not None and _aware(last_at).date() == today else None
    # The account equity stop's own verdict (the kill switch trips on it), so the budget
    # shown here is the drawdown it judges: the stop level does not change the figure.
    verdict = evaluate_equity_stop(
        threshold_percent=Decimal("5"),
        grace=timedelta(seconds=settings.account_equity_stop_baseline_grace_seconds),
        baseline=accounting.demo_equity_baseline,
        baseline_day=accounting.demo_equity_baseline_date,
        equity=None if fresh is None else Decimal(str(fresh)),
        now=now,
        last_equity=last,
        last_equity_at=last_at,
        carry_window=timedelta(seconds=settings.account_equity_stop_baseline_carry_seconds),
    )
    if verdict.baseline is None:
        return None, None, stop
    if verdict.drawdown_percent is None:
        return verdict.baseline, None, stop
    return verdict.baseline, _money(max(verdict.drawdown_percent, Decimal("0"))), stop


def _aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _money(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_EVEN)


# --------------------------------------------------------------------------- #
# Texts
# --------------------------------------------------------------------------- #


def _coin(symbol: str) -> str:
    token = symbol.upper().replace("-", "").replace("/", "")
    return token[:-4] if token.endswith("USDT") else token


def _price(value: Decimal | None) -> str:
    if value is None:
        return "?"
    places = 2 if abs(value) >= 1 else 6
    text = f"{value:,.{places}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _usd(value: Decimal) -> str:
    sign = "+" if value > 0 else "-" if value < 0 else ""
    return f"{sign}${abs(value):,.2f}"


def _signed(value: Decimal, suffix: str) -> str:
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.2f}{suffix}"


def format_position(item: OpenPosition) -> list[str]:
    side = item.direction
    head = f"{_coin(item.symbol)} {side}"
    if item.kind == "manual":
        head += " (placed by hand)"
    elif item.strategy:
        head += f" ({item.strategy})"
    now = (
        "no fresh price"
        if item.price.stale or item.price.value is None
        else f"now {_price(item.price.value)}"
    )
    lines = [head, f"  Entry {_price(item.entry_price)} · {now}"]
    if item.unrealized_pnl is not None and item.unrealized_pnl_percent is not None:
        pnl = f"  P&L {_signed(item.unrealized_pnl_percent, '%')}"
        if item.unrealized_r is not None:
            pnl += f" · {_signed(item.unrealized_r, 'R')} ({_usd(item.unrealized_pnl)})"
        else:
            pnl += f" · {_usd(item.unrealized_pnl)}"
        lines.append(pnl)
    stop = f"Stop {_price(item.stop_price)}" if item.stop_price is not None else "No stop recorded"
    if item.stop_moved:
        stop += " (moved)"
    upcoming = next((t for t in item.targets if t.status != "filled" and t.price is not None), None)
    if upcoming is not None:
        stop += f" · Next {upcoming.label} {_price(upcoming.price)}"
        if upcoming.pnl_if_hit is not None:
            stop += f" ({_usd(upcoming.pnl_if_hit)} if hit)"
    lines.append(f"  {stop}")
    return lines


def format_open(positions: DashboardOpenPositions) -> str:
    if not positions.items:
        return "No open positions."
    count = len(positions.items)
    lines = [f"Open positions: {count}"]
    for item in positions.items:
        lines.extend(format_position(item))
    return "\n".join(lines)


def format_pnl(day: DayPnl) -> str:
    total = f"P&L today (UTC): {_usd(day.total)}"
    if day.start_equity:
        total += f" ({_signed(_money(day.total / day.start_equity * 100), '%')})"
    lines = [total, f"Realised {_usd(day.realised)} · Unrealised {_usd(day.unrealised)}"]
    stop = f"{day.daily_stop_percent.normalize():f}%" if day.daily_stop_percent else "5%"
    if day.budget_used_percent is not None:
        lines.append(f"Daily budget: {day.budget_used_percent:.2f}% used of {stop}")
    else:
        lines.append(f"Daily budget ({stop}): no demo equity reading yet today")
    lines.append(f"Kill switch: {'ON, no new entries' if day.kill_switch_on else 'off'}")
    return "\n".join(lines)


def format_watching(coins: Sequence[str], sources: dict[str, str] | None = None) -> str:
    if not coins:
        return "Watching: nothing. Say 'add SOL' to watch a coin."
    lines = [f"Watching ({len(coins)}): {', '.join(coins)}"]
    if sources:
        lines.append(f"Prices: {_source_words(coins, sources)}")
    return "\n".join(lines)


def _source_words(coins: Sequence[str], sources: dict[str, str]) -> str:
    grouped: dict[str, list[str]] = {}
    for coin in coins:
        grouped.setdefault(sources.get(coin, "no fresh price"), []).append(coin)
    if len(grouped) == 1:
        return next(iter(grouped))
    return "; ".join(f"{name} for {', '.join(names)}" for name, names in grouped.items())


def format_status(
    positions: DashboardOpenPositions,
    day: DayPnl,
    coins: Sequence[str],
    sources: dict[str, str],
) -> str:
    parts = [format_pnl(day), format_open(positions), format_watching(coins, sources)]
    return "\n\n".join(parts)
