"""Deterministic execution costs for research backtests: slippage and perpetual funding.

Research only: pure functions, no I/O, no orders.

Slippage (basis points of the traded price, per side, always adverse):
- market entry: a long buys higher, a short sells lower;
- stop exit and any other market exit (runner trail, time exit, end of data): the long
  sells lower, the short buys higher; ``stop_multiplier`` scales stop exits only
  (the strategy review suggests doubling slippage on stops, which fill in fast markets);
- target exits are resting reduce-only limit orders and fill at their price.
Slippage 0 leaves every price unchanged (backward compatible).

Funding (perpetual futures):
- settlements every 8 hours at 00:00, 08:00 and 16:00 UTC by default, or at the
  timestamps of a funding series (for example Binance funding history, which can settle
  every 4 hours on some coins);
- a position pays a settlement when ``entry < settlement <= exit``;
- a positive rate means longs pay and shorts receive; a negative rate reverses it;
- each settlement is charged on the fraction still open at that time, valued at the
  entry price (the same estimate as ``bt3y_common.simulate`` and ``research/lab/replay.py``);
- the result is a cost in R (positive = paid, negative = received), divided by the
  initial risk per unit. Rate 0 or no series costs nothing (backward compatible).
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

DEFAULT_SLIPPAGE_BPS = 5.0
HOUR_MS = 3_600_000
FUNDING_INTERVAL_MS = 8 * HOUR_MS

_ENTRY_SIDES = {"entry"}
_MARKET_EXIT_SIDES = {"stop", "market_exit"}
_LIMIT_EXIT_SIDES = {"target"}


@dataclass(frozen=True)
class ExecutionCosts:
    """Cost assumptions for one backtest. Defaults: 5 bps per side, no funding."""

    slippage_bps: float = DEFAULT_SLIPPAGE_BPS
    stop_multiplier: float = 1.0
    funding_rate: float = 0.0  # constant rate per settlement, decimal (0.0001 = 0.01%)
    funding_interval_hours: float = 8.0

    def __post_init__(self) -> None:
        if self.slippage_bps < 0 or self.stop_multiplier < 0:
            raise ValueError("slippage_bps and stop_multiplier must be >= 0")
        if self.funding_interval_hours <= 0:
            raise ValueError("funding_interval_hours must be > 0")


def slipped_price(price: float, sign: int, side: str, slippage_bps: float,
                  *, stop_multiplier: float = 1.0) -> float:
    """``price`` after adverse slippage. ``sign`` = +1 long, -1 short."""
    if slippage_bps < 0:
        raise ValueError("slippage_bps must be >= 0")
    if sign not in (1, -1):
        raise ValueError("sign must be +1 (long) or -1 (short)")
    slip = slippage_bps / 10_000
    if side in _ENTRY_SIDES:
        return price * (1 + sign * slip)
    if side in _LIMIT_EXIT_SIDES:
        return price
    if side in _MARKET_EXIT_SIDES:
        if side == "stop":
            slip *= stop_multiplier
        return price * (1 - sign * slip)
    raise ValueError(f"unknown side {side!r}")


def funding_times_between(entry_ms: int, exit_ms: int, interval_ms: int = FUNDING_INTERVAL_MS) -> list[int]:
    """Settlement timestamps t with ``entry_ms < t <= exit_ms`` on the UTC interval grid."""
    if exit_ms <= entry_ms:
        return []
    first = (entry_ms // interval_ms + 1) * interval_ms
    return list(range(first, exit_ms + 1, interval_ms))


def _open_fraction_at(fills: list[tuple[int, float]], t: int) -> float:
    closed = sum(fraction for ms, fraction in fills if ms <= t)
    return max(0.0, 1.0 - closed)


def funding_cost_r(sign: int, entry: float, risk: float, entry_ms: int,
                   fills: list[tuple[int, float]], *, rate: float = 0.0,
                   series: tuple[list[int], list[float]] | None = None,
                   interval_ms: int = FUNDING_INTERVAL_MS) -> float:
    """Funding cost in R for one trade. ``fills`` = [(exit_ms, fraction_closed), ...].

    ``series`` = (timestamps_ms, rates) overrides the constant ``rate`` and the grid.
    """
    if risk <= 0:
        raise ValueError("risk must be > 0")
    if sign not in (1, -1):
        raise ValueError("sign must be +1 (long) or -1 (short)")
    if not fills:
        return 0.0
    fills = sorted(fills)
    exit_ms = fills[-1][0]
    if series is not None:
        keys, rates = series
        settlements = [(keys[q], rates[q]) for q in range(bisect_right(keys, entry_ms), bisect_right(keys, exit_ms))]
    else:
        if rate == 0.0:
            return 0.0
        settlements = [(t, rate) for t in funding_times_between(entry_ms, exit_ms, interval_ms)]
    cost = 0.0
    for t, r in settlements:
        cost += sign * r * entry * _open_fraction_at(fills, t)
    return cost / risk


def net_trade_r(*, gross_r: float, fees_r: float, slippage_r: float = 0.0, funding_r: float = 0.0) -> float:
    """Net R after fees, slippage and funding (all costs positive when paid)."""
    return gross_r - fees_r - slippage_r - funding_r
