"""Synthetic hand-logged trades for the guest demo: demo, paper and "Real money" accounts.

* ``BLOFIN_DEMO_MANUAL`` and ``MANUAL`` rows on the BloFin-demo venue land in the Demo scope
  (the Demo tab, "My BloFin trades").
* ``MANUAL`` rows on a ``paper`` exchange land in the Paper scope.
* ``BLOFIN_LIVE_MANUAL`` rows (exchange ``BLOFIN_LIVE``) are the fictional "Real money" sample:
  they include liquidations and a full-margin loss. Nothing here touches a real account.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from app.db.models import JournalTrade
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
    LIVE_VENUE,
    MANUAL_LABEL,
    MARKETS,
    PAPER_VENUE,
    Lane,
    SeedContext,
    StrategyHandle,
    money,
    price_at,
    spread_days,
)
from app.services.guest_demo_seed_fills import Execution, Leg, execute, forced_close, simple_legs
from app.services.journal_liquidation import (
    FULL_MARGIN_LOSS_EXIT_REASON,
    FULL_MARGIN_LOSS_TAG,
    LIQUIDATION_EXIT_REASON,
    LIQUIDATION_TAG,
)

_WIN_NOTES = (
    "Waited for the reclaim, entered on the retest, took partials at the first level.",
    "Clean level, followed the plan and did not move the stop.",
    "Good patience: skipped the first push and entered on the pullback.",
    "Scaled out into strength and left a small runner.",
)
_LOSS_NOTES = (
    "Entered before the confirmation candle closed. Rule broken, stop hit.",
    "Level was fine but the move came from the wrong session; size was right.",
    "Stop hit exactly at the sweep extreme. Accepted the loss, no revenge trade.",
    "Chased after a missed entry. Next time: no entry beyond 0.3 percent from the plan.",
)
_SETUP_TAGS = ("breakout", "pullback", "range-fade", "level-reaction")
_SFP_DETAILS: dict[str, object] = {
    "level_type": "daily_high",
    "level_timeframe": "1d",
    "level_age_days": 3,
    "level_tests": 2,
    "htf_bias": "neutral",
    "session": "london",
    "time_tunis": "14:30",
    "triggers": ["reclaim_close"],
    "entry_timeframe": "15m",
    "order_type": "market",
    "stop_reason": "Beyond the sweep wick.",
    "target_reason": "Opposite side of the range.",
    "planned_r": 2.5,
    "screenshot": "Sweep of the daily high, closed back inside on the 15m.",
}


@dataclass(frozen=True, slots=True)
class HandBatch:
    source: JournalTradeSource
    exchange: str
    count: int
    win_rate: float
    lane_keys: tuple[str | None, ...]  # None means manual discretionary
    ref_prefix: str | None = None


DEMO_BATCHES = (
    HandBatch(
        JournalTradeSource.BLOFIN_DEMO_MANUAL,
        DEMO_VENUE,
        14,
        0.57,
        (None,) * 8 + ("sfp_btc",) * 4 + ("ne_eth",) * 2,
        "blofin-demo-guest-",
    ),
    HandBatch(JournalTradeSource.MANUAL, DEMO_VENUE, 6, 0.50, (None,)),
    HandBatch(JournalTradeSource.MANUAL, PAPER_VENUE, 10, 0.60, (None,) * 7 + ("dl_eth",) * 3),
)

# (days ago, symbol, direction, timeframe, leverage, kind, size figure)
#   kind "win"/"loss": figure is the risk in USD (loss) or the result in R; see _real_trade.
_REAL_SCRIPT: tuple[tuple[int, str, str, str, int, str, str], ...] = (
    (56, "BTCUSDT", "long", "1h", 10, "win", "2.1"),
    (52, "ETHUSDT", "short", "30m", 15, "win", "1.4"),
    (49, "HYPEUSDT", "long", "15m", 20, "loss", "-1.0"),
    (45, "ZECUSDT", "long", "1h", 10, "win", "2.8"),
    (41, "BTCUSDT", "short", "15m", 25, "win", "1.1"),
    (38, "TAOUSDT", "long", "1h", 25, "liquidation", "220"),
    (34, "ETHUSDT", "long", "30m", 15, "win", "1.9"),
    (30, "BTCUSDT", "long", "1h", 10, "loss", "-1.0"),
    (27, "HYPEUSDT", "short", "15m", 20, "win", "1.6"),
    (23, "ZECUSDT", "short", "30m", 20, "full_margin_loss", "180"),
    (19, "BTCUSDT", "long", "1h", 10, "win", "2.4"),
    (16, "ETHUSDT", "short", "1h", 15, "loss", "-0.8"),
    (12, "HYPEUSDT", "long", "30m", 25, "liquidation", "310"),
    (9, "BTCUSDT", "short", "30m", 15, "win", "1.3"),
    (5, "TAOUSDT", "short", "1h", 10, "win", "2.0"),
    (2, "ETHUSDT", "long", "15m", 20, "win", "0.9"),
)
_REAL_NOTES = {
    "win": "Planned the trade the night before and followed it. Fictional sample trade.",
    "loss": "Stopped out at the planned level. Fictional sample trade.",
    "liquidation": "Too much leverage on a thin position: liquidated. Fictional sample trade.",
    "full_margin_loss": "Added margin, then closed after the whole margin was gone. Sample trade.",
}


def seed_hand_trades(ctx: SeedContext, handles: dict[str, StrategyHandle]) -> dict[str, int]:
    """Demo, manual-paper and real-money rows. Returns the number of rows per account."""
    rng = ctx.rng("hand")
    counts = {"demo": 0, "paper": 0, "real_money": 0}
    number = 0
    for batch in DEMO_BATCHES:
        days = spread_days(rng, batch.count, per_day_cap=2)
        wins = round(batch.count * batch.win_rate)
        for index, days_ago in enumerate(days):
            key = batch.lane_keys[index % len(batch.lane_keys)]
            ctx.session.add(
                _hand_trade(ctx, rng, batch, key, handles, number, days_ago, index < wins)
            )
            number += 1
        counts["paper" if batch.exchange == PAPER_VENUE else "demo"] += batch.count
    counts["real_money"] = _seed_real_money(ctx, rng, handles)
    ctx.session.add(_open_hand_trade(ctx, handles))
    counts["demo"] += 1
    ctx.session.flush()
    return counts


def _open_hand_trade(ctx: SeedContext, handles: dict[str, StrategyHandle]) -> JournalTrade:
    """One open hand-placed demo trade, for the dashboard's open positions (sample data)."""
    rng = ctx.rng("hand-open")  # its own stream: the closed rows above stay as they were
    entry_time = ctx.now - timedelta(hours=5)
    ex = execute(
        symbol="HYPEUSDT",
        direction="long",
        timeframe="1h",
        entry=price_at("HYPEUSDT", 0.2, rng),
        risk_amount=Decimal("60"),
        legs=[],
        rng=rng,
    )
    trade = _closed_row(
        ctx,
        ex,
        "HYPEUSDT",
        "long",
        "1h",
        JournalTradeSource.BLOFIN_DEMO_MANUAL,
        DEMO_VENUE,
        entry_time,
        entry_time,
        ("hand", "open"),
    )
    trade.status, trade.result = JournalTradeStatus.OPEN, TradeResult.OPEN
    trade.exit_price = trade.exit_time = trade.fees = trade.gross_pnl = trade.net_pnl = None
    trade.planned_targets = [
        {"price": str(ex.entry + 2 * ex.risk_per_unit), "size_fraction": 1.0, "label": "TP1"}
    ]
    trade.entry_method = JournalEntryMethod.MANUAL
    trade.user_strategy_id = handles["manual"].strategy_id
    trade.strategy_version_id = handles["manual"].version_for(0)
    trade.strategy_label = MANUAL_LABEL
    trade.leverage = Decimal("10")
    trade.tags = ["manual"]
    trade.thesis = "Hand-placed position (fictional sample data)."
    trade.external_ref = "blofin-demo-guest-open"
    return trade


def _lane(key: str | None, rng: random.Random) -> tuple[str, str, str, Lane | None]:
    if key is not None:
        lane = next(item for item in LANES if item.key == key)
        return lane.symbol, lane.direction, lane.timeframe, lane
    return (
        rng.choice(list(MARKETS)),
        rng.choice(("long", "short")),
        rng.choice(("15m", "30m", "1h")),
        None,
    )


def _hand_trade(
    ctx: SeedContext,
    rng: random.Random,
    batch: HandBatch,
    key: str | None,
    handles: dict[str, StrategyHandle],
    number: int,
    days_ago: int,
    win: bool,
) -> JournalTrade:
    symbol, direction, timeframe, lane = _lane(key, rng)
    ex = execute(
        symbol=symbol,
        direction=direction,
        timeframe=timeframe,
        entry=price_at(symbol, days_ago, rng),
        risk_amount=Decimal(str(rng.choice((60, 80, 100)))),
        legs=simple_legs(win, rng),
        rng=rng,
    )
    exit_time = ctx.now - timedelta(days=days_ago, hours=rng.uniform(0, 22))
    entry_time = exit_time - timedelta(minutes=rng.randint(40, 600))
    handle = handles[key or "manual"]
    trade = _closed_row(
        ctx,
        ex,
        symbol,
        direction,
        timeframe,
        batch.source,
        batch.exchange,
        entry_time,
        exit_time,
        ("hand", number),
    )
    trade.entry_method = JournalEntryMethod.MANUAL
    trade.user_strategy_id = handle.strategy_id
    trade.strategy_version_id = handle.version_for(days_ago)
    trade.strategy_label = lane.label if lane else MANUAL_LABEL
    trade.leverage = Decimal("10")
    trade.exit_reason = "take_profit" if trade.result is TradeResult.WIN else "stop_loss"
    trade.market_regime = rng.choice(
        [MarketRegime.TRENDING_UP, MarketRegime.TRENDING_DOWN, MarketRegime.RANGING]
    )
    trade.notes = rng.choice(_WIN_NOTES if trade.result is TradeResult.WIN else _LOSS_NOTES)
    trade.tags = _hand_tags(rng, lane, trade.result)
    trade.thesis = "Hand-logged setup (fictional sample data)."
    if batch.ref_prefix:
        trade.external_ref = f"{batch.ref_prefix}{number}"
    if "sfp" in trade.tags:
        trade.sfp_details = dict(_SFP_DETAILS)
    return trade


def _hand_tags(rng: random.Random, lane: Lane | None, result: TradeResult) -> list[str]:
    grade = rng.choice("AB") if result is TradeResult.WIN else rng.choice("CD")
    tags = ["manual", rng.choice(_SETUP_TAGS), f"grade:{grade}"]
    if lane is not None:
        tags.append(FAMILY_TAGS[lane.family])
    if result is TradeResult.LOSS and rng.random() < 0.5:
        tags.append(rng.choice(("fomo", "early-entry", "moved-stop")))
    return tags


def _closed_row(
    ctx: SeedContext,
    ex: Execution,
    symbol: str,
    direction: str,
    timeframe: str,
    source: JournalTradeSource,
    exchange: str,
    entry_time: datetime,
    exit_time: datetime,
    key: tuple[object, ...],
) -> JournalTrade:
    return JournalTrade(
        id=ctx.uid("trade", *key),
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        source=source,
        status=JournalTradeStatus.CLOSED,
        symbol=symbol,
        exchange=exchange,
        timeframe=timeframe,
        direction=TradeDirection(direction),
        planned_entry_price=ex.entry,
        planned_stop_price=ex.stop,
        planned_risk_amount=money(ex.size * ex.risk_per_unit),
        entry_price=ex.entry,
        entry_time=entry_time,
        exit_price=ex.exit_price,
        exit_time=exit_time,
        size=ex.size,
        fees=ex.fees,
        gross_pnl=ex.gross,
        net_pnl=ex.net,
        result=TradeResult.WIN if ex.net > 0 else TradeResult.LOSS,
        planned_targets=[],
        created_at=entry_time,
        updated_at=exit_time,
    )


def _seed_real_money(
    ctx: SeedContext, rng: random.Random, handles: dict[str, StrategyHandle]
) -> int:
    for number, row in enumerate(_REAL_SCRIPT):
        ctx.session.add(_real_trade(ctx, rng, handles["manual"], number, *row))
    return len(_REAL_SCRIPT)


def _real_trade(
    ctx: SeedContext,
    rng: random.Random,
    handle: StrategyHandle,
    number: int,
    days_ago: int,
    symbol: str,
    direction: str,
    timeframe: str,
    leverage: int,
    kind: str,
    figure: str,
) -> JournalTrade:
    entry = price_at(symbol, days_ago, rng)
    if kind in {"liquidation", "full_margin_loss"}:
        fraction = Decimal("0.98") if kind == "liquidation" else Decimal("1.04")
        ex = forced_close(
            symbol=symbol,
            direction=direction,
            entry=entry,
            margin=Decimal(figure),
            leverage=leverage,
            loss_fraction=fraction,
        )
    else:
        r = Decimal(figure)
        risk = Decimal("60") if kind == "win" else Decimal("50")
        ex = execute(
            symbol=symbol,
            direction=direction,
            timeframe=timeframe,
            entry=entry,
            risk_amount=risk,
            legs=[Leg(Decimal("1"), r, "target" if r > 0 else "stop")],
            rng=rng,
        )
    exit_time = ctx.now - timedelta(days=days_ago, hours=rng.uniform(0, 22))
    entry_time = exit_time - timedelta(minutes=rng.randint(60, 900))
    trade = _closed_row(
        ctx,
        ex,
        symbol,
        direction,
        timeframe,
        JournalTradeSource.BLOFIN_LIVE_MANUAL,
        LIVE_VENUE,
        entry_time,
        exit_time,
        ("real", number),
    )
    trade.entry_method = JournalEntryMethod.MANUAL
    trade.leverage = Decimal(leverage)
    trade.user_strategy_id = handle.strategy_id
    trade.strategy_version_id = handle.version_ids[-1]
    trade.strategy_label = MANUAL_LABEL
    trade.external_ref = f"blofin-live-guest-{number}"
    trade.notes = _REAL_NOTES[
        "win" if trade.result is TradeResult.WIN else kind if kind in _REAL_NOTES else "loss"
    ]
    trade.tags = [
        "manual",
        "real-money",
        f"grade:{'A' if trade.result is TradeResult.WIN else 'D'}",
    ]
    trade.exit_reason = {
        "liquidation": LIQUIDATION_EXIT_REASON,
        "full_margin_loss": FULL_MARGIN_LOSS_EXIT_REASON,
    }.get(kind, "take_profit" if trade.result is TradeResult.WIN else "stop_loss")
    if kind == "liquidation":
        trade.tags.append(LIQUIDATION_TAG)
    if kind == "full_margin_loss":
        trade.tags.append(FULL_MARGIN_LOSS_TAG)
    return trade
