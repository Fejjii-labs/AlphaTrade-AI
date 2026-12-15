"""Take-profits at the next support/resistance levels (owner decision, 6 Dec 2026).

"TP prices should be based on the price, or the structure of the price ... like
levels on the chart." Reuses the bot's own structure code and ladder: the
confirmed swing highs (long) or lows (short) of the next chart up
(``automated_paper_loop.htf_swing_levels``, as the Nested first-level ladder
uses) and ``first_level_ladder_legs`` for the sizes: TP1 15% at the bot's TP1 R,
TP2 50% at the first level beyond TP1, TP3 20% at the next (70% at TP2 when
there is none), 15% runner. No level beyond TP1: TP2 = TP1 + 1R, the bot's
standard ladder, reported as ``standard``.

Levels too close for the 1:1 rule (owner decision, 7 Dec 2026, option b): when the
targets' allocation-weighted reward is below 1R, the nearest level is skipped and
the ladder is rebuilt from the next ones, until it reaches 1R or no level is left
(then the standard ladder). The 1:1 rule itself is unchanged.

Candles are the demo venue's public 15m candles (one REST read, cached per coin
for ``ttl_seconds``) so the levels are those of the market the order fills on.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, cast

from app.telegram_trade_instructions.conditions import Candle
from app.telegram_trade_instructions.feed import parse_candle_row, public_candles

LEVEL_TIMEFRAME = "15m"
LEVEL_CANDLES = 200
FetchCandles = Callable[[str, str, int], list[object]]


@dataclass(frozen=True, slots=True)
class _Bar:
    """The fields ``htf_swing_levels`` reads (interval start, high, low)."""

    interval_start: datetime
    high: Decimal
    low: Decimal


@dataclass(frozen=True, slots=True)
class StructureLadder:
    targets: tuple[tuple[Decimal, Decimal], ...]  # (price, fraction)
    runner_fraction: Decimal
    runner_lookback_bars: int
    source: str  # "structure" | "standard"


def weighted_reward_r(
    targets: list[tuple[Decimal, Decimal]], *, entry: Decimal, stop: Decimal
) -> Decimal:
    """Allocation-weighted reward in R, as the 1:1 entry rule measures it (the runner
    counts for nothing)."""

    risk = abs(entry - stop)
    if risk <= 0:
        return Decimal(0)
    return sum((abs(price - entry) * fraction for price, fraction in targets), Decimal(0)) / risk


class StructureLevels:
    def __init__(
        self,
        *,
        fetch: FetchCandles = public_candles,
        ttl_seconds: float = 300.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._ttl = ttl_seconds
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, tuple[Candle, ...]]] = {}

    def candles(self, instrument: str) -> tuple[Candle, ...]:
        now = self._monotonic()
        with self._lock:
            cached = self._cache.get(instrument)
        if cached is not None and now - cached[0] < self._ttl:
            return cached[1]
        rows = self._fetch(instrument, LEVEL_TIMEFRAME, LEVEL_CANDLES)
        parsed = [item for item in (parse_candle_row(row) for row in rows) if item is not None]
        closed = tuple(sorted((c for c, done in parsed if done), key=lambda c: c.open_time))
        with self._lock:
            self._cache[instrument] = (now, closed)
        return closed

    def prewarm(self, instrument: str) -> None:
        self.candles(instrument)

    def stop_level(self, *, instrument: str, is_long: bool, price: Decimal) -> Decimal | None:
        """The nearest confirmed swing low below ``price`` (long) or swing high above it
        (short) on the next chart up, or None. A stop goes just beyond the last swing."""

        from app.services.automated_paper_loop import htf_swing_levels

        try:
            candles = self.candles(instrument)
        except Exception:
            return None
        bars = tuple(_Bar(c.open_time, c.high, c.low) for c in candles)
        # ``is_long=False`` gives the swing lows; ``True`` the swing highs.
        swings = htf_swing_levels(cast(Any, bars), is_long=not is_long)
        if is_long:
            below = [level for level in swings if level < price]
            return max(below) if below else None
        above = [level for level in swings if level > price]
        return min(above) if above else None

    def ladder(
        self,
        *,
        instrument: str,
        is_long: bool,
        entry: Decimal,
        stop: Decimal,
        tp1_r: Decimal,
        runner_lookback_bars: int = 5,
    ) -> StructureLadder | None:
        """The bot's first-level ladder at the next levels, or None when it cannot be built."""

        from app.services.automated_paper_loop import first_level_ladder_legs, htf_swing_levels

        try:
            candles = self.candles(instrument)
        except Exception:
            candles = ()
        bars = tuple(_Bar(c.open_time, c.high, c.low) for c in candles)
        levels = htf_swing_levels(cast(Any, bars), is_long=is_long)
        sign = Decimal(1) if is_long else Decimal(-1)
        tp1 = entry + sign * tp1_r * abs(entry - stop)
        beyond = sorted(
            (level for level in levels if (level - tp1) * sign > 0),
            key=lambda level: (level - entry) * sign,
        )
        while True:
            legs = first_level_ladder_legs(
                is_long=is_long,
                entry=entry,
                stop=stop,
                # The measured move is a Nested input; here only chart levels count.
                measured_move=entry,
                htf_levels=beyond,
                tp1_r=tp1_r,
                runner_lookback_bars=runner_lookback_bars,
            )
            if isinstance(legs, str):
                return None
            targets, runner = legs
            if not beyond or weighted_reward_r(
                [(price, fraction) for price, fraction, _f in targets], entry=entry, stop=stop
            ) >= Decimal(1):
                break
            beyond = beyond[1:]  # the nearest level is too close: use the next ones
        return StructureLadder(
            targets=tuple((price, fraction) for price, fraction, _formula in targets),
            runner_fraction=Decimal(str(runner["remaining_quantity_fraction"])),
            runner_lookback_bars=runner_lookback_bars,
            source="structure" if beyond else "standard",
        )
