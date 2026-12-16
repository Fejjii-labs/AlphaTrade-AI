"""Loss review maths: why a losing or break-even bot trade did not pay (pure code).

No database, no network, no model. Given one closed trade and candles it answers:

- the best price reached before the stop, in R;
- the nearest swing high (for a short: swing low) against the trade at entry, on the
  trade's own timeframe, 1h and 4h, its distance in R, and whether price reached it
  before the stop;
- three what-ifs, each "would the trade have ended positive after fees?":
  take-profit 1 at that nearest level, take-profit 1 at 0.5R, and keeping the
  original stop instead of break-even;
- the 4h trend (with or against the trade) and the volatility percentile at entry.

No look-ahead. Everything about the market *at entry* (swings, 4h trend, volatility)
reads only candles that had closed by the entry time (``start + step <= entry_time``),
and a swing needs ``SWING_SIDE`` closed candles on each side, so the newest candles
cannot be swings yet. What happened *after* entry (best price, what-ifs) is hindsight
by design and only used to judge the trade.

Limits, stated plainly: candles do not say which came first inside one candle, so the
best price is the Journal's own ``mfe_price`` when it has one, else the candles fully
inside the trade (it can only be understated). A what-if that needs both the target
and the stop in one candle counts the stop first. A take-profit is modelled as a full
exit at that price, and R is after the estimated 0.06% taker fee on entry and exit
(the same definition as the daily summary).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from app.schemas.common import TradeDirection
from app.services.demo_daily_summary import net_r_after_fees
from app.services.nested_htf_trend import htf_trend
from app.services.trade_review import _STEP, Bar

SWING_SIDE = 2  # closed candles on each side of a swing
SWING_LOOKBACK = 120  # candles read for swings
ATR_PERIOD = 14
VOL_HISTORY = 200  # candles behind the volatility percentile
VOL_MIN_SAMPLES = 30  # ATR values needed before a percentile is shown
HALF_R = Decimal("0.5")
BREAKEVEN_BAND = Decimal("0.1")  # |gross R| at or under this counts as a break-even exit
LOSS_BELOW = Decimal("-0.1")  # net R under this is a loss, else break-even
FORWARD_BARS = 48  # candles after a break-even exit for the original-stop what-if
CONTEXT_FRAMES = ("1h", "4h")
_Q = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class TradeInput:
    direction: TradeDirection
    entry: Decimal
    stop: Decimal
    exit_price: Decimal
    entry_time: datetime
    exit_time: datetime
    timeframe: str
    tp1: Decimal | None = None  # the plan's first take-profit price
    mfe_price: Decimal | None = None  # the Journal's recorded best price while open
    exit_reason: str | None = None


@dataclass(frozen=True, slots=True)
class SwingLevel:
    timeframe: str
    price: Decimal
    distance_r: Decimal
    reached: bool | None  # None when the best price is unknown


@dataclass(frozen=True, slots=True)
class WhatIf:
    """``positive`` None means not applicable or not decidable (see ``note``)."""

    applicable: bool
    reached: bool | None
    positive: bool | None
    net_r: Decimal | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class TradeLossReview:
    outcome: str  # "loss" | "breakeven"
    net_r: Decimal
    best_r: Decimal | None
    best_source: str  # "journal" | "candles" | "unknown"
    reached_half_r: bool | None
    swings: tuple[SwingLevel, ...]
    nearest: SwingLevel | None
    what_if_swing: WhatIf
    what_if_half_r: WhatIf
    what_if_original_stop: WhatIf
    trend: str  # "with" | "against" | "unknown"
    vol_percentile: int | None


def risk_of(direction: TradeDirection, entry: Decimal, stop: Decimal) -> Decimal:
    return entry - stop if direction is TradeDirection.LONG else stop - entry


def closed_before(bars: Sequence[Bar], step: timedelta, moment: datetime) -> list[Bar]:
    """Candles that had closed by ``moment``, oldest first. The no-look-ahead gate."""

    return sorted(
        (b for b in bars if b.start + step <= moment and b.close is not None),
        key=lambda b: b.start,
    )


def swing_pivots(
    bars: Sequence[Bar], side: int = SWING_SIDE
) -> tuple[list[Decimal], list[Decimal]]:
    """Confirmed (swing highs, swing lows), oldest first.

    A swing high is a candle whose high is strictly above the ``side`` candles before
    and after it (mirror for lows). The last ``side`` candles are never swings.
    """

    highs: list[Decimal] = []
    lows: list[Decimal] = []
    for i in range(side, len(bars) - side):
        window = bars[i - side : i + side + 1]
        if all(bars[i].high > b.high for b in window if b is not bars[i]):
            highs.append(bars[i].high)
        if all(bars[i].low < b.low for b in window if b is not bars[i]):
            lows.append(bars[i].low)
    return highs, lows


def nearest_swing_against(
    trade: TradeInput, bars: Sequence[Bar], step: timedelta
) -> Decimal | None:
    """Closest swing high above a long's entry (swing low below a short's), at entry time."""

    seen = closed_before(bars, step, trade.entry_time)[-SWING_LOOKBACK:]
    highs, lows = swing_pivots(seen)
    if trade.direction is TradeDirection.LONG:
        above = [p for p in highs if p > trade.entry]
        return min(above) if above else None
    below = [p for p in lows if p < trade.entry]
    return max(below) if below else None


def _tr(bar: Bar, previous_close: Decimal | None) -> Decimal:
    if previous_close is None:
        return bar.high - bar.low
    return max(bar.high - bar.low, abs(bar.high - previous_close), abs(bar.low - previous_close))


def volatility_percentile(bars: Sequence[Bar], step: timedelta, entry_time: datetime) -> int | None:
    """Where the ATR(14) at entry sits among the ATR(14) values before it, 0 to 100.

    Share of earlier ATR values (over the last ``VOL_HISTORY`` closed candles) at or
    below the one at entry, rounded. None below ``VOL_MIN_SAMPLES`` values.
    """

    seen = closed_before(bars, step, entry_time)[-VOL_HISTORY:]
    ranges: list[Decimal] = []
    previous: Decimal | None = None
    for bar in seen:
        ranges.append(_tr(bar, previous))
        previous = bar.close
    # The first range has no previous close, so ATR values start one candle later.
    atrs = [
        sum(ranges[i - ATR_PERIOD + 1 : i + 1], Decimal("0")) / ATR_PERIOD
        for i in range(ATR_PERIOD, len(ranges))
    ]
    if len(atrs) < VOL_MIN_SAMPLES:
        return None
    now = atrs[-1]
    return round(100 * sum(1 for a in atrs if a <= now) / len(atrs))


def trend_vs_trade(direction: TradeDirection, bars_4h: Sequence[Bar], entry_time: datetime) -> str:
    """ "with" / "against" the last closed 4h candle's trend (close vs EMA-50), else "unknown"."""

    seen = closed_before(bars_4h, _STEP["4h"], entry_time)
    trend = htf_trend([float(b.close) for b in seen if b.close is not None])
    if trend == 0:
        return "unknown"
    return "with" if (trend == 1) == (direction is TradeDirection.LONG) else "against"


def _favourable_r(trade: TradeInput, price: Decimal) -> Decimal:
    risk = risk_of(trade.direction, trade.entry, trade.stop)
    move = price - trade.entry if trade.direction is TradeDirection.LONG else trade.entry - price
    return move / risk


def best_price_r(
    trade: TradeInput, own_bars: Sequence[Bar], step: timedelta
) -> tuple[Decimal | None, str]:
    """Best price while open, in R, and where it came from."""

    if trade.mfe_price is not None:
        return _favourable_r(trade, trade.mfe_price), "journal"
    inside = [
        b for b in own_bars if b.start >= trade.entry_time and b.start + step <= trade.exit_time
    ]
    if not inside:
        return None, "unknown"
    long = trade.direction is TradeDirection.LONG
    best = max(b.high for b in inside) if long else min(b.low for b in inside)
    return _favourable_r(trade, best), "candles"


def _price_at_r(trade: TradeInput, r: Decimal) -> Decimal:
    risk = risk_of(trade.direction, trade.entry, trade.stop)
    return (
        trade.entry + r * risk if trade.direction is TradeDirection.LONG else trade.entry - r * risk
    )


def _what_if_target(trade: TradeInput, target_r: Decimal, best_r: Decimal | None) -> WhatIf:
    """A full exit at ``target_r``: positive after fees when price got there before the stop."""

    if target_r <= 0:
        return WhatIf(False, None, None, note="level is not in profit")
    if best_r is None:
        return WhatIf(True, None, None, note="best price unknown")
    reached = best_r >= target_r
    if not reached:
        return WhatIf(True, False, False)
    net = net_r_after_fees(trade.direction, trade.entry, trade.stop, _price_at_r(trade, target_r))
    return WhatIf(True, True, net is not None and net > 0, net)


def looks_breakeven(trade: TradeInput) -> bool:
    """Break-even by the exit alone (before the best price is known)."""

    return _is_breakeven_exit(trade, _favourable_r(trade, trade.exit_price), HALF_R)


def _is_breakeven_exit(trade: TradeInput, gross_r: Decimal, best_r: Decimal | None) -> bool:
    reason = (trade.exit_reason or "").lower()
    if "breakeven" in reason or "break_even" in reason:
        return True
    return abs(gross_r) <= BREAKEVEN_BAND and best_r is not None and best_r >= HALF_R


def _what_if_original_stop(
    trade: TradeInput,
    own_bars: Sequence[Bar],
    step: timedelta,
    gross_r: Decimal,
    best_r: Decimal | None,
) -> WhatIf:
    """Keep the original stop after a break-even exit: did take-profit 1 or the stop come first?"""

    if not _is_breakeven_exit(trade, gross_r, best_r):
        return WhatIf(False, None, None, note="stop was not moved to break-even")
    if trade.tp1 is None:
        return WhatIf(True, None, None, note="no take-profit 1 in the plan")
    long = trade.direction is TradeDirection.LONG
    tp_r = _favourable_r(trade, trade.tp1)
    if tp_r <= 0:
        return WhatIf(False, None, None, note="take-profit 1 is not in profit")
    after = sorted((b for b in own_bars if b.start >= trade.exit_time), key=lambda b: b.start)
    for bar in after[:FORWARD_BARS]:
        stopped = bar.low <= trade.stop if long else bar.high >= trade.stop
        target = bar.high >= trade.tp1 if long else bar.low <= trade.tp1
        if stopped:  # both in one candle: the stop counts first
            return WhatIf(True, False, False, note="stopped at the original stop")
        if target:
            net = net_r_after_fees(trade.direction, trade.entry, trade.stop, trade.tp1)
            return WhatIf(True, True, net is not None and net > 0, net)
    return WhatIf(True, None, None, note="neither level reached in the candles read")


def review_trade(trade: TradeInput, candles: Mapping[str, Sequence[Bar]]) -> TradeLossReview | None:
    """The review of one closed trade, or None when it is not a loss or break-even,
    or its risk is not positive. ``candles`` maps a timeframe to its candles."""

    risk = risk_of(trade.direction, trade.entry, trade.stop)
    if risk <= 0:
        return None
    net = net_r_after_fees(trade.direction, trade.entry, trade.stop, trade.exit_price)
    if net is None or net > 0:
        return None
    gross = _favourable_r(trade, trade.exit_price)
    own_step = _STEP.get(trade.timeframe)
    if own_step is None:
        return None
    own = candles.get(trade.timeframe, ())
    best_r, source = best_price_r(trade, own, own_step)

    swings: list[SwingLevel] = []
    for frame in dict.fromkeys((trade.timeframe, *CONTEXT_FRAMES)):
        level = nearest_swing_against(trade, candles.get(frame, ()), _STEP[frame])
        if level is None:
            continue
        distance = _favourable_r(trade, level)
        reached = None if best_r is None else best_r >= distance
        swings.append(SwingLevel(frame, level, distance.quantize(_Q), reached))
    nearest = min(swings, key=lambda s: s.distance_r) if swings else None

    return TradeLossReview(
        outcome="loss" if net < LOSS_BELOW else "breakeven",
        net_r=net,
        best_r=None if best_r is None else best_r.quantize(_Q),
        best_source=source,
        reached_half_r=None if best_r is None else best_r >= HALF_R,
        swings=tuple(swings),
        nearest=nearest,
        what_if_swing=(
            _what_if_target(trade, _favourable_r(trade, nearest.price), best_r)
            if nearest is not None
            else WhatIf(False, None, None, note="no swing level against the trade")
        ),
        what_if_half_r=_what_if_target(trade, HALF_R, best_r),
        what_if_original_stop=_what_if_original_stop(trade, own, own_step, gross, best_r),
        trend=trend_vs_trade(trade.direction, candles.get("4h", ()), trade.entry_time),
        vol_percentile=volatility_percentile(own, own_step, trade.entry_time),
    )
