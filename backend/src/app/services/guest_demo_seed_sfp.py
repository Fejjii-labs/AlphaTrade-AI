"""Synthetic SFP setups with Take / Skip ratings (``sfp_spotter_decisions``) for the guest demo.

The rows feed the trading profile ("how you decide"). No Telegram message is queued and no
chat id is stored: ``telegram_queued`` stays false.
"""

from __future__ import annotations

import random
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from app.db.sfp_spotter import SfpSpotterDecisionRow
from app.services.guest_demo_seed_bot import BotTrade
from app.services.guest_demo_seed_common import LANES, SeedContext, price_at

_LEVELS = ("swing_high", "swing_low", "range_high", "range_low", "equal_highs", "htf_support")
_EXTRA_SETUPS = 8


def seed_sfp_ratings(ctx: SeedContext, bot_trades: list[BotTrade]) -> tuple[int, int]:
    """One rating row per bot SFP trade plus a few setups the bot did not take.

    Returns ``(rows, answered)`` where answered counts Take / Skip ratings.
    """
    rng = ctx.rng("sfp")
    rows = [_row_for_trade(ctx, rng, trade, index) for index, trade in enumerate(_sfp(bot_trades))]
    rows += [_extra_row(ctx, rng, index) for index in range(_EXTRA_SETUPS)]
    ctx.session.add_all(rows)
    ctx.session.flush()
    return len(rows), sum(row.decision in {"take", "skip"} for row in rows)


def _sfp(bot_trades: list[BotTrade]) -> list[BotTrade]:
    return [t for t in bot_trades if t.lane.family == "SFP" and t.closed]


def _decision(rng: random.Random, result_r: Decimal | None) -> str:
    """The owner takes most setups that worked out and skips more of the ones that did not."""
    if rng.random() < 0.12:
        return "none"
    take_chance = 0.75 if result_r is not None and result_r > 0 else 0.4
    return "take" if rng.random() < take_chance else "skip"


def _row_for_trade(
    ctx: SeedContext, rng: random.Random, trade: BotTrade, index: int
) -> SfpSpotterDecisionRow:
    lane = trade.lane
    alerted = trade.entry_time - timedelta(minutes=15)
    entry = price_at(lane.symbol, 1, rng)
    return _build(
        ctx,
        rng,
        index,
        lane.symbol,
        lane.direction,
        lane.timeframe,
        entry,
        trade.result_r,
        alerted,
        trade.candidate_id,
        bot_taking=True,
    )


def _extra_row(ctx: SeedContext, rng: random.Random, index: int) -> SfpSpotterDecisionRow:
    lane = rng.choice([item for item in LANES if item.family == "SFP"])
    days = rng.randint(1, 50)
    alerted = ctx.now - timedelta(days=days, hours=rng.uniform(1, 20))
    simulated = Decimal(str(round(rng.uniform(-1.0, 2.6), 2)))
    return _build(
        ctx,
        rng,
        100 + index,
        lane.symbol,
        lane.direction,
        lane.timeframe,
        price_at(lane.symbol, days, rng),
        simulated,
        alerted,
        None,
        bot_taking=False,
    )


def _build(
    ctx: SeedContext,
    rng: random.Random,
    index: int,
    symbol: str,
    direction: str,
    timeframe: str,
    entry: Decimal,
    result_r: Decimal | None,
    alerted: datetime,
    candidate: uuid.UUID | None,
    *,
    bot_taking: bool,
) -> SfpSpotterDecisionRow:
    long = direction == "long"
    risk = entry * Decimal("0.009")
    stop = entry - risk if long else entry + risk
    target = entry + risk * 2 if long else entry - risk * 2
    decision = _decision(rng, result_r)
    reviewed = alerted + timedelta(hours=6)
    return SfpSpotterDecisionRow(
        id=ctx.uid("sfp-decision", index),
        organization_id=ctx.organization_id,
        setup_id=ctx.uid("sfp-setup", index),
        candidate_id=candidate,
        symbol=symbol,
        direction=direction,
        timeframe=timeframe,
        level={
            "kind": rng.choice(_LEVELS),
            "price": str(entry),
            "touches": rng.randint(2, 5),
            "higher_timeframe": "4h",
        },
        entry_price=entry,
        stop_price=stop,
        target_price=target,
        planned_r=Decimal("2.0"),
        confirmed_at=alerted,
        alerted_at=alerted,
        telegram_queued=False,
        decision=decision,
        reasons=[],
        decided_at=None if decision == "none" else alerted + timedelta(minutes=9),
        bot_action="taking" if bot_taking else "not_taking",
        bot_reason=None if bot_taking else "daily_trade_cap",
        bot_risk_percent=Decimal("0.25"),
        filled=True,
        fill_bars=rng.randint(1, 4),
        mfe_r=abs(result_r or Decimal("0")) + Decimal("0.4"),
        mae_r=-Decimal("0.3"),
        result_r=result_r,
        outcome_code="target" if result_r is not None and result_r > 0 else "stop",
        reviewed_at=reviewed,
        created_at=alerted,
        updated_at=reviewed,
    )
