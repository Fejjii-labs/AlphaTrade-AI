"""Telegram message for a stepped-exit update on a bot BloFin demo trade.

One message per ladder step that records something new: a take-profit fill
(TP1, TP2, ..., a resting limit or a bot market close, partial fills included),
the runner closing at its trailing stop, or the stop moving (break-even after
TP1, or a trailing move). A fill and a stop move recorded in the same step make
one combined message.

Exactly once: the event is the first time a fill id or a stop-move key enters
the durable ``position_exit_events`` record. The caller compares the record
before and after the step and queues the message on the same session, so it
is sent after commit only, and a restart or replay that records nothing new
sends nothing. The dedup key names the trade, the legs, the fill ids and the
move keys, so a burst of identical events in one process queues one send.

Trailing moves are messaged only when the stop has moved at least
``TRAIL_MESSAGE_MIN_R`` (0.25R of the initial risk) since the last messaged
stop. That decision is a pure walk over the recorded moves, so a replay makes
the same decision and nothing extra is stored.

Code ``demo_trade_update`` is a default safety-alert code (sent when the
existing bot token and chat id are set) and can be switched off in Settings ->
Alerts ("Take-profit and stop updates"). Never sent for a guest sandbox; the
real-money journal mirror has no ladder and never reaches this path.

Figures: BloFin's fill price and size. Dollars are after fees estimated at the
BloFin taker rate on entry and exit of this part (the per-fill fee is not on
the fill), labelled as estimated; R is the part's dollar result over the dollar
risk of the whole position at the plan stop, so the parts of a trade add up to
its R. The "next target" shows its price, its R from the entry, and the dollars the
rest of that leg makes if it fills there (``target_net_dollars``, the same estimate),
for example ``TP2 120 (4.00R ≈ +$3.97 on 20%)``; the open page shows the same per
target. Plain text: no ids, hashes or exit codes.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from app.schemas.common import TradeDirection
from app.services.demo_trade_telegram import (
    _coin,
    _money,
    _price,
    _signed_r,
    _text,
    r_multiple,
    share_text,
    target_net_dollars,
    target_r_and_dollars,
)
from app.services.partial_exits.demo import OWNER_MOVE_PREFIX
from app.services.partial_exits.position import (
    BREAKEVEN_MOVE_KEY,
    ExitFill,
    PositionExitState,
    StopMove,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.core.config import Settings

DEMO_TRADE_UPDATE = "demo_trade_update"
TRAIL_MESSAGE_MIN_R = Decimal("0.25")


@dataclass(frozen=True, slots=True)
class LadderUpdate:
    """What one step newly recorded that is worth a message."""

    fills: tuple[ExitFill, ...]
    stop_move: StopMove | None
    state: PositionExitState
    event_keys: tuple[str, ...]


def demo_ladder_pages_enabled(settings: Settings) -> bool:
    from app.services.demo_trade_telegram import demo_trade_pages_enabled

    return demo_trade_pages_enabled(settings, DEMO_TRADE_UPDATE)


def _risk_per_unit(state: PositionExitState) -> Decimal:
    if state.direction is TradeDirection.LONG:
        return state.entry_price - state.initial_stop
    return state.initial_stop - state.entry_price


def messaged_stop_move_keys(state: PositionExitState) -> tuple[str, ...]:
    """Keys of the recorded stop moves that get a message, in effective order.

    A move that did not tighten the stop moved nothing and is skipped. The
    break-even move is always messaged; a trailing move only once the stop is
    at least ``TRAIL_MESSAGE_MIN_R`` from the last messaged stop.
    """

    risk = _risk_per_unit(state)
    last = state.initial_stop
    keys: list[str] = []
    for move in sorted(state.stop_moves, key=lambda item: (item.effective_at, item.key)):
        if not move.tightened or move.new_stop == last:
            continue
        too_small = risk > 0 and abs(move.new_stop - last) < TRAIL_MESSAGE_MIN_R * risk
        owner = move.key.startswith(OWNER_MOVE_PREFIX)
        if move.reason == "trail" and too_small and not owner:
            continue
        keys.append(move.key)
        last = move.new_stop
    return tuple(keys)


def ladder_update(
    *,
    before_fill_ids: frozenset[str],
    before_move_keys: frozenset[str],
    after: PositionExitState,
) -> LadderUpdate | None:
    """The new take-profit fills and the newest messaged stop move, or None."""

    fills = tuple(
        fill
        for fill in after.fills
        if fill.fill_id not in before_fill_ids and fill.kind in ("target", "runner_stop")
    )
    new_keys = [key for key in messaged_stop_move_keys(after) if key not in before_move_keys]
    move = next((m for m in after.stop_moves if new_keys and m.key == new_keys[-1]), None)
    if not fills and move is None:
        return None
    return LadderUpdate(
        fills=fills,
        stop_move=move,
        state=after,
        event_keys=(*(f.fill_id for f in fills), *(f"stop:{k}" for k in new_keys)),
    )


_percent = share_text


def _leg_label(state: PositionExitState, leg_order: int | None) -> str:
    return "Runner" if leg_order is None else f"TP{leg_order}"


def _part_line(
    state: PositionExitState,
    fills: Sequence[ExitFill],
    *,
    contract_multiplier: Decimal,
) -> str:
    quantity = sum((fill.quantity for fill in fills), Decimal("0"))
    price = sum((fill.quantity * fill.price for fill in fills), Decimal("0")) / quantity
    coins = quantity * contract_multiplier
    net = target_net_dollars(
        direction=state.direction, entry_price=state.entry_price, price=price, coins=coins
    )
    line = (
        f"Closed {_percent(quantity, state.ladder.position_quantity)} at "
        f"{_price(price.normalize())} · {_money(net)}"
    )
    risk = _risk_per_unit(state) * state.ladder.position_quantity * contract_multiplier
    if risk > 0:
        line += f" ({_signed_r(net / risk)})"
    return line + " on this part, after est. fees"


def _remaining_line(state: PositionExitState, *, contract_multiplier: Decimal) -> str:
    if state.is_closed:
        return "Remaining: none, trade closed"
    remaining = _percent(state.remaining_quantity, state.ladder.position_quantity)
    pending = state.pending_target_legs()
    if pending:
        leg = state.ladder.leg(pending[0])
        target = f"TP{pending[0]}"
        if leg and leg.price:
            # What is left of this leg, at its price: the figure its "TP hit" message
            # will show if it fills there (same fee estimate).
            reward = target_r_and_dollars(
                r_multiple(
                    direction=state.direction,
                    entry_price=state.entry_price,
                    stop_price=state.initial_stop,
                    price=leg.price,
                ),
                direction=state.direction,
                entry_price=state.entry_price,
                price=leg.price,
                coins=state.leg_open(pending[0]) * contract_multiplier,
                position_coins=state.ladder.position_quantity * contract_multiplier,
            )
            target += f" {_price(leg.price)} ({reward})"
        return f"Remaining: {remaining} · next target {target}"
    if state.ladder.runner_leg is not None:
        return f"Remaining: {remaining} · runner trails the stop"
    return f"Remaining: {remaining}"


def _stop_line(state: PositionExitState, move: StopMove) -> str:
    level = _price(move.new_stop.normalize())
    if move.key.startswith(OWNER_MOVE_PREFIX):
        what = "break-even" if move.reason == "breakeven" else level
        return f"🛡️ Stop moved to {what} as you asked: {level}"
    if move.key == BREAKEVEN_MOVE_KEY:
        return f"🛡️ Stop moved to break-even: {level}"
    locked = r_multiple(
        direction=state.direction,
        entry_price=state.entry_price,
        stop_price=state.initial_stop,
        price=move.new_stop,
    )
    return f"🛡️ Stop trailed to {level} (locks {locked})"


def format_demo_ladder_update_text(
    update: LadderUpdate,
    *,
    symbol: str,
    strategy: str,
    timeframe: str,
    contract_multiplier: Decimal = Decimal("1"),
) -> str:
    state = update.state
    side = "long" if state.direction is TradeDirection.LONG else "short"
    label = " ".join(part for part in (_text(strategy, 60), _text(timeframe, 16)) if part)
    trade = f"{_coin(symbol)} {side}" + (f" ({label})" if label else "")

    by_leg: dict[int | None, list[ExitFill]] = {}
    for fill in update.fills:
        by_leg.setdefault(fill.leg_order if fill.kind == "target" else None, []).append(fill)
    lines: list[str] = []
    if by_leg:
        heads: list[str] = []
        for leg_order in by_leg:
            if leg_order is None:
                heads.append("Runner closed at the trailing stop")
                continue
            leg = state.ladder.leg(leg_order)
            complete = leg is not None and state.leg_open(leg_order) <= 0
            heads.append(f"TP{leg_order} {'hit' if complete else 'partly filled'}")
        icon = "🏁" if list(by_leg) == [None] else "🎯"
        lines.append(f"{icon} {' · '.join(heads)}: {trade}")
        many = len(by_leg) > 1
        for leg_order, fills in by_leg.items():
            part = _part_line(state, fills, contract_multiplier=contract_multiplier)
            if many:
                part = f"{_leg_label(state, leg_order)}: {part[0].lower()}{part[1:]}"
            lines.append(part)
        if update.stop_move is not None:
            lines.append(_stop_line(state, update.stop_move))
    else:
        assert update.stop_move is not None
        move = update.stop_move
        what = (
            "moved as you asked"
            if move.key.startswith(OWNER_MOVE_PREFIX)
            else "moved to break-even"
            if move.key == BREAKEVEN_MOVE_KEY
            else "trailed"
        )
        lines.append(f"🛡️ Stop {what}: {trade}")
        lines.append(_stop_line(state, move).removeprefix("🛡️ "))
    lines.append(_remaining_line(state, contract_multiplier=contract_multiplier))
    return "\n".join(lines)


def queue_demo_ladder_update_telegram(
    session: Session,
    settings: Settings,
    *,
    organization_id: UUID,
    trade_key: UUID,
    update: LadderUpdate,
    symbol: str,
    strategy: str,
    timeframe: str,
    contract_multiplier: Decimal,
) -> bool:
    """Queue the update; sent after commit. False when off, switched off or a guest sandbox."""

    from app.core.guest_sandbox import organization_is_guest
    from app.services.notifications.message_switches import telegram_message_switched_on
    from app.services.paper_exit_monitor import ExitMonitorAlert
    from app.services.safety_alerts import queue_safety_alert

    if not demo_ladder_pages_enabled(settings):
        return False
    if organization_is_guest(session, organization_id):
        return False
    if not telegram_message_switched_on(session, organization_id, DEMO_TRADE_UPDATE):
        return False  # switched off in Settings -> Alerts
    body = format_demo_ladder_update_text(
        update,
        symbol=symbol,
        strategy=strategy,
        timeframe=timeframe,
        contract_multiplier=contract_multiplier,
    )
    # One key per (trade, fills, stop moves): the fill ids name leg, order and venue trade.
    events = hashlib.sha256("|".join(update.event_keys).encode()).hexdigest()[:32]
    queue_safety_alert(
        session,
        settings,
        ExitMonitorAlert(
            code=DEMO_TRADE_UPDATE,
            severity="info",
            message=body,
            fields={"dedup_key": f"{DEMO_TRADE_UPDATE}:{trade_key}:{events}"},
            telegram_verbatim=True,
            background=True,
        ),
    )
    return True


def queue_owner_stop_skipped_telegram(
    session: Session,
    settings: Settings,
    *,
    organization_id: UUID,
    trade_key: UUID,
    sequence: int,
    symbol: str,
    detail: str,
) -> bool:
    """Queue "Stop move not applied: <reason>" for an owner stop move the ladder skipped
    (sent after commit, once per request). False when off, switched off or a guest sandbox."""

    from app.core.guest_sandbox import organization_is_guest
    from app.services.notifications.message_switches import telegram_message_switched_on
    from app.services.paper_exit_monitor import ExitMonitorAlert
    from app.services.safety_alerts import queue_safety_alert

    if not demo_ladder_pages_enabled(settings):
        return False
    if organization_is_guest(session, organization_id):
        return False
    if not telegram_message_switched_on(session, organization_id, DEMO_TRADE_UPDATE):
        return False
    queue_safety_alert(
        session,
        settings,
        ExitMonitorAlert(
            code=DEMO_TRADE_UPDATE,
            severity="info",
            message=f"Stop move not applied: {_coin(symbol)}: {_text(detail, 160)}. "
            "The stop stays where it was.",
            fields={"dedup_key": f"{DEMO_TRADE_UPDATE}:{trade_key}:stop_skipped:{sequence}"},
            telegram_verbatim=True,
            background=True,
        ),
    )
    return True


PARTIAL_REFUSAL_WORDS = {
    "no_size": "that share rounds down to nothing at BloFin's smallest step",
    "below_minimum": "that share is under BloFin's smallest order size",
    "is_all": "that share is all of it",
    "leaves_dust": "it would leave less than BloFin's smallest position open",
    "expired": "I couldn't send it in time (what BloFin holds didn't match my record)",
    "send_failed": "BloFin didn't accept the order",
    "attached_stop": "this trade's stop on BloFin is tied to the whole position",
    "limits_unknown": "I can't read the trade's size limits",
}


def partial_close_text(
    *,
    state: PositionExitState,
    symbol: str,
    contract_multiplier: Decimal,
    done: bool,
    reason: str,
    quantity: Decimal,
    price: Decimal | None,
) -> str:
    """ "Closed half of ETH as you asked ..." or why it could not be done (plain words)."""

    side = "long" if state.direction is TradeDirection.LONG else "short"
    name = f"{_coin(symbol)} {side}"
    if not done:
        why = PARTIAL_REFUSAL_WORDS.get(reason, "it could not be done")
        advice = (
            " Say 'close all' to close all of it."
            if reason in ("no_size", "below_minimum", "is_all", "leaves_dust", "attached_stop")
            else ""
        )
        return f"Didn't close part of {name}: {why}. Nothing changed.{advice}"
    before = state.remaining_quantity + quantity
    coins = quantity * contract_multiplier
    line = f"Closed {share_text(quantity, before)} of {name} as you asked"
    if price is not None:
        net = target_net_dollars(
            direction=state.direction, entry_price=state.entry_price, price=price, coins=coins
        )
        line += f": {_price(coins.normalize())} {_coin(symbol)} at {_price(price.normalize())}"
        line += f" ({_money(net)} on this part, after est. fees)"
    left = state.remaining_quantity * contract_multiplier
    line += f".\nStill open: {_price(left.normalize())} {_coin(symbol)}"
    if state.pending_target_legs():
        line += ". Take-profits resized to what's left"
    line += f"; the stop at {_price(state.current_stop.normalize())} covers all of it."
    return line


def queue_owner_partial_close_telegram(
    session: Session,
    settings: Settings,
    *,
    organization_id: UUID,
    trade_key: UUID,
    sequence: int,
    symbol: str,
    state: PositionExitState,
    contract_multiplier: Decimal,
    done: bool,
    reason: str,
    quantity: Decimal,
    price: Decimal | None,
) -> bool:
    """Queue the owner's answer to a partial close (sent after commit, once per request).
    False when off, switched off or a guest sandbox."""

    from app.core.guest_sandbox import organization_is_guest
    from app.services.notifications.message_switches import telegram_message_switched_on
    from app.services.paper_exit_monitor import ExitMonitorAlert
    from app.services.safety_alerts import queue_safety_alert

    if not demo_ladder_pages_enabled(settings):
        return False
    if organization_is_guest(session, organization_id):
        return False
    if not telegram_message_switched_on(session, organization_id, DEMO_TRADE_UPDATE):
        return False
    queue_safety_alert(
        session,
        settings,
        ExitMonitorAlert(
            code=DEMO_TRADE_UPDATE,
            severity="info",
            message=partial_close_text(
                state=state,
                symbol=symbol,
                contract_multiplier=contract_multiplier,
                done=done,
                reason=reason,
                quantity=quantity,
                price=price,
            ),
            fields={"dedup_key": f"{DEMO_TRADE_UPDATE}:{trade_key}:partial:{sequence}"},
            telegram_verbatim=True,
            background=True,
        ),
    )
    return True
