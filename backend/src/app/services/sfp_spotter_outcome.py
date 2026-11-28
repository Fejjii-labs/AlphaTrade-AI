"""Simulated outcome of every SFP spotter setup, taken or skipped.

Uses public BloFin candles of the setup's timeframe, read the same way as the
closed-trade review (``trade_review.bars_from_blofin``); no order call, no venue
write. Bars start at the close of the confirmation candle. Rules:

- The entry fills only if a candle's range reaches the planned entry within
  ``FILL_WINDOW_BARS`` (3) candles; otherwise ``no_fill``.
- From the fill candle on, the first candle that reaches the stop or the target
  decides the result (``stop_hit`` = -1R, ``target_hit`` = the planned R). A
  candle that reaches both counts as a stop (conservative), including the fill
  candle.
- If neither is reached within ``HOLD_BARS`` (48) candles after the fill, the
  result is the last close in R (``timed_out``).
- ``mfe_r`` / ``mae_r`` are the best and worst price from the fill to the exit
  candle, in R (capped at the stop and target on the exit candle).

A setup is reviewed once, as soon as its outcome is decided by closed candles.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.sfp_spotter import SfpSpotterDecisionRow
from app.market_contracts.identity import interval_timedelta
from app.schemas.common import Timeframe
from app.services.trade_review import Bar, bars_from_blofin

logger = structlog.get_logger(__name__)

FILL_WINDOW_BARS = 3
HOLD_BARS = 48
_Q = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class SpotterOutcome:
    filled: bool
    fill_bars: int | None
    mfe_r: Decimal | None
    mae_r: Decimal | None
    result_r: Decimal | None
    code: str  # no_fill | stop_hit | target_hit | timed_out


def simulate_outcome(
    *,
    direction: str,
    entry: Decimal,
    stop: Decimal,
    target: Decimal,
    bars: Sequence[Bar],
    start: datetime,
    step: timedelta,
    now: datetime,
) -> SpotterOutcome | None:
    """Pure simulation from closed candles. None while the outcome is still open."""

    long = direction == "long"
    risk = entry - stop if long else stop - entry
    if risk <= 0:
        return None
    closed = [b for b in bars if b.start >= start and b.start + step <= now]

    def r_of(price: Decimal) -> Decimal:
        return (((price - entry) if long else (entry - price)) / risk).quantize(_Q)

    fill_index = next(
        (i for i, b in enumerate(closed[:FILL_WINDOW_BARS]) if b.low <= entry <= b.high), None
    )
    if fill_index is None:
        if len(closed) >= FILL_WINDOW_BARS:
            return SpotterOutcome(False, None, None, None, None, "no_fill")
        return None
    best, worst = entry, entry
    held = closed[fill_index : fill_index + HOLD_BARS + 1]
    for bar in held:
        stop_hit = bar.low <= stop if long else bar.high >= stop
        target_hit = bar.high >= target if long else bar.low <= target
        if stop_hit:
            worst = stop
            best = _better(best, min(bar.high, target) if long else max(bar.low, target), long)
            return _done(fill_index, r_of(best), r_of(worst), Decimal("-1.00"), "stop_hit")
        best = _better(best, bar.high if long else bar.low, long)
        worst = _worse(worst, bar.low if long else bar.high, long)
        if target_hit:
            best = target
            return _done(fill_index, r_of(best), r_of(worst), r_of(target), "target_hit")
    if len(held) < HOLD_BARS + 1:
        return None
    last = held[-1].close
    if last is None:
        return None
    return _done(fill_index, r_of(best), r_of(worst), r_of(last), "timed_out")


def _better(current: Decimal, price: Decimal, long: bool) -> Decimal:
    return max(current, price) if long else min(current, price)


def _worse(current: Decimal, price: Decimal, long: bool) -> Decimal:
    return min(current, price) if long else max(current, price)


def _done(
    fill_index: int, mfe: Decimal, mae: Decimal, result: Decimal, code: str
) -> SpotterOutcome:
    return SpotterOutcome(True, fill_index + 1, mfe, mae, result, code)


def review_spotter_outcomes(
    session: Session,
    *,
    fetch_rows: Callable[[str, str, int], Any],
    now: datetime,
    limit: int = 5,
) -> int:
    """Fill the outcome of up to ``limit`` due spotter rows. Returns how many."""

    from app.providers.exchange.mapping import timeframe_to_bar, to_blofin_inst_id

    due = session.scalars(
        select(SfpSpotterDecisionRow)
        .where(SfpSpotterDecisionRow.reviewed_at.is_(None))
        .order_by(SfpSpotterDecisionRow.alerted_at)
        .limit(50)
    ).all()
    done = 0
    for row in due:
        try:
            timeframe = Timeframe(row.timeframe)
        except ValueError:
            continue
        step = interval_timedelta(timeframe)
        start = _aware(row.confirmed_at)
        if now < start + step * FILL_WINDOW_BARS:
            continue  # not even the fill window has closed
        needed = int((now - start) / step) + 3
        if needed > 1000:
            row.outcome_code = "too_old"
            row.reviewed_at = now
            done += 1
            continue
        try:
            rows = fetch_rows(to_blofin_inst_id(row.symbol), timeframe_to_bar(timeframe), needed)
        except Exception:
            logger.warning("sfp_spotter_candles_unavailable", symbol=row.symbol)
            continue
        outcome = simulate_outcome(
            direction=row.direction,
            entry=row.entry_price,
            stop=row.stop_price,
            target=row.target_price,
            bars=bars_from_blofin(rows),
            start=start,
            step=step,
            now=now,
        )
        if outcome is None:
            continue
        row.filled = outcome.filled
        row.fill_bars = outcome.fill_bars
        row.mfe_r, row.mae_r, row.result_r = outcome.mfe_r, outcome.mae_r, outcome.result_r
        row.outcome_code = outcome.code
        row.reviewed_at = now
        done += 1
        if done >= limit:
            break
    return done


def _aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment
