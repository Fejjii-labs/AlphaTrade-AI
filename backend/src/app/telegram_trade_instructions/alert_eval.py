"""Alert decisions. Pure: no IO, no clock.

Definitions (defaults from ``Settings``, see ``AlertParameters``):

- **price cross**: the price trades at or beyond the alert price on the live feed
  (every push of the forming 1m candle, about once a second; not the candle close).
  Above: the highest price since the last push >= the alert price; below: the lowest
  <= it. After a message (and when the price was already past it at arming) the
  price must come back to the other side first.
- **volume spike / dries up**: a closed 1m or 5m candle's volume is above
  ``spike_ratio`` (3x) / below ``dry_ratio`` (0.5x) the mean volume of the
  ``volume_lookback`` (20) closed candles before it.
- **support / resistance**: the nearest confirmed swing low (support) or swing high
  (resistance) of the stated chart (default 1h), from the bot's own structure code
  (``automated_paper_loop.htf_swing_levels``, as the take-profit ladder uses), is
  within ``proximity_percent`` (0.3%) of the price. After a message the price must
  leave that zone first.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from app.telegram_trade_instructions.conditions import Candle

# The chart a level timeframe is built from: four candles make one (the bot's ladder rule).
LEVEL_SOURCE_TIMEFRAME = {"1h": "15m", "2h": "30m", "4h": "1h"}


@dataclass(frozen=True, slots=True)
class AlertParameters:
    cooldown: timedelta = timedelta(minutes=30)
    volume_timeframe: str = "5m"
    volume_lookback: int = 20
    spike_ratio: Decimal = Decimal("3")
    dry_ratio: Decimal = Decimal("0.5")
    level_timeframe: str = "1h"
    proximity_percent: Decimal = Decimal("0.3")

    @classmethod
    def from_settings(cls, settings: Any) -> AlertParameters:
        return cls(
            cooldown=timedelta(minutes=settings.telegram_alert_cooldown_minutes),
            volume_timeframe=settings.telegram_alert_volume_timeframe,
            volume_lookback=settings.telegram_alert_volume_lookback,
            spike_ratio=settings.telegram_alert_volume_spike_ratio,
            dry_ratio=settings.telegram_alert_volume_dry_ratio,
            level_timeframe=settings.telegram_alert_level_timeframe,
            proximity_percent=settings.telegram_alert_level_proximity_percent,
        )


def side_of(price: Decimal, level: Decimal) -> str:
    return "above" if price >= level else "below"


def reached(target: str, level: Decimal, *, high: Decimal, low: Decimal) -> bool:
    """The traded range touched the alert price from the watched side."""

    return high >= level if target == "above" else low <= level


def back_across(target: str, level: Decimal, last: Decimal) -> bool:
    """The price is back on the other side (re-arms a price alert)."""

    return last < level if target == "above" else last > level


@dataclass(frozen=True, slots=True)
class TickRange:
    high: Decimal
    low: Decimal
    last: Decimal


def tick_range(previous: Candle | None, candle: Candle) -> TickRange:
    """Prices traded since the previous push. A new minute: its whole range so far.
    The same minute: only a new high or low counts, plus the last price."""

    if previous is None or previous.open_time != candle.open_time:
        return TickRange(candle.high, candle.low, candle.close)
    high = candle.high if candle.high > previous.high else candle.close
    low = candle.low if candle.low < previous.low else candle.close
    return TickRange(max(high, candle.close), min(low, candle.close), candle.close)


@dataclass(frozen=True, slots=True)
class VolumeReading:
    candle: Candle
    average: Decimal
    ratio: Decimal


def volume_reading(candles: Sequence[Candle], lookback: int) -> VolumeReading | None:
    """The last closed candle's volume against the mean of the ``lookback`` before it.
    None with too few candles or a zero mean (never alerts)."""

    if lookback <= 0 or len(candles) < lookback + 1:
        return None
    last = candles[-1]
    prior = candles[-lookback - 1 : -1]
    average = sum((c.volume for c in prior), Decimal(0)) / len(prior)
    if average <= 0:
        return None
    return VolumeReading(candle=last, average=average, ratio=last.volume / average)


def volume_spike(reading: VolumeReading, params: AlertParameters) -> bool:
    return reading.ratio > params.spike_ratio


def volume_dry(reading: VolumeReading, params: AlertParameters) -> bool:
    return reading.ratio < params.dry_ratio


@dataclass(frozen=True, slots=True)
class LevelSet:
    supports: tuple[Decimal, ...] = ()
    resistances: tuple[Decimal, ...] = ()


@dataclass(frozen=True, slots=True)
class NearestLevel:
    price: Decimal
    which: str  # "support" | "resistance"
    distance_percent: Decimal


@dataclass(frozen=True, slots=True)
class _Bar:
    interval_start: datetime
    high: Decimal
    low: Decimal


def structure_levels(candles: Sequence[Candle]) -> LevelSet:
    """Swing lows (support) and highs (resistance) of the chart four times ``candles``'."""

    from app.services.automated_paper_loop import htf_swing_levels

    bars = tuple(_Bar(c.open_time, c.high, c.low) for c in candles)
    return LevelSet(
        supports=tuple(htf_swing_levels(cast(Any, bars), is_long=False)),
        resistances=tuple(htf_swing_levels(cast(Any, bars), is_long=True)),
    )


def nearest_level(levels: LevelSet, price: Decimal, wanted: str) -> NearestLevel | None:
    """The level of the wanted kind closest to the price, with its distance in percent."""

    pools: list[tuple[str, tuple[Decimal, ...]]] = []
    if wanted in {"support", "either"}:
        pools.append(("support", levels.supports))
    if wanted in {"resistance", "either"}:
        pools.append(("resistance", levels.resistances))
    best: NearestLevel | None = None
    for which, values in pools:
        for value in values:
            if value <= 0:
                continue
            distance = abs(price - value) / value * 100
            if best is None or distance < best.distance_percent:
                best = NearestLevel(price=value, which=which, distance_percent=distance)
    return best


def in_zone(nearest: NearestLevel | None, proximity_percent: Decimal) -> bool:
    return nearest is not None and nearest.distance_percent <= proximity_percent


def cooled(last_sent_at: datetime | None, now: datetime, cooldown: timedelta) -> bool:
    return last_sent_at is None or now - last_sent_at >= cooldown
