"""Synthetic bot trades for the guest demo: stepped exits, stop moves, post-trade reviews.

Bot rows are ``PAPER_EXECUTION`` journal trades on the BloFin-demo venue, so they land in the
Demo scope of the performance dashboard and in the Bot tab. No order, execution command or
venue call is created: these are plain journal rows with exit events.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from app.db.models import JournalTrade
from app.db.position_exit_events import PositionExitEventRow
from app.schemas.common import (
    JournalEntryMethod,
    JournalTradeSource,
    JournalTradeStatus,
    MarketRegime,
    TradeDirection,
    TradeResult,
)
from app.services.guest_demo_seed_common import (
    DEMO_VENUE,
    FAMILY_TAGS,
    LANES,
    MARKETS,
    Lane,
    SeedContext,
    StrategyHandle,
    money,
    price_at,
    quantize,
    spread_days,
)
from app.services.guest_demo_seed_fills import (
    FIRST_TARGET_R,
    Execution,
    execute,
    loss_legs,
    win_legs,
)
from app.services.trade_review import EXCURSION_SOURCE, REVIEW_TAG_PREFIX, TradeReview

_DURATION_MINUTES = {"15m": (60, 300), "30m": (120, 480), "1h": (240, 720)}
_CANDLE_MINUTES = {"15m": 15, "30m": 30, "1h": 60}
_THESIS = {
    "D-line": (
        "Price reacted at the daily D-line level and is heading back into the range.",
        "Rejection candle closed back through the line.",
        "Limit order at the retest of the line.",
        "A close beyond the line by more than 0.3 percent.",
    ),
    "Nested": (
        "Higher-timeframe trend is intact and a nested pullback finished.",
        "Nested lower-timeframe structure broke in the trend direction.",
        "Entry on the first pullback after the nested break.",
        "The nested low (or high) fails to hold.",
    ),
    "SFP": (
        "Swing failure: price took the level with a wick and closed back inside.",
        "Reclaim close back inside the level.",
        "Market entry after the reclaim close.",
        "A close beyond the sweep extreme.",
    ),
}


@dataclass(frozen=True, slots=True)
class BotTrade:
    trade_id: uuid.UUID
    lane: Lane
    candidate_id: uuid.UUID | None
    entry_time: datetime
    result_r: Decimal | None
    closed: bool


def seed_bot_trades(ctx: SeedContext, handles: dict[str, StrategyHandle]) -> list[BotTrade]:
    """Closed bot trades for every lane plus two open and two planned rows."""
    rng = ctx.rng("bot")
    plan = [
        (lane, index < round(lane.bot_closed * lane.win_rate))
        for lane in LANES
        for index in range(lane.bot_closed)
    ]
    rng.shuffle(plan)
    days = spread_days(rng, len(plan))
    out: list[BotTrade] = []
    for number, ((lane, win), days_ago) in enumerate(zip(plan, days, strict=True)):
        out.append(_closed_trade(ctx, rng, lane, handles[lane.key], number, days_ago, win))
    out.extend(_open_trades(ctx, rng, handles))
    out.extend(_planned_trades(ctx, rng, handles))
    ctx.session.flush()
    return out


def _timeline(
    ctx: SeedContext, rng: random.Random, lane: Lane, days_ago: int
) -> tuple[datetime, datetime]:
    low, high = _DURATION_MINUTES[lane.timeframe]
    exit_time = ctx.now - timedelta(days=days_ago, hours=rng.uniform(0, 22))
    return exit_time - timedelta(minutes=rng.randint(low, high)), exit_time


def _closed_trade(
    ctx: SeedContext,
    rng: random.Random,
    lane: Lane,
    handle: StrategyHandle,
    number: int,
    days_ago: int,
    win: bool,
) -> BotTrade:
    entry_time, exit_time = _timeline(ctx, rng, lane, days_ago)
    legs = win_legs(lane.family, rng) if win else loss_legs(rng)
    risk = Decimal("25") if lane.family == "SFP" else Decimal("50")
    ex = execute(
        symbol=lane.symbol,
        direction=lane.direction,
        timeframe=lane.timeframe,
        entry=price_at(lane.symbol, days_ago, rng),
        risk_amount=risk * Decimal(str(round(rng.uniform(0.9, 1.1), 2))),
        legs=legs,
        rng=rng,
    )
    lifecycle = ctx.uid("bot-lifecycle", number)
    candidate = ctx.uid("sfp-candidate", number) if lane.family == "SFP" else None
    trade = _base_trade(ctx, rng, lane, handle, days_ago, lifecycle, candidate)
    _fill_execution(trade, ex, entry_time, exit_time, lane)
    trade.exit_reason = _exit_reason(ex)
    review = _review(rng, ex, trade.result)
    _apply_review(trade, review, lane, exit_time)
    ctx.session.add(trade)
    ctx.session.add_all(_exit_events(ctx, lifecycle, ex, lane, entry_time, exit_time))
    return BotTrade(trade.id, lane, candidate, entry_time, review.result_r, True)


def _base_trade(
    ctx: SeedContext,
    rng: random.Random,
    lane: Lane,
    handle: StrategyHandle,
    days_ago: int,
    lifecycle: uuid.UUID,
    candidate: uuid.UUID | None,
) -> JournalTrade:
    thesis, trigger, entry_plan, invalidation = _THESIS[lane.family]
    long = lane.direction == "long"
    regime = rng.choice(
        [MarketRegime.TRENDING_UP if long else MarketRegime.TRENDING_DOWN, MarketRegime.RANGING]
    )
    tags = ["bot", FAMILY_TAGS[lane.family]]
    return JournalTrade(
        id=ctx.uid("bot-trade", lifecycle),
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        source=JournalTradeSource.PAPER_EXECUTION,
        entry_method=JournalEntryMethod.AUTO,
        symbol=lane.symbol,
        exchange=DEMO_VENUE,
        timeframe=lane.timeframe,
        market_regime=regime,
        user_strategy_id=handle.strategy_id,
        strategy_version_id=handle.version_for(days_ago),
        strategy_label=lane.label,
        direction=TradeDirection(lane.direction),
        thesis=thesis,
        trigger=trigger,
        entry_plan=entry_plan,
        invalidation=invalidation,
        runner_enabled=True,
        runner_plan="Trail the last quarter under the previous swing once TP2 fills.",
        leverage=Decimal("10"),
        tags=tags,
        execution_lifecycle_id=lifecycle,
        candidate_id=candidate,
        planned_targets=[],
    )


def _planned_targets(ex: Execution, lane: Lane) -> list[dict[str, object]]:
    first = FIRST_TARGET_R.get(lane.family, Decimal("1.0"))
    long = lane.direction == "long"
    steps = [
        (Decimal("0.5"), first, "TP1"),
        (Decimal("0.25"), first * 2, "TP2"),
        (Decimal("0.25"), first * 4, "Runner"),
    ]
    return [
        {
            "price": str(
                ex.entry + r * ex.risk_per_unit if long else ex.entry - r * ex.risk_per_unit
            ),
            "size_fraction": float(fraction),
            "label": label,
        }
        for fraction, r, label in steps
    ]


def _fill_execution(
    trade: JournalTrade, ex: Execution, entry_time: datetime, exit_time: datetime, lane: Lane
) -> None:
    trade.status = JournalTradeStatus.CLOSED
    trade.planned_entry_price = ex.entry
    trade.planned_stop_price = ex.stop
    trade.planned_targets = _planned_targets(ex, lane)
    trade.planned_risk_amount = money(ex.size * ex.risk_per_unit)
    trade.entry_price = ex.entry
    trade.entry_time = entry_time
    trade.exit_price = ex.exit_price
    trade.exit_time = exit_time
    trade.size = ex.size
    trade.fees = ex.fees
    trade.gross_pnl = ex.gross
    trade.net_pnl = ex.net
    trade.result = TradeResult.WIN if ex.net > 0 else TradeResult.LOSS
    trade.created_at = entry_time
    trade.updated_at = exit_time


def _exit_reason(ex: Execution) -> str:
    last = ex.legs[-1]
    if last.kind == "stop":
        return "stop_loss" if last.r <= Decimal("-0.95") else "manual_close"
    if last.kind == "runner_stop":
        return "breakeven_stop" if last.r < Decimal("0.5") else "trailing_stop"
    return "take_profit"


def _review(rng: random.Random, ex: Execution, result: TradeResult) -> TradeReview:
    """Post-trade review figures whose code follows the same rules as ``trade_review``."""
    r = ex.total_r.quantize(Decimal("0.01"))

    def dec(low: float, high: float) -> Decimal:
        return Decimal(str(round(rng.uniform(low, high), 2)))

    mae = -dec(0.05, 0.6)
    if result is TradeResult.WIN:
        mfe = max(r + dec(0.2, 1.2), r)
        left = rng.random() < 0.3
        after_best = r + (dec(1.0, 2.0) if left else dec(0.0, 0.8))
        after_worst = -dec(0.0, 0.8)
        code = "won_left_on_table" if left else "won"
    else:
        mae = min(r - dec(0.0, 0.15), mae)
        gave_back = rng.random() < 0.25
        mfe = dec(1.0, 1.6) if gave_back else dec(0.05, 0.7)
        code, after_best, after_worst = _loss_after(rng, r, gave_back)
    return TradeReview(
        mfe_price=Decimal("0"),
        mae_price=Decimal("0"),
        mfe_r=mfe,
        mae_r=mae,
        result_r=r,
        after_best_r=after_best,
        after_worst_r=after_worst,
        code=code,
        candles=rng.randint(24, 60),
    )


def _loss_after(rng: random.Random, r: Decimal, gave_back: bool) -> tuple[str, Decimal, Decimal]:
    def dec(low: float, high: float) -> Decimal:
        return Decimal(str(round(rng.uniform(low, high), 2)))

    if gave_back:
        return "gave_back", dec(-0.3, 0.8), -dec(1.0, 2.5)
    roll = rng.random()
    if roll < 0.35:
        return "stop_hunted", dec(1.0, 2.2), r - dec(0.0, 0.5)
    if roll < 0.60:
        return "level_broke", dec(-0.5, 0.6), -dec(2.0, 3.2)
    return "no_follow_through", dec(0.0, 0.8), -dec(1.0, 1.8)


def _apply_review(
    trade: JournalTrade, review: TradeReview, lane: Lane, exit_time: datetime
) -> None:
    """Store a review the way ``trade_review._mark`` does (MFE/MAE, tag, one-line note)."""
    long = lane.direction == "long"
    entry, stop = trade.entry_price, trade.planned_stop_price
    assert entry is not None and stop is not None
    unit = abs(entry - stop)

    def price(r: Decimal) -> Decimal:
        return entry + r * unit if long else entry - r * unit

    trade.mfe_price = price(review.mfe_r)
    trade.mae_price = price(review.mae_r)
    trade.excursion_candle_count = review.candles
    trade.tags = [*(trade.tags or []), f"{REVIEW_TAG_PREFIX}{review.code}"]
    trade.excursion_source = EXCURSION_SOURCE
    trade.excursion_data_source = "blofin_demo_candles"
    trade.excursion_freshness_note = review.summary[:500]
    step = timedelta(minutes=_CANDLE_MINUTES[lane.timeframe])
    trade.excursion_computed_at = exit_time + step * 13


def _exit_events(
    ctx: SeedContext,
    lifecycle: uuid.UUID,
    ex: Execution,
    lane: Lane,
    entry_time: datetime,
    exit_time: datetime,
) -> list[PositionExitEventRow]:
    """Partial exits and the stop moves they trigger (breakeven after TP1, trail after TP2)."""
    long = lane.direction == "long"
    tick = MARKETS[lane.symbol].tick
    span = exit_time - entry_time
    rows: list[PositionExitEventRow] = []
    remaining = ex.size
    target_order = 0
    for index, leg in enumerate(ex.legs):
        last = index == len(ex.legs) - 1
        at = exit_time if last else entry_time + span * (0.3 + 0.35 * index)
        quantity = (
            remaining if last else quantize(ex.size * leg.fraction, MARKETS[lane.symbol].size_step)
        )
        remaining -= quantity
        if leg.kind == "target":
            target_order += 1
        rows.append(
            _fill_row(
                ctx,
                lifecycle,
                index,
                leg.kind,
                target_order if leg.kind == "target" else None,
                quantity,
                ex.price_at_r(leg.r, long=long, tick=tick),
                at,
            )
        )
        if leg.kind == "target" and not last:
            rows.append(_stop_move(ctx, lifecycle, ex, long, target_order, at, tick))
    return rows


def _fill_row(
    ctx: SeedContext,
    lifecycle: uuid.UUID,
    index: int,
    kind: str,
    leg_order: int | None,
    quantity: Decimal,
    price: Decimal,
    at: datetime,
) -> PositionExitEventRow:
    return PositionExitEventRow(
        id=ctx.uid("exit-event", lifecycle, "fill", index),
        organization_id=ctx.organization_id,
        execution_lifecycle_id=lifecycle,
        venue=DEMO_VENUE,
        event_key=f"fill-{index + 1}",
        event_kind="fill",
        fill_kind=kind,
        leg_order=leg_order,
        quantity=quantity,
        price=price,
        occurred_at=at,
        evidence={"source": "guest-demo-seed"},
    )


def _stop_move(
    ctx: SeedContext,
    lifecycle: uuid.UUID,
    ex: Execution,
    long: bool,
    after_target: int,
    at: datetime,
    tick: Decimal,
) -> PositionExitEventRow:
    """Breakeven after TP1; after TP2 the stop trails to the first target price."""
    breakeven = after_target == 1
    previous = ex.stop if breakeven else ex.entry
    new = ex.entry if breakeven else ex.price_at_r(ex.legs[0].r, long=long, tick=tick)
    return PositionExitEventRow(
        id=ctx.uid("exit-event", lifecycle, "stop", after_target),
        organization_id=ctx.organization_id,
        execution_lifecycle_id=lifecycle,
        venue=DEMO_VENUE,
        event_key="breakeven" if breakeven else f"trail-{after_target - 1}",
        event_kind="stop_move",
        stop_reason="breakeven" if breakeven else "trail",
        previous_stop=previous,
        new_stop=new,
        tightened=True,
        occurred_at=at,
        evidence={"source": "guest-demo-seed"},
    )


def _open_trades(
    ctx: SeedContext, rng: random.Random, handles: dict[str, StrategyHandle]
) -> list[BotTrade]:
    """Two open bot trades; the long has taken TP1 and moved its stop to breakeven."""
    out: list[BotTrade] = []
    for number, (key, hours) in enumerate((("dl_btc", 3.0), ("ne_eth", 0.8))):
        lane = next(item for item in LANES if item.key == key)
        entry_time = ctx.now - timedelta(hours=hours)
        ex = execute(
            symbol=lane.symbol,
            direction=lane.direction,
            timeframe=lane.timeframe,
            entry=price_at(lane.symbol, 0.1, rng),
            risk_amount=Decimal("50"),
            legs=[],
            rng=rng,
        )
        lifecycle = ctx.uid("bot-lifecycle", "open", number)
        trade = _base_trade(ctx, rng, lane, handles[key], 0, lifecycle, None)
        trade.status = JournalTradeStatus.OPEN
        trade.result = TradeResult.OPEN
        trade.planned_entry_price, trade.planned_stop_price = ex.entry, ex.stop
        trade.planned_targets = _planned_targets(ex, lane)
        trade.planned_risk_amount = money(ex.size * ex.risk_per_unit)
        trade.entry_price, trade.entry_time, trade.size = ex.entry, entry_time, ex.size
        trade.created_at = trade.updated_at = entry_time
        ctx.session.add(trade)
        if lane.direction == "long":
            _first_partial(ctx, lifecycle, ex, lane, entry_time)
        out.append(BotTrade(trade.id, lane, None, entry_time, None, False))
    return out


def _first_partial(
    ctx: SeedContext, lifecycle: uuid.UUID, ex: Execution, lane: Lane, entry_time: datetime
) -> None:
    long = lane.direction == "long"
    tick = MARKETS[lane.symbol].tick
    # Between the entry and the seed time, never after it: the trade is still open now.
    at = entry_time + (ctx.now - entry_time) * 0.6
    first = FIRST_TARGET_R.get(lane.family, Decimal("1.0"))
    quantity = quantize(ex.size / 2, MARKETS[lane.symbol].size_step)
    ctx.session.add(
        _fill_row(
            ctx, lifecycle, 0, "target", 1, quantity, ex.price_at_r(first, long=long, tick=tick), at
        )
    )
    ctx.session.add(_stop_move(ctx, lifecycle, ex, long, 1, at, tick))


def _planned_trades(
    ctx: SeedContext, rng: random.Random, handles: dict[str, StrategyHandle]
) -> list[BotTrade]:
    """Two planned (not yet entered) setups."""
    out: list[BotTrade] = []
    for number, key in enumerate(("sfp_btc", "ne_hype")):
        lane = next(item for item in LANES if item.key == key)
        ex = execute(
            symbol=lane.symbol,
            direction=lane.direction,
            timeframe=lane.timeframe,
            entry=price_at(lane.symbol, 0.0, rng),
            risk_amount=Decimal("25"),
            legs=[],
            rng=rng,
        )
        lifecycle = ctx.uid("bot-lifecycle", "planned", number)
        trade = _base_trade(ctx, rng, lane, handles[key], 0, lifecycle, None)
        trade.status = JournalTradeStatus.PLANNED
        trade.result = TradeResult.OPEN
        trade.planned_entry_price, trade.planned_stop_price = ex.entry, ex.stop
        trade.planned_targets = _planned_targets(ex, lane)
        trade.planned_risk_amount = money(ex.size * ex.risk_per_unit)
        trade.created_at = trade.updated_at = ctx.now - timedelta(minutes=10 + 20 * number)
        ctx.session.add(trade)
        out.append(BotTrade(trade.id, lane, None, trade.created_at, None, False))
    return out
