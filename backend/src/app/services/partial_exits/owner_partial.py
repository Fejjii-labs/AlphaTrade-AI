"""Owner partial close ("close half of ETH"): the size, and how the ladder shrinks with it.

Pure functions, shared by the Telegram request check and the ladder step, so what the owner
is told is what the worker does.

Size: the share of what is open now, rounded DOWN to the instrument's lot. Refused when the
rounded size is zero or under the minimum order size, when it would leave less than the
minimum size open, or when it is all of the position (that is "close it").

Resize: the pending take-profit legs keep their share of the position. Each leg's unfilled
size is scaled by (open after) / (open before) and rounded down to the lot, so the legs never
add up to more than what is still open. With no runner the rounding crumbs go to the last leg,
so the legs still add up to the whole position; with a runner they stay in the runner. A leg
left under the minimum size is merged into the next leg (the last one into the previous), as
``build_exit_ladder`` does; a leg that cannot merge anywhere is dropped into the runner.
The result is a list of signed changes per leg, stored with the closing fill
(``ExitFill.leg_deltas``), so a restart rebuilds the same legs without recomputing.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
from typing import Literal

from app.services.partial_exits.ladder import InstrumentLimits
from app.services.partial_exits.position import PositionExitState

PartialRefusal = Literal["no_size", "below_minimum", "is_all", "leaves_dust"]


@dataclass(frozen=True, slots=True)
class PartialSize:
    quantity: Decimal | None  # contracts to close; None when refused
    refusal: PartialRefusal | None = None


def _floor_to_lot(value: Decimal, lot: Decimal) -> Decimal:
    return (value / lot).to_integral_value(rounding=ROUND_FLOOR) * lot


def size_partial_close(
    *, remaining: Decimal, fraction: Decimal, limits: InstrumentLimits
) -> PartialSize:
    """The contracts to close for ``fraction`` of ``remaining``, rounded down to the lot."""

    lot = limits.lot_size
    if lot <= 0 or remaining <= 0 or not 0 < fraction < 1:
        return PartialSize(None, "no_size")
    quantity = _floor_to_lot(remaining * fraction, lot)
    if quantity <= 0:
        return PartialSize(None, "no_size")
    if quantity < limits.minimum_quantity:
        return PartialSize(None, "below_minimum")
    left = remaining - quantity
    if left <= 0:
        return PartialSize(None, "is_all")
    if left < limits.minimum_quantity:
        return PartialSize(None, "leaves_dust")
    return PartialSize(quantity)


def plan_leg_resize(
    state: PositionExitState, quantity: Decimal, limits: InstrumentLimits
) -> tuple[tuple[int, Decimal], ...]:
    """Signed per-leg size changes for closing ``quantity`` now (see the module note)."""

    before = state.remaining_quantity
    after = before - quantity
    if quantity <= 0 or after <= 0 or before <= 0:
        return ()
    lot = limits.lot_size
    pending = list(state.pending_target_legs())
    opens = {order: state.leg_open(order) for order in pending}
    sized = {order: _floor_to_lot(opens[order] * after / before, lot) for order in pending}
    if pending and state.ladder.runner_leg is None and sum(opens.values()) == before:
        # No runner: the legs add up to the whole position; the crumbs go to the last leg.
        sized[pending[-1]] += after - sum(sized.values())

    def meets(order: int) -> bool:
        leg = state.ladder.leg(order)
        price = leg.price if leg is not None and leg.price is not None else state.entry_price
        return (
            sized[order] >= limits.minimum_quantity
            and sized[order] * price * limits.contract_multiplier >= limits.minimum_notional
        )

    kept: list[int] = []
    carry = Decimal("0")
    for index, order in enumerate(pending):
        sized[order] += carry
        carry = Decimal("0")
        if meets(order):
            kept.append(order)
        elif index + 1 < len(pending):
            carry = sized[order]
            sized[order] = Decimal("0")
        elif kept:
            sized[kept[-1]] += sized[order]
            sized[order] = Decimal("0")
        elif state.ladder.runner_leg is not None:
            sized[order] = Decimal("0")  # the runner carries it
    return tuple(
        (order, sized[order] - opens[order]) for order in pending if sized[order] != opens[order]
    )
