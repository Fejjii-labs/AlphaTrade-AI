"""What the Telegram side needs to know about a BloFin trigger (Option 2). Pure values.

The executor reads the venue (``providers/exchange/governed_blofin_trigger.py``);
the inbound handler turns the state into row transitions and Telegram texts.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from app.providers.exchange.governed_blofin_trigger import TriggerStatus, attached_tpsl_id

ROUTE_VENUE = "venue"
ROUTE_WATCH = "watch"


@dataclass(frozen=True, slots=True)
class VenueFill:
    """The market order BloFin sent when the trigger fired."""

    order_id: str
    price: Decimal | None
    fill_ms: int | None  # BloFin's own clocks: order created -> last update (filled)
    tpsl_id: str | None


@dataclass(frozen=True, slots=True)
class VenueTriggerState:
    """``live``, ``effective`` (with ``fill``), ``canceled``, ``failed``, ``absent`` or
    ``unreadable`` (proves nothing; ask again)."""

    state: str
    algo_id: str | None = None
    fill: VenueFill | None = None

    @classmethod
    def from_status(cls, status: TriggerStatus) -> VenueTriggerState:
        fill = None if status.order is None else _fill(status.order)
        return cls(status.state, status.algo_id, fill)


def _decimal(value: Any) -> Decimal | None:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() and parsed > 0 else None


def _fill(order: dict[str, Any]) -> VenueFill:
    price = _decimal(order.get("averagePrice")) or _decimal(order.get("avgPrice"))
    created, updated = order.get("createTime"), order.get("updateTime")
    fill_ms: int | None = None
    try:
        if created not in (None, "") and updated not in (None, ""):
            elapsed = int(str(updated)) - int(str(created))
            fill_ms = elapsed if 0 <= elapsed < 600_000 else None
    except ValueError:
        fill_ms = None
    return VenueFill(
        order_id=str(order.get("orderId") or ""),
        price=price,
        fill_ms=fill_ms,
        tpsl_id=attached_tpsl_id(order),
    )
