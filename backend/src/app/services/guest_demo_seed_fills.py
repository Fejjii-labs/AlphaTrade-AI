"""Deterministic trade arithmetic for the guest demo seeder: legs, prices, P&L.

A trade is a list of exit legs (fraction of the position, result in R, kind). The weighted
average of the legs gives the exit price; gross P&L, fees and net P&L follow from the size.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import Decimal

from app.services.guest_demo_seed_common import (
    MARKETS,
    TAKER_FEE_RATE,
    is_long,
    money,
    quantize,
)

# Stop distance as a share of price, by timeframe.
STOP_PCT: dict[str, tuple[float, float]] = {
    "15m": (0.007, 0.012),
    "30m": (0.010, 0.016),
    "1h": (0.014, 0.022),
    "4h": (0.020, 0.030),
}
FIRST_TARGET_R = {"D-line": Decimal("1.0"), "Nested": Decimal("1.5"), "SFP": Decimal("1.5")}


@dataclass(frozen=True, slots=True)
class Leg:
    """One exit: ``fraction`` of the position closed at ``r`` times the initial risk."""

    fraction: Decimal
    r: Decimal
    kind: str  # "target" | "runner_stop" | "stop"


@dataclass(frozen=True, slots=True)
class Execution:
    entry: Decimal
    stop: Decimal
    exit_price: Decimal
    risk_per_unit: Decimal
    size: Decimal
    legs: tuple[Leg, ...]
    gross: Decimal
    fees: Decimal
    net: Decimal
    total_r: Decimal

    def price_at_r(self, r: Decimal, *, long: bool, tick: Decimal) -> Decimal:
        move = r * self.risk_per_unit
        return quantize(self.entry + move if long else self.entry - move, tick)


def _d(value: float) -> Decimal:
    return Decimal(str(round(value, 2)))


def win_legs(family: str, rng: random.Random) -> list[Leg]:
    """A stepped exit that ends in profit: partial take-profits, then a runner or a stop."""
    first = FIRST_TARGET_R.get(family, Decimal("1.0"))
    roll = rng.random()
    half, quarter = Decimal("0.5"), Decimal("0.25")
    if roll < 0.40:
        runner = _d(rng.uniform(float(first) * 2.5, float(first) * 4.0))
        return [
            Leg(half, first, "target"),
            Leg(quarter, first * 2, "target"),
            Leg(quarter, runner, "runner_stop"),
        ]
    if roll < 0.70:
        return [Leg(half, first, "target"), Leg(half, Decimal("0.05"), "runner_stop")]
    return [Leg(half, first, "target"), Leg(half, first * 2, "target")]


def loss_legs(rng: random.Random) -> list[Leg]:
    """A loss: usually the full stop with a little slippage, sometimes a manual early exit."""
    if rng.random() < 0.15:
        return [Leg(Decimal("1"), _d(-rng.uniform(0.4, 0.7)), "stop")]
    return [Leg(Decimal("1"), _d(-rng.uniform(1.0, 1.12)), "stop")]


def simple_legs(win: bool, rng: random.Random) -> list[Leg]:
    """Hand trades close in one piece."""
    if win:
        return [Leg(Decimal("1"), _d(rng.uniform(0.9, 3.2)), "target")]
    return [Leg(Decimal("1"), _d(-rng.uniform(0.5, 1.1)), "stop")]


def execute(
    *,
    symbol: str,
    direction: str,
    timeframe: str,
    entry: Decimal,
    risk_amount: Decimal,
    legs: list[Leg],
    rng: random.Random,
) -> Execution:
    """Size the position from the risk amount and fold the legs into prices and P&L."""
    market = MARKETS[symbol]
    long = is_long(direction)
    low, high = STOP_PCT[timeframe]
    risk_per_unit = max(
        quantize(entry * Decimal(str(round(rng.uniform(low, high), 5))), market.tick), market.tick
    )
    stop = entry - risk_per_unit if long else entry + risk_per_unit
    size = max(quantize(risk_amount / risk_per_unit, market.size_step), market.size_step)
    total_r = sum((leg.fraction * leg.r for leg in legs), Decimal("0"))
    move = total_r * risk_per_unit
    exit_price = quantize(entry + move if long else entry - move, market.tick)
    signed = (exit_price - entry) if long else (entry - exit_price)
    gross = money(size * signed)
    fees = money(size * (entry + exit_price) * TAKER_FEE_RATE)
    return Execution(
        entry=entry,
        stop=stop,
        exit_price=exit_price,
        risk_per_unit=risk_per_unit,
        size=size,
        legs=tuple(legs),
        gross=gross,
        fees=fees,
        net=gross - fees,
        total_r=total_r,
    )


def forced_close(
    *,
    symbol: str,
    direction: str,
    entry: Decimal,
    margin: Decimal,
    leverage: int,
    loss_fraction: Decimal,
) -> Execution:
    """A position that loses ``loss_fraction`` of its margin (about 1 for a liquidation)."""
    market = MARKETS[symbol]
    long = is_long(direction)
    size = max(quantize(margin * leverage / entry, market.size_step), market.size_step)
    move = quantize(entry * loss_fraction / leverage, market.tick)
    exit_price = entry - move if long else entry + move
    signed = (exit_price - entry) if long else (entry - exit_price)
    gross = money(size * signed)
    fees = money(size * (entry + exit_price) * TAKER_FEE_RATE)
    risk = max(quantize(entry * Decimal("0.01"), market.tick), market.tick)
    stop = entry - risk if long else entry + risk
    return Execution(
        entry=entry,
        stop=stop,
        exit_price=exit_price,
        risk_per_unit=risk,
        size=size,
        legs=(Leg(Decimal("1"), gross / (size * risk), "stop"),),
        gross=gross,
        fees=fees,
        net=gross - fees,
        total_r=gross / (size * risk),
    )
