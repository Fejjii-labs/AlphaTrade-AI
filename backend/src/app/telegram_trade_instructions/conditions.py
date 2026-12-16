"""Conditions for standing Telegram instructions, evaluated on closed candles. Pure.

Conservative by design: missing data, a stale feed or too few candles never
trigger. Defaults (parameters, see ``ConditionParameters``; plan section 6):

- **volume slows**: mean volume of the last ``slow_recent=3`` closed candles is
  below ``slow_ratio=0.6`` x the mean of the ``slow_baseline=20`` before them.
- **no big pump / dump** (counter-trend guard): a short is blocked while the
  close is more than ``spike_atr_multiple=2.5`` x ATR(14) above the lowest low of
  the last ``spike_lookback=5`` candles (a pump); a long mirrors it (a dump).
- **close beyond**: a closed candle of the stated timeframe closes beyond the
  level in the stated direction.
- The level must have been **reached** (high >= level when it rises to it,
  low <= level when it falls to it) on a candle that closed after arming, and
  the triggering close must still be within ``max_chase_r=0.5`` R of the level
  on the stop's far side, so a late trigger never chases a move.
- **Stop traded** (terminal): any candle since arming that traded through the
  stop invalidates the instruction, even if price came back.
- **Sliced through** (terminal; owner decision 6 Dec): a candle since arming
  that closes beyond the level, against the trade, by more than
  ``slice_close_atr=0.3`` x ATR(14), or a candle that crosses the level with a
  range of at least ``slice_range_atr=1.5`` x ATR and volume of at least
  ``slice_volume_ratio=1.5`` x the prior 20-candle average. Price went through
  the level "like a hot knife through butter": no trade, the owner is told why.

Default guards (owner decision 6 Dec): a level that trades against the move
into it (a short when price rises to it, a long when it falls to it) is watched
with ``volume_slows`` and ``no_spike`` on, plus the slice-through rule, unless
the message says ``instant`` / ``limit``. A level that trades with the move (a
breakout) with no stated condition rests on BloFin as a plain trigger order.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from app.telegram_trade_instructions.contracts import Conditions, Side

TIMEFRAME_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
}


@dataclass(frozen=True, slots=True)
class Candle:
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal

    def close_time(self, timeframe: str) -> datetime:
        return self.open_time + timedelta(seconds=TIMEFRAME_SECONDS[timeframe])


@dataclass(frozen=True, slots=True)
class ConditionParameters:
    slow_recent: int = 3
    slow_baseline: int = 20
    slow_ratio: Decimal = Decimal("0.6")
    spike_lookback: int = 5
    atr_period: int = 14
    spike_atr_multiple: Decimal = Decimal("2.5")
    max_chase_r: Decimal = Decimal("0.5")
    slice_close_atr: Decimal = Decimal("0.3")
    slice_range_atr: Decimal = Decimal("1.5")
    slice_volume_ratio: Decimal = Decimal("1.5")


@dataclass(frozen=True, slots=True)
class WatchedInstruction:
    """What the evaluator needs from an armed standing instruction."""

    side: Side
    level: Decimal
    stop: Decimal
    trigger_direction: str  # "rises_to" | "falls_to"
    conditions: Conditions
    armed_at: datetime


@dataclass(frozen=True, slots=True)
class ArmingExtremes:
    """New highs/lows made after arming inside the minute that was forming at arming.

    That candle's own high and low include prices from before arming, so they are
    not used; only extremes beyond the values it had at arming count.
    """

    high: Decimal | None = None
    low: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Decision:
    met: bool
    reason: str
    # Terminal: the instruction is skipped for good (stop traded, sliced through).
    terminal: bool = False


def counter_move(side: Side, trigger_direction: str) -> bool:
    """A short as price rises into the level, or a long as it falls into it."""

    return (side is Side.SHORT and trigger_direction == "rises_to") or (
        side is Side.LONG and trigger_direction == "falls_to"
    )


def watch_conditions(
    conditions: Conditions, *, side: Side, trigger_direction: str
) -> Conditions | None:
    """Conditions to watch on our feed, or None for a plain BloFin trigger order."""

    if conditions.raw:
        return None
    if counter_move(side, trigger_direction):
        return Conditions(
            volume_slows=True,
            no_spike=True,
            close_timeframe=conditions.close_timeframe,
            close_direction=conditions.close_direction,
            data=conditions.data,
        )
    return conditions if conditions.any else None


def stop_traded(candles: Sequence[Candle], *, side: Side, stop: Decimal, since: datetime) -> bool:
    for candle in candles:
        if candle.open_time < since:
            continue
        if (side is Side.LONG and candle.low <= stop) or (
            side is Side.SHORT and candle.high >= stop
        ):
            return True
    return False


def sliced_through(
    candles: Sequence[Candle],
    *,
    side: Side,
    level: Decimal,
    since: datetime,
    params: ConditionParameters,
) -> bool | None:
    """True when a candle since arming cut through the level against the trade."""

    atr = average_true_range(candles, params.atr_period)
    if atr is None or atr <= 0:
        return None
    against = Decimal(1) if side is Side.SHORT else Decimal(-1)  # short: above is against
    for index, candle in enumerate(candles):
        if candle.open_time < since:
            continue
        beyond = (candle.close - level) * against
        if beyond > params.slice_close_atr * atr:
            return True
        crossed = candle.low <= level <= candle.high
        prior = candles[max(0, index - params.slow_baseline) : index]
        if crossed and prior and candle.high - candle.low >= params.slice_range_atr * atr:
            average = sum((c.volume for c in prior), Decimal(0)) / len(prior)
            if average > 0 and candle.volume >= params.slice_volume_ratio * average:
                return True
    return False


def volume_slows(candles: Sequence[Candle], params: ConditionParameters) -> bool | None:
    """None when there are not enough closed candles to decide."""

    need = params.slow_recent + params.slow_baseline
    if len(candles) < need:
        return None
    window = candles[-need:]
    baseline = window[: params.slow_baseline]
    recent = window[params.slow_baseline :]
    base_mean = sum((c.volume for c in baseline), Decimal(0)) / len(baseline)
    recent_mean = sum((c.volume for c in recent), Decimal(0)) / len(recent)
    if base_mean <= 0:
        return None
    return recent_mean < params.slow_ratio * base_mean


def average_true_range(candles: Sequence[Candle], period: int) -> Decimal | None:
    if len(candles) < period + 1:
        return None
    ranges: list[Decimal] = []
    for previous, current in zip(candles[-period - 1 : -1], candles[-period:], strict=True):
        ranges.append(
            max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            )
        )
    return sum(ranges, Decimal(0)) / period


def spike_blocks(candles: Sequence[Candle], side: Side, params: ConditionParameters) -> bool | None:
    """True while the latest move is a pump (short) or dump (long) beyond the ATR bound."""

    atr = average_true_range(candles, params.atr_period)
    if atr is None or atr <= 0 or len(candles) < params.spike_lookback:
        return None
    recent = candles[-params.spike_lookback :]
    close = candles[-1].close
    if side is Side.SHORT:
        move = close - min(c.low for c in recent)
    else:
        move = max(c.high for c in recent) - close
    return move > params.spike_atr_multiple * atr


def _arming_stop_traded(watched: WatchedInstruction, arming: ArmingExtremes) -> bool:
    if watched.side is Side.LONG:
        return arming.low is not None and arming.low <= watched.stop
    return arming.high is not None and arming.high >= watched.stop


def _arming_level_reached(watched: WatchedInstruction, arming: ArmingExtremes) -> bool:
    if watched.trigger_direction == "rises_to":
        return arming.high is not None and arming.high >= watched.level
    return arming.low is not None and arming.low <= watched.level


def level_reached(candle: Candle, *, level: Decimal, trigger_direction: str) -> bool:
    if trigger_direction == "rises_to":
        return candle.high >= level
    return candle.low <= level


def close_beyond(candle: Candle, *, level: Decimal, direction: str) -> bool:
    return candle.close > level if direction == "above" else candle.close < level


def evaluate(
    watched: WatchedInstruction,
    *,
    candles: Sequence[Candle],
    close_candles: Sequence[Candle] = (),
    feed_fresh: bool,
    params: ConditionParameters | None = None,
    arming: ArmingExtremes | None = None,
) -> Decision:
    """Decide on one candle close. ``candles`` are closed 1m candles, oldest first.

    ``close_candles`` are closed candles of the instruction's close timeframe
    when it has one. Every refusal names its reason; none triggers.
    """

    p = params or ConditionParameters()
    if not feed_fresh:
        return Decision(False, "feed_stale")
    if not candles:
        return Decision(False, "no_candles")
    if stop_traded(candles, side=watched.side, stop=watched.stop, since=watched.armed_at) or (
        arming is not None and _arming_stop_traded(watched, arming)
    ):
        return Decision(False, "stop_traded", terminal=True)
    guarded = watched.conditions.volume_slows or watched.conditions.no_spike
    if guarded and counter_move(watched.side, watched.trigger_direction):
        sliced = sliced_through(
            candles, side=watched.side, level=watched.level, since=watched.armed_at, params=p
        )
        if sliced:
            return Decision(False, "sliced_through", terminal=True)
    since_armed = [c for c in candles if c.open_time >= watched.armed_at]
    if not any(
        level_reached(c, level=watched.level, trigger_direction=watched.trigger_direction)
        for c in since_armed
    ) and not (arming is not None and _arming_level_reached(watched, arming)):
        return Decision(False, "level_not_reached")
    last = candles[-1]
    risk = abs(watched.level - watched.stop)
    long = watched.side is Side.LONG
    chase = (last.close - watched.level) if long else (watched.level - last.close)
    if chase > p.max_chase_r * risk:
        return Decision(False, "moved_away")
    conditions = watched.conditions
    if conditions.close_timeframe is not None:
        closes = [c for c in close_candles if c.open_time >= watched.armed_at]
        if not closes:
            return Decision(False, "close_pending")
        if not close_beyond(
            closes[-1], level=watched.level, direction=conditions.close_direction or "above"
        ):
            return Decision(False, "close_not_beyond")
    if conditions.volume_slows:
        slows = volume_slows(candles, p)
        if slows is None:
            return Decision(False, "volume_history_short")
        if not slows:
            return Decision(False, "volume_not_slowing")
    if conditions.no_spike:
        blocked = spike_blocks(candles, watched.side, p)
        if blocked is None:
            return Decision(False, "atr_history_short")
        if blocked:
            return Decision(False, "spike_in_progress")
    return Decision(True, "conditions_met")
