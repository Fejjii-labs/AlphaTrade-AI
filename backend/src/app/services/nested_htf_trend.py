"""4h trend for the Nested filter, defined exactly like the backtests.

``research/backtests/bt3y_common.py`` ``context()``: with ``k`` the index of the
last closed 4h candle, trend = +1 if its close is above the EMA-50 of the 4h
closes, -1 if below, and 0 (unknown) when ``k < 50``. The EMA is the backtest's
``ema()``: seeded with the first close, smoothing 2 / (period + 1), run over the
whole series. A long needs +1 and a short needs -1; 0 never passes.

Pure arithmetic. The caller reads the candles (one cached Binance 4h read).
"""

from __future__ import annotations

from collections.abc import Sequence

from app.schemas.common import TradeDirection

EMA_PERIOD = 50
# Candles to read. The EMA is seeded with the first close, so a longer series makes
# the seed's weight negligible: (1 - 2/51) ** 149 is about 0.25%. 150 rows still cost
# one request of weight 2 (Binance weight is 2 for limits 100-499).
TREND_READ_BARS = 150


def htf_trend(closes: Sequence[float]) -> int:
    """+1 / -1 / 0 for the last closed candle of ``closes`` (oldest first)."""
    if len(closes) < EMA_PERIOD + 1:  # backtest: k >= 50, k = index of the last candle
        return 0
    smoothing = 2.0 / (EMA_PERIOD + 1)
    ema = closes[0]
    for close in closes:
        ema = ema + smoothing * (close - ema)
    return 1 if closes[-1] > ema else -1


def trend_allows(trend: int, direction: TradeDirection) -> bool:
    """A long needs +1, a short needs -1; an unknown trend (0) never trades."""
    return trend == (1 if direction is TradeDirection.LONG else -1)
