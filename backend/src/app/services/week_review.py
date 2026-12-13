"""Research "Week review": every demo trade of one UTC week, and where each could have been better.

Read-only. Trades come from the Journal (the bot's BloFin demo trades; hand-placed demo trades
only when asked), candles from Binance USD-M public klines through the allowlisted client and the
shared rate budget Day review uses, and only for the windows these trades need. Nothing here
places, changes or cancels an order, changes a setting, calls BloFin or sends a message.

Computed weeks are not stored: the result is cached in-process for a few minutes (and kept longer
once every trade is closed and its after-exit window is complete). Only the owner's written
conclusions live in the database (``db/research_week_review``). See
``docs/plans/research_week_review.md``.
"""

from __future__ import annotations

import re
import threading
import time as _time
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.db.models import JournalTrade, UserStrategy, UserStrategyVersion
from app.db.position_exit_events import PositionExitEventRow
from app.repositories.journal_trades import scope_rules_clause
from app.schemas.common import (
    JournalDashboardScope,
    JournalTradeSource,
    JournalTradeStatus,
    TradeDirection,
)
from app.services.day_review import PATH_INTERVAL, CandleReader
from app.services.day_review_setups import real_r
from app.services.day_review_sim import Candle
from app.services.journal_trade_figures import scope_rules
from app.services.week_review_math import (
    AFTER_EXIT_CANDLES,
    SIM_VERSION,
    TradeInput,
    analyse_trade,
    candle_window,
    merge_windows,
    summarize_week,
    week_range,
)

logger = structlog.get_logger(__name__)

MAX_TRADES = 200
MAX_CANDLE_PAGES = 40  # 1500 five-minute candles per request; a week rarely needs more than ~15
_PAGE = 1500
_TIMEFRAME_MINUTES = {"5m": 5, "15m": 15, "30m": 30, "1h": 60, "2h": 120, "4h": 240}
_FAMILY = re.compile(r"^\s*(d-line|sfp|nested)", re.IGNORECASE)
_FAMILY_LABEL = {"d-line": "D-line", "sfp": "SFP", "nested": "Nested"}
_UNFILLED = ("cancel", "unfilled")
HAND_STRATEGY = "Hand-placed"
OTHER_STRATEGY = "Other"

_CACHE_TTL_SECONDS = 600.0
_CACHE_TTL_SETTLED_SECONDS = 3600.0
_CACHE_MAX = 16
_CACHE: dict[tuple[UUID, date, bool], tuple[float, dict[str, Any]]] = {}
_LOCK = threading.Lock()


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


# --------------------------------------------------------------------------- trades


def _is_trade(row: JournalTrade) -> bool:
    """Filled, with a price: cancelled and unfilled orders are not trades."""

    reason = (row.exit_reason or "").lower()
    if any(marker in reason for marker in _UNFILLED):
        return False
    if row.size is not None and row.size <= 0:
        return False
    return row.entry_price is not None and row.entry_time is not None


def load_week_trades(
    session: Session, *, organization_id: UUID, week_start: date, include_hand: bool
) -> tuple[list[JournalTrade], bool]:
    """The week's demo trades by entry time, and whether more existed than ``MAX_TRADES``."""

    start, end = week_range(week_start)
    in_scope = scope_rules_clause(scope_rules(JournalDashboardScope.DEMO))
    bot = and_(
        JournalTrade.source == JournalTradeSource.PAPER_EXECUTION,
        JournalTrade.execution_lifecycle_id.is_not(None),
    )
    hand = JournalTrade.source != JournalTradeSource.PAPER_EXECUTION
    rows = session.scalars(
        select(JournalTrade)
        .where(
            JournalTrade.organization_id == organization_id,
            JournalTrade.status.in_((JournalTradeStatus.OPEN, JournalTradeStatus.CLOSED)),
            JournalTrade.entry_time >= start,
            JournalTrade.entry_time < end,
            in_scope,
            or_(bot, hand) if include_hand else bot,
        )
        .order_by(JournalTrade.entry_time, JournalTrade.id)
        .limit(MAX_TRADES + 1)
    ).all()
    trades = [row for row in rows if _is_trade(row)]
    return trades[:MAX_TRADES], len(rows) > MAX_TRADES


def _strategy_names(session: Session, rows: Sequence[JournalTrade]) -> dict[UUID, str]:
    ids = {r.strategy_version_id for r in rows if r.strategy_version_id and not r.strategy_label}
    if not ids:
        return {}
    return {
        row[0]: row[1]
        for row in session.execute(
            select(UserStrategyVersion.id, UserStrategy.name)
            .join(UserStrategy, UserStrategy.id == UserStrategyVersion.strategy_id)
            .where(UserStrategyVersion.id.in_(ids))
        ).all()
    }


def strategy_family(row: JournalTrade, names: Mapping[UUID, str]) -> str:
    """Nested / D-line / SFP from the strategy's name; hand-placed trades have none."""

    if row.source is not JournalTradeSource.PAPER_EXECUTION:
        return HAND_STRATEGY
    name = row.strategy_label or (
        names.get(row.strategy_version_id) if row.strategy_version_id else ""
    )
    match = _FAMILY.match(name or "")
    return _FAMILY_LABEL[match.group(1).lower()] if match else OTHER_STRATEGY


def _fills(session: Session, rows: Sequence[JournalTrade]) -> dict[UUID, list[dict[str, Any]]]:
    lifecycle = {r.execution_lifecycle_id: r.id for r in rows if r.execution_lifecycle_id}
    if not lifecycle:
        return {}
    out: dict[UUID, list[dict[str, Any]]] = {}
    events = session.scalars(
        select(PositionExitEventRow)
        .where(
            PositionExitEventRow.organization_id == rows[0].organization_id,
            PositionExitEventRow.execution_lifecycle_id.in_(lifecycle),
            PositionExitEventRow.event_kind == "fill",
        )
        .order_by(PositionExitEventRow.occurred_at)
    )
    for event in events:
        if event.price is None:
            continue
        kind = (
            f"tp{event.leg_order}"
            if event.fill_kind == "target" and event.leg_order
            else str(event.fill_kind)
        )
        out.setdefault(lifecycle[event.execution_lifecycle_id], []).append(
            {"kind": kind, "time": _aware(event.occurred_at), "price": str(event.price)}
        )
    return out


def _targets(row: JournalTrade) -> list[tuple[str, Decimal]]:
    out: list[tuple[str, Decimal]] = []
    for index, item in enumerate(row.planned_targets or [], start=1):
        try:
            price = Decimal(str(item["price"]))
        except (KeyError, TypeError, ArithmeticError):
            continue
        out.append((f"TP{index}", price))
    return out[:3]


def _trade_input(row: JournalTrade) -> TradeInput | None:
    if row.entry_price is None or row.entry_time is None:
        return None
    closed = row.exit_time is not None and row.exit_price is not None
    return TradeInput(
        direction=row.direction,
        entry_time=_aware(row.entry_time),
        entry_price=row.entry_price,
        stop=row.planned_stop_price,
        targets=tuple(_targets(row)),
        exit_time=_aware(row.exit_time) if closed and row.exit_time else None,
        exit_price=row.exit_price if closed else None,
        timeframe_minutes=_TIMEFRAME_MINUTES.get(str(row.timeframe), 0),
    )


# --------------------------------------------------------------------------- candles


def read_windows(
    read_candles: CandleReader,
    symbol: str,
    windows: Sequence[tuple[datetime, datetime]],
) -> list[Candle]:
    """5-minute candles of the merged windows of one coin, sorted and de-duplicated."""

    seen: dict[datetime, Candle] = {}
    for start, end in windows:
        for candle in read_candles(symbol, PATH_INTERVAL, start, end):
            seen[candle.interval_start] = candle
    return [seen[key] for key in sorted(seen)]


def _pages(windows: Sequence[tuple[datetime, datetime]]) -> int:
    return sum(-(-int((end - start) / timedelta(minutes=5)) // _PAGE) for start, end in windows)


def analyse_all(
    inputs: Mapping[UUID, TradeInput],
    symbols: Mapping[UUID, str],
    *,
    now: datetime,
    read_candles: CandleReader,
) -> tuple[dict[UUID, dict[str, Any]], int]:
    """The "what if" of every trade, reading each coin's candle windows once. Returns the
    results and how many trades were left out for the page limit."""

    wanted: dict[str, dict[UUID, tuple[datetime, datetime]]] = {}
    results: dict[UUID, dict[str, Any]] = {}
    for trade_id, trade in inputs.items():
        window = candle_window(trade, now)
        if window is None:
            results[trade_id] = analyse_trade(trade, [], now=now)  # a plain refusal reason
            continue
        wanted.setdefault(symbols[trade_id], {})[trade_id] = window
    skipped = 0
    pages = 0
    for symbol in sorted(wanted):
        group = wanted[symbol]
        merged = merge_windows(list(group.values()))
        needed = _pages(merged)
        if pages + needed > MAX_CANDLE_PAGES:
            skipped += len(group)
            for trade_id in group:
                results[trade_id] = {"status": "unavailable", "reason": "too_many_candles"}
            continue
        pages += needed
        try:
            path = read_windows(read_candles, symbol, merged)
        except Exception:
            logger.warning("week_review_candles_unavailable", symbol=symbol, exc_info=True)
            for trade_id in group:
                results[trade_id] = {"status": "unavailable", "reason": "candles_unavailable"}
            continue
        for trade_id, (start, end) in group.items():
            mine = [c for c in path if c.interval_start >= start and c.interval_end <= end]
            results[trade_id] = analyse_trade(inputs[trade_id], mine, now=now)
    return results, skipped


# --------------------------------------------------------------------------- compute


def _trade_view(
    row: JournalTrade,
    *,
    family: str,
    fills: Sequence[Mapping[str, Any]],
    what_if: Mapping[str, Any] | None,
) -> dict[str, Any]:
    closed = row.exit_time is not None and row.exit_price is not None
    r = real_r(row) if closed else None
    return {
        "key": str(row.id),
        "kind": "bot" if row.source is JournalTradeSource.PAPER_EXECUTION else "hand",
        "symbol": row.symbol,
        "direction": "long" if row.direction is TradeDirection.LONG else "short",
        "strategy": family,
        "timeframe": str(row.timeframe),
        "status": "closed" if closed else "open",
        "entry_time": _aware(row.entry_time) if row.entry_time else None,
        "entry_price": str(row.entry_price),
        "stop": None if row.planned_stop_price is None else str(row.planned_stop_price),
        "targets": [{"label": label, "price": str(price)} for label, price in _targets(row)],
        "exit_time": _aware(row.exit_time) if closed and row.exit_time else None,
        "exit_price": str(row.exit_price) if closed else None,
        "exit_reason": row.exit_reason if closed else None,
        "r": r,
        "net_pnl": None if row.net_pnl is None or not closed else str(row.net_pnl),
        "fills": list(fills),
        "what_if": None if what_if is None else dict(what_if),
    }


def compute_week(
    session: Session,
    *,
    organization_id: UUID,
    week_start: date,
    include_hand: bool,
    now: datetime,
    read_candles: CandleReader,
) -> dict[str, Any]:
    """The week's trades with their "what if" numbers and the summary (not the note)."""

    rows, truncated = load_week_trades(
        session, organization_id=organization_id, week_start=week_start, include_hand=include_hand
    )
    names = _strategy_names(session, rows)
    fills = _fills(session, rows)
    inputs: dict[UUID, TradeInput] = {}
    for row in rows:
        trade = _trade_input(row)
        if trade is not None:
            inputs[row.id] = trade
    results, skipped = analyse_all(
        inputs, {r.id: r.symbol for r in rows}, now=now, read_candles=read_candles
    )
    views = [
        _trade_view(
            row,
            family=strategy_family(row, names),
            fills=fills.get(row.id, []),
            what_if=results.get(row.id),
        )
        for row in rows
    ]
    return {
        "computed_at": now,
        "candle_source": "binance_usdm_public",
        "after_exit_candles": AFTER_EXIT_CANDLES,
        "sim_version": SIM_VERSION,
        "trades": views,
        "summary": summarize_week(views),
        "candle_limit_skipped": skipped,
        "truncated": truncated,
    }


def _settled(payload: Mapping[str, Any]) -> bool:
    """Every trade is closed and its after-exit window is complete: the numbers cannot change."""

    for trade in payload["trades"]:
        if trade["status"] != "closed":
            return False
        after = (trade.get("what_if") or {}).get("after_exit")
        if after is not None and not after["complete"]:
            return False
        if (trade.get("what_if") or {}).get("reason") == "candles_unavailable":
            return False
    return True


def cached_week(
    session: Session,
    *,
    organization_id: UUID,
    week_start: date,
    include_hand: bool,
    now: datetime,
    read_candles: CandleReader,
) -> dict[str, Any]:
    """``compute_week`` with a short in-process cache, one computation at a time."""

    key = (organization_id, week_start, include_hand)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None and _time.monotonic() < hit[0]:
            return hit[1]
        payload = compute_week(
            session,
            organization_id=organization_id,
            week_start=week_start,
            include_hand=include_hand,
            now=now,
            read_candles=read_candles,
        )
        ttl = _CACHE_TTL_SETTLED_SECONDS if _settled(payload) else _CACHE_TTL_SECONDS
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(min(_CACHE, key=lambda k: _CACHE[k][0]))
        _CACHE[key] = (_time.monotonic() + ttl, payload)
        return payload


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()
