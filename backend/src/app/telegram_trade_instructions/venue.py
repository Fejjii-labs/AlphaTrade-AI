"""What the Telegram side needs to know about a BloFin trigger (Option 2). Pure values.

The executor reads the venue (``providers/exchange/governed_blofin_trigger.py``);
the inbound handler turns the state into row transitions and Telegram texts.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from app.providers.exchange.governed_blofin_trigger import TriggerStatus

ROUTE_VENUE = "venue"
ROUTE_WATCH = "watch"


@dataclass(frozen=True, slots=True)
class FillCheck:
    """The fill against the plan: inside the entry zone, past it (the actual risk in R
    of the planned risk), or beyond the stop (closed at once by the governed loop)."""

    outcome: str  # "in_zone" | "outside_zone" | "beyond_stop"
    risk_r: Decimal | None = None


@dataclass(frozen=True, slots=True)
class VenueFill:
    """The market order BloFin sent when the trigger fired."""

    order_id: str
    price: Decimal | None
    fill_ms: int | None  # BloFin's own clocks: order created -> last update (filled)
    check: FillCheck | None = None


@dataclass(frozen=True, slots=True)
class VenueTriggerState:
    """``live``, ``effective`` (with ``fill``), ``canceled``, ``failed``, ``absent`` or
    ``unreadable`` (proves nothing; ask again). ``absent`` is only final when the send
    is proven never to have reached BloFin (``send_settled``)."""

    state: str
    algo_id: str | None = None
    fill: VenueFill | None = None
    send_settled: bool = False

    @classmethod
    def from_status(cls, status: TriggerStatus, plan: object = None) -> VenueTriggerState:
        fill = None if status.order is None else _fill(status.order, plan)
        return cls(status.state, status.algo_id, fill)


def fill_check(plan: object, price: Decimal) -> FillCheck | None:
    """Compare a fill with the plan's entry zone and stop (a governed plan schema)."""

    try:
        exits = plan.risk_and_exits  # type: ignore[attr-defined]
        zone = plan.entry_zone  # type: ignore[attr-defined]
        is_long = plan.side.value == "BUY"  # type: ignore[attr-defined]
        stop = Decimal(exits.stop.value)
        lower, upper = Decimal(zone.lower), Decimal(zone.upper)
    except (AttributeError, InvalidOperation, TypeError):
        return None
    if (is_long and price <= stop) or (not is_long and price >= stop):
        return FillCheck("beyond_stop")
    if lower <= price <= upper:
        return FillCheck("in_zone")
    planned = (upper if is_long else lower) - stop
    if planned == 0:
        return FillCheck("outside_zone")
    return FillCheck("outside_zone", ((price - stop) / planned).quantize(Decimal("0.01")))


def _decimal(value: Any) -> Decimal | None:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() and parsed > 0 else None


def _fill(order: dict[str, Any], plan: object) -> VenueFill:
    price = _decimal(order.get("averagePrice")) or _decimal(order.get("avgPrice"))
    created, updated = order.get("createTime"), order.get("updateTime")
    fill_ms: int | None = None
    try:
        if created not in (None, "") and updated not in (None, ""):
            elapsed = int(str(updated)) - int(str(created))
            fill_ms = elapsed if 0 <= elapsed < 600_000 else None
    except ValueError:
        fill_ms = None
    check = None if price is None or plan is None else fill_check(plan, price)
    return VenueFill(
        order_id=str(order.get("orderId") or ""),
        price=price,
        fill_ms=fill_ms,
        check=check,
    )
