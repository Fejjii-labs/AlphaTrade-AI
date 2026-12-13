"""BloFin DEMO resting limit entries for Nested Continuation (owner approval, 9 Dec 2026).

With ``GOVERNED_DEMO_NESTED_LIMIT_ENTRY`` on (default off), a Nested entry of the governed
demo loop is one plain ``limit`` order at the signal price (the close of the confirmation
candle, rounded to the tick away from a worse fill) instead of a market order. It rests on
BloFin until the signal's own expiry (impulse candle close + the confirmation window), then
the bot cancels it: unfilled means no trade. This matches the lab candidate
``research/lab/candidates/nested-limit-signal-close.json``. See
``docs/blofin_limit_entries.md``.

The plan carries the limit as two hash-bound calculation inputs (price and rest end), so
every reader (submit, reconciliation, exit proof, the loop) sees the same terms and a
restart cannot change them. The plan's own ``valid_until`` stays the short send window:
the one POST must start within it, exactly as for a market entry.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any

LIMIT_PRICE_INPUT = "venue_limit_price"
LIMIT_UNTIL_INPUT = "venue_limit_rest_until"
LIMIT_FORMULA = "nested-signal-close-limit"


@dataclass(frozen=True, slots=True)
class VenueLimit:
    price: Decimal
    rest_until: datetime


def limit_price(signal_close: Decimal, tick: Decimal, *, is_long: bool) -> Decimal:
    """The signal close on the venue tick, never worse than it: down for a buy, up for a sell."""

    rounding = ROUND_FLOOR if is_long else ROUND_CEILING
    return (signal_close / tick).to_integral_value(rounding=rounding) * tick


def limit_inputs(
    *, signal_close: Decimal, price: Decimal, rest_until: datetime
) -> list[dict[str, object]]:
    """The plan's calculation inputs that mark it as a resting limit entry."""

    seconds = Decimal(int(rest_until.timestamp()))
    common = {"formula_id": LIMIT_FORMULA, "formula_version": "1"}
    return [
        {
            "name": LIMIT_PRICE_INPUT,
            "input_value": signal_close,
            "result_value": price,
            "unit": "USDT",
            **common,
            "precision": 18,
            "rounding_mode": "TICK_AWAY_FROM_WORSE_FILL",
            "conservative_remainder": abs(signal_close - price),
        },
        {
            "name": LIMIT_UNTIL_INPUT,
            "input_value": seconds,
            "result_value": seconds,
            "unit": "UNIX_SECONDS",
            **common,
            "precision": 0,
            "rounding_mode": "ROUND_FLOOR",
            "conservative_remainder": "0",
        },
    ]


def venue_limit(plan: object) -> VenueLimit | None:
    """The resting limit of a governed Nested plan, else None (a market entry)."""

    if getattr(plan, "schema_version", None) != "CanonicalTradePlanContentV1":
        return None
    rows: dict[str, list[Any]] = {LIMIT_PRICE_INPUT: [], LIMIT_UNTIL_INPUT: []}
    for item in getattr(plan, "calculation_inputs", ()):
        name = getattr(item, "name", None)
        if name in rows:
            rows[name].append(item)
    if not rows[LIMIT_PRICE_INPUT] and not rows[LIMIT_UNTIL_INPUT]:
        return None
    if len(rows[LIMIT_PRICE_INPUT]) != 1 or len(rows[LIMIT_UNTIL_INPUT]) != 1:
        raise ValueError("Ambiguous limit entry on the plan.")
    price_row, until_row = rows[LIMIT_PRICE_INPUT][0], rows[LIMIT_UNTIL_INPUT][0]
    if any(row.formula_id != LIMIT_FORMULA for row in (price_row, until_row)):
        raise ValueError("Unreadable limit entry on the plan.")
    price, seconds = Decimal(price_row.result_value), Decimal(until_row.result_value)
    if not price.is_finite() or price <= 0 or not seconds.is_finite() or seconds <= 0:
        raise ValueError("Unreadable limit entry on the plan.")
    return VenueLimit(price=price, rest_until=datetime.fromtimestamp(int(seconds), tz=UTC))


def attached_stop_entry(plan: object) -> bool:
    """An entry that rests on BloFin with its stop attached (a Telegram trigger or a Nested
    limit): its fill can come while the worker is down, so the stop rides on the order and
    BloFin rests it as its own TP/SL, linked to the entry by ``sourceOrderId``."""

    from app.providers.exchange.governed_blofin_trigger import venue_trigger

    return venue_trigger(plan) is not None or venue_limit(plan) is not None


def limit_sized_contracts(
    price: Decimal,
    *,
    stop: Decimal,
    risk: Decimal,
    allowance: Decimal,
    multiplier: Decimal,
    lot: Decimal,
    maximum: Decimal,
) -> Decimal:
    """Largest lot-aligned size whose loss at the stop fits ``risk``, from the limit price
    moved ``allowance`` (a rate) away from the stop. A resting order takes no book depth."""

    distance = abs(price - stop) + price * allowance
    affordable = min(maximum, risk / (distance * multiplier))
    return (affordable / lot).to_integral_value(rounding=ROUND_FLOOR) * lot
