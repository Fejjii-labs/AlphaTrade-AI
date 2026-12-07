"""Partial-exit management for one governed BloFin demo position.

Bot-managed: no exchange-side TP/SL is used for a ladder, because BloFin does
not document how an attached or standalone TP/SL is sized after the position
is partly reduced. Each step reads the mark and closes with market
``reduceOnly`` orders on the closing side only, so no call here can open or
add to a position. One ``step``:

1. Gates first, before any venue call: the demo flag (which also requires the
   demo exchange mode and real trading off), then the hold. The kill switch,
   the worker pause and the daily loss lock stop new risk, not risk
   reduction: they block target closes only, and a crossed stop still closes
   the remainder (a ladder has no exchange-side stop). Any other hold reason,
   an unreadable gate included, reads and writes nothing.
2. Our closing orders (client id prefix) and their fills are folded into the
   durable state. A duplicate fill counts once and arrival order does not
   matter. An order of ours that is not reduce-only on the closing side, an
   unknown client id, or a fill that would overfill a leg or the position
   holds for an operator; only a crossed stop, at the recorded stop, still
   closes what is left on our side. A close still live at the venue holds
   too, with no new order; the stop close follows once it is resolved.
3. The planned stop is computed: initial, breakeven plus costs after a
   complete TP1 (unless ``breakeven=False``), then the closed-candle runner
   trail. Moves are recorded and never loosen.
4. A crossed stop closes the whole remainder. If the venue position differs
   from the recorded remainder, the step holds, except that a crossed stop
   still closes what is left of the position on the closing side, up to the
   remainder. Otherwise, with no hold, every pending target leg whose price is
   reached is closed for its unfilled quantity. A close the venue refuses
   (including a failed account identity check) is sent no further.

Backup stop (opt-in, ``backup_stop=True``): after the closes are decided, one
whole-position stop order rests on BloFin at the current stop, placed if missing
and moved only to tighten (break-even, trail), also in a step that sends target
closes. It is a safety net for when the bot is down; BloFin cancels it when the
position closes. It is skipped when the venue position differs from the record
or the stop is already crossed (the bot closes then), and a failure pages
Telegram: it never holds or blocks a close.

Resting targets (opt-in, ``resting_targets=True``, audit H-2): the bot-side target
check only sees the price once per cycle, so a wick that touches a target and
reverses is missed (the backtest fills it). With the flag on, each pending
target leg also rests as one reduce-only LIMIT order at the leg price for the
leg's unfilled size (client id ``...r<leg>n<attempt>``), so BloFin fills it on
touch. The fill is read like any other close (the leg's ``target`` fill). A leg
with a live resting order is never also closed at market. Stops and trailing
moves leave resting orders alone; a crossed stop, a closed ladder or a flat
position cancels them first. The kill switch, the worker pause and the loss
lock do not stop placing them (they only reduce the position). A failed
placement pages and that leg falls back to the cycle check. Never more resting
size than the venue position.

Owner close (``step(close_requested=True)``): the owner asked the bot to close the
trade now. Only when the venue position matches the record and the request has sends
left, our resting targets are cancelled (and not rested again while it is open), then
ONE reduce-only market close for exactly the recorded remainder is sent (client id
``...cn<attempt>``, one past the highest ``cn`` attempt seen, at most 999). Its fills
are recorded as ``stop`` fills with the reason ``owner_close`` in their evidence. The
kill switch, the worker pause and the loss lock do not stop it (it only reduces the
position); the operator holds do (``_hold_with_stop``), and so does a close still in
flight. When nothing is sent (mismatch, a target that will not cancel, this request's
``MAX_OWNER_CLOSE_ATTEMPTS`` sends used up, no id left), the normal step runs in the
same call: the crossed stop closes, targets close (never a leg whose resting order the
owner close just cancelled), and the backup stop is placed or tightened. Resting orders
an owner close cancelled never count toward ``MAX_RESTING_ATTEMPTS``. After
a send (or a send that raised) no other close goes in that step, but the backup stop is
still placed if missing and only tightened. BloFin cancels the backup stop when the
position closes (checked on the demo on 26 Nov 2026); if one still rests once an owner
close's recorded fills have closed the ladder and the position is flat, the step
cancels it (the exit proof waits on any pending TP/SL). Any ``cn`` order of ours is
read as an owner close, so it is explained, not an ``unexplained_order``.

Client order ids are ``pe`` + 20 hex of SHA-256(command id) + ``t<leg>``, ``x`` or ``c``
(owner close) + ``n<attempt>``, where the attempt counts our earlier orders for that
leg (or of that kind). A restart therefore reuses the id of a close that was never
accepted, and a close that was accepted but only partly filled is completed by the
next attempt for the unfilled remainder only.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Literal, Protocol, cast
from uuid import UUID

from app.core.config import Settings
from app.schemas.common import TradeDirection
from app.services.partial_exits.flags import BLOFIN_DEMO_VENUE, partial_exits_enabled
from app.services.partial_exits.owner_partial import plan_leg_resize, size_partial_close
from app.services.partial_exits.paper_terms import PartialExitTerms
from app.services.partial_exits.position import (
    ExitFill,
    PositionExitState,
    StopMove,
    apply_fill,
    apply_stop_move,
    breakeven_stop,
    plan_breakeven_move,
    rebuild_position_state,
    tighter_stop,
)
from app.services.partial_exits.runner import ClosedBar, trail_runner_stop

CloseState = Literal["live", "partially_filled", "filled", "canceled"]
_IN_FLIGHT: frozenset[str] = frozenset({"live", "partially_filled"})
# Holds that stop new risk but never risk reduction: a crossed stop still
# closes. Any other reason (an unreadable gate, for one) holds every call.
STOP_ONLY_HOLD_REASONS: frozenset[str] = frozenset(
    {"kill_switch_active", "worker_paused", "daily_loss_lock"}
)
_SUFFIX = re.compile(
    r"(?:t(?P<leg>[1-9][0-9]?)|r(?P<rleg>[1-9][0-9]?)|(?P<owner>c)|p(?P<pseq>[1-9][0-9]{0,2})|x)"
    r"n(?P<attempt>[0-9]{1,3})"
)
# A resting limit that is cancelled or refilled by anything but us is replaced at most
# this many times per leg; after that the leg falls back to the cycle check.
MAX_RESTING_ATTEMPTS = 3
# Sends per owner close request (accepted or raised) before the step stops sending and
# pages; the loop then refuses the request. A new request starts at zero. Normal
# management goes on throughout.
MAX_OWNER_CLOSE_ATTEMPTS = 5
OWNER_CLOSE_REASON = "owner_close"
# Owner partial close (Telegram "close half of ETH"): one reduce-only market order per
# request, client id ``...p<request sequence>n<attempt>``. Its fills are recorded as ``stop``
# fills with this reason (and the leg resize) in their evidence.
OWNER_PARTIAL_REASON = "owner_partial"
# An unsent partial close expires (the owner meant "now"; it must not fire an hour later),
# a send that raised is tried this many times, a sent order never expires.
PARTIAL_CLOSE_EXPIRES = timedelta(minutes=5)
MAX_PARTIAL_CLOSE_FAILURES = 3
# Owner stop moves (Telegram, docs/plans/2026-12-07-telegram-control-gate.md A3) are
# keyed ``owner:<request sequence>``. They are stored with the existing ``breakeven`` /
# ``trail`` reasons (the table's CHECK lists only those; widening it is a migration).
OWNER_MOVE_PREFIX = "owner:"
_AFTER = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class OwnerStopTarget:
    """One owner stop move request: a price, or the bot's own break-even level."""

    sequence: int
    stop: Decimal | None
    breakeven: bool
    requested_at: datetime


@dataclass(frozen=True, slots=True)
class OwnerPartialTarget:
    """One owner partial close request not yet answered: a share (0 < f < 1) of what is open."""

    sequence: int
    fraction: Decimal
    requested_at: datetime
    failures: int = 0


@dataclass(frozen=True, slots=True)
class PartialReport:
    """What the step did about the oldest open partial close request.

    done      - BloFin filled our order (``quantity`` contracts at ``price``), recorded;
    sent      - our order was accepted this step (its fill is read next step);
    failed    - the send raised (it may still have landed: read back next step);
    waiting   - a resting target would not cancel / the position could not be re-read;
    mismatch  - the venue position differs from the record: nothing sent;
    refused   - will not be done (``reason``): too small, would leave dust, expired, ...
    """

    sequence: int
    status: Literal["done", "sent", "failed", "waiting", "mismatch", "refused"]
    reason: str = ""
    quantity: Decimal = Decimal("0")
    price: Decimal | None = None
    cancelled: tuple[str, ...] = ()
    alerts: tuple[str, ...] = ()


def _after_moves(state: PositionExitState, at: datetime) -> datetime:
    """``at``, or just after the latest recorded move: a new move must never sort before
    a move it was computed after, or the durable rebuild would see it widen."""

    latest = max((move.effective_at for move in state.stop_moves), default=None)
    return at if latest is None or at > latest else latest + _AFTER


@dataclass(frozen=True, slots=True)
class OwnerStopSkip:
    """An owner stop move the ladder will not apply, and why (told to the owner once)."""

    sequence: int
    reason: str
    detail: str


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def plan_owner_moves(
    state: PositionExitState, requests: Sequence[OwnerStopTarget]
) -> tuple[StopMove, ...]:
    """Owner stop moves not yet recorded that **tighten** the stop, in request order.

    A price is rounded to the tick away from the market (a long's stop down, a short's
    up), so it never sits closer to the price than asked. Break-even is the bot's own
    level (entry plus costs, ``breakeven_stop``). A level that is not tighter than the
    current stop is skipped: Telegram never loosens a stop."""

    return plan_owner_moves_detailed(state, requests)[0]


def plan_owner_moves_detailed(
    state: PositionExitState, requests: Sequence[OwnerStopTarget]
) -> tuple[tuple[StopMove, ...], tuple[OwnerStopSkip, ...]]:
    """``plan_owner_moves`` plus the requests it did not apply, each with its reason."""

    long = state.direction is TradeDirection.LONG
    moves: list[StopMove] = []
    skips: list[OwnerStopSkip] = []
    working = state
    for request in sorted(requests, key=lambda item: item.sequence):
        key = f"{OWNER_MOVE_PREFIX}{request.sequence}"
        if working.is_closed or working.has_move(key):
            continue
        if request.breakeven:
            level: Decimal | None = breakeven_stop(
                direction=working.direction,
                entry_price=working.entry_price,
                cost_per_unit=working.cost_per_unit,
                tick_size=working.tick_size,
            )
        elif request.stop is not None and working.tick_size > 0:
            ticks = request.stop / working.tick_size
            rounding = ROUND_FLOOR if long else ROUND_CEILING
            level = ticks.to_integral_value(rounding=rounding) * working.tick_size
        else:
            level = None
        current = working.current_stop
        if level is None or level <= 0:
            skips.append(OwnerStopSkip(request.sequence, "unreadable", "the level was unreadable"))
            continue
        what = "break-even" if request.breakeven else _plain(level)
        if level == current or tighter_stop(working.direction, current, level) != level:
            skips.append(
                OwnerStopSkip(
                    request.sequence,
                    "not_tighter",
                    f"{what} is not tighter than the stop now at {_plain(current)}",
                )
            )
            continue  # looser: never applied
        move = StopMove(
            key=key,
            reason="breakeven" if request.breakeven else "trail",
            previous_stop=current,
            new_stop=level,
            effective_at=_after_moves(working, request.requested_at),
            tightened=True,
        )
        outcome = apply_stop_move(working, move)
        if outcome.status == "applied":
            working = outcome.state
            moves.append(move)
        else:
            skips.append(
                OwnerStopSkip(request.sequence, "refused", f"{what} was refused by the ladder")
            )
    return tuple(moves), tuple(skips)


def _crossed(mark: Decimal, stop: Decimal, *, long: bool) -> bool:
    return mark <= stop if long else mark >= stop


def _attempt_number(prefix: str, client_order_id: str) -> int:
    match = _SUFFIX.fullmatch(client_order_id[len(prefix) :])
    return int(match["attempt"]) if match else 0


@dataclass(frozen=True, slots=True)
class VenueCloseOrder:
    order_id: str
    client_order_id: str
    side: str
    size: Decimal
    filled: Decimal
    reduce_only: bool
    state: CloseState


@dataclass(frozen=True, slots=True)
class VenueExitFill:
    order_id: str
    trade_id: str
    client_order_id: str
    quantity: Decimal
    price: Decimal
    occurred_at: datetime


class DemoReduceOnlyVenue(Protocol):
    def closing_orders(self, client_prefix: str) -> tuple[VenueCloseOrder, ...]: ...

    def exit_fills(self, order_ids: tuple[str, ...]) -> tuple[VenueExitFill, ...]: ...

    def position_quantity(self) -> Decimal:
        """Signed net position on the plan's instrument (short is negative)."""
        ...

    def mark_price(self) -> Decimal: ...

    def place_reduce_only_market(
        self, *, client_order_id: str, side: str, size: Decimal
    ) -> str: ...


class RestingTargetVenue(Protocol):
    """Optional venue port for resting targets (reduce-only limit orders)."""

    def place_reduce_only_limit(
        self, *, client_order_id: str, side: str, size: Decimal, price: Decimal
    ) -> str: ...

    def cancel_closing_order(self, order_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class DemoExitRecord:
    fills: tuple[ExitFill, ...] = ()
    stop_moves: tuple[StopMove, ...] = ()
    # Fills of the owner's close (recorded as ``stop`` fills with this reason).
    owner_close_fill_ids: frozenset[str] = frozenset()
    # Fills of an owner partial close: (fill id, request sequence).
    partial_fills: tuple[tuple[str, int], ...] = ()


class DemoExitStore(Protocol):
    def load(self, command_id: UUID) -> DemoExitRecord: ...

    def save(self, command_id: UUID, record: DemoExitRecord) -> None: ...


@dataclass(frozen=True, slots=True)
class DemoLadderPosition:
    organization_id: UUID
    command_id: UUID
    terms: PartialExitTerms


# What the owner close did this step (``DemoStepReport.owner_close``):
# sent      - our close was accepted by BloFin;
# failed    - the send raised (refused, or the outcome is unknown): no other close this step;
# waiting   - a resting target could not be cancelled, or the position not re-read;
# mismatch  - the venue position differs from the record;
# exhausted - this request used up MAX_OWNER_CLOSE_ATTEMPTS sends;
# no_id     - the next ``cn`` attempt number would not fit the client id (over 999).
# Except after "sent" and "failed", the normal protective step runs in the same call.
OwnerCloseOutcome = Literal["", "sent", "failed", "waiting", "mismatch", "exhausted", "no_id"]
MAX_ATTEMPT_NUMBER = 999  # ``n<attempt>`` is 1-3 digits (``_SUFFIX``)


@dataclass(frozen=True, slots=True)
class DemoStepReport:
    status: Literal["disabled", "held", "managed", "closed"]
    reason: str = ""
    alerts: tuple[str, ...] = ()
    placed: tuple[str, ...] = ()
    owner_close: OwnerCloseOutcome = ""
    # The owner close order sent this step (never a backup-stop label).
    owner_sent: tuple[str, ...] = ()
    # Resting target orders the owner close cancelled this step (they never count
    # toward MAX_RESTING_ATTEMPTS: the caller passes them back as excluded).
    owner_cancelled: tuple[str, ...] = ()
    # The owner partial close this step worked on (None when none is open).
    partial: PartialReport | None = None
    # Resting targets cancelled because they were larger than their leg (never counted as
    # failed resting attempts; the caller records and passes them back like ``owner_cancelled``).
    resized_cancelled: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _OwnerAttempt:
    kind: OwnerCloseOutcome
    held: Decimal
    alerts: tuple[str, ...] = ()
    placed: tuple[str, ...] = ()
    cancelled: frozenset[str] = frozenset()


class GovernedDemoPartialExitManager:
    def __init__(
        self,
        *,
        settings: Settings,
        venue: DemoReduceOnlyVenue,
        store: DemoExitStore,
        hold: Callable[[UUID], str | None],
        backup_stop: bool = False,
        breakeven: bool = True,
        resting_targets: bool = False,
    ) -> None:
        self._settings = settings
        self._venue = venue
        self._store = store
        self._hold = hold
        self._backup_stop = backup_stop
        self._breakeven = breakeven
        self._resting_targets = resting_targets
        # Owner stop moves the latest step did not apply (the caller tells the owner once).
        self.owner_skips: tuple[OwnerStopSkip, ...] = ()

    @staticmethod
    def client_prefix(command_id: UUID) -> str:
        # A digest of the whole id: two commands never share a prefix by
        # sharing their leading UUID digits. 26 characters at most in all.
        return f"pe{hashlib.sha256(command_id.bytes).hexdigest()[:20]}"

    @classmethod
    def close_client_id(cls, command_id: UUID, leg: str, attempt: int) -> str:
        """``leg``: ``t<order>`` target, ``r<order>`` resting limit, ``x`` stop, ``c`` owner."""
        return f"{cls.client_prefix(command_id)}{leg}n{attempt}"

    def step(
        self,
        position: DemoLadderPosition,
        *,
        bars: Sequence[ClosedBar] = (),
        evaluated_at: datetime | None = None,
        close_requested: bool = False,
        owner_attempts: int = 0,
        owner_cancelled_resting: frozenset[str] = frozenset(),
        owner_stops: Sequence[OwnerStopTarget] = (),
        owner_partials: Sequence[OwnerPartialTarget] = (),
        partial_blocked: str | None = None,
    ) -> DemoStepReport:
        """One step. ``owner_attempts``: sends of the open close request so far (accepted
        or raised). ``owner_cancelled_resting``: resting orders earlier owner closes
        cancelled, which never count as failed resting attempts. ``owner_stops``: the
        owner's stop move requests (applied only where they tighten). ``owner_partials``:
        the owner's open partial close requests, oldest first; the oldest is worked on
        (never while a full close is requested). ``partial_blocked``: a reason the caller
        knows the partial close must not run (it is then refused with that reason)."""
        self.owner_skips = ()
        if not partial_exits_enabled(self._settings, BLOFIN_DEMO_VENUE):
            return DemoStepReport("disabled")
        hold = self._hold(position.organization_id)
        if hold is not None and hold not in STOP_ONLY_HOLD_REASONS:
            return DemoStepReport("held", hold)
        terms = position.terms
        command_id = position.command_id
        record = self._store.load(command_id)
        state = rebuild_position_state(
            terms.open_state(), fills=record.fills, stop_moves=record.stop_moves
        )
        recorded = state
        long = terms.direction is TradeDirection.LONG
        close_side = "sell" if long else "buy"
        prefix = self.client_prefix(command_id)

        # Our closing orders: every one must be a reduce-only close we can name.
        orders = self._venue.closing_orders(prefix)
        leg_of: dict[str, int | None] = {}
        resting_ids: set[str] = set()
        owner_ids: set[str] = set()
        partial_of: dict[str, int] = {}
        for order in orders:
            if not order.client_order_id.startswith(prefix):
                return self._hold_with_stop(command_id, long, recorded, orders, "unexplained_order")
            match = _SUFFIX.fullmatch(order.client_order_id[len(prefix) :])
            if match is None:
                return self._hold_with_stop(command_id, long, recorded, orders, "unexplained_order")
            if not order.reduce_only or order.side != close_side:
                return self._hold_with_stop(
                    command_id, long, recorded, orders, "order_shape_unexpected"
                )
            leg_text = match["leg"] or match["rleg"]
            leg = int(leg_text) if leg_text else None
            if leg is not None and terms.ladder.leg(leg) is None:
                return self._hold_with_stop(command_id, long, recorded, orders, "unexplained_order")
            leg_of[order.order_id] = leg
            if match["rleg"]:
                resting_ids.add(order.order_id)
            if match["owner"]:
                owner_ids.add(order.order_id)
            if match["pseq"]:
                partial_of[order.order_id] = int(match["pseq"])

        owner_fills: set[str] = set(record.owner_close_fill_ids)
        partial_fills: dict[str, int] = dict(record.partial_fills)

        def recorded_with(fills: tuple[ExitFill, ...]) -> DemoExitRecord:
            return replace(
                record,
                fills=fills,
                owner_close_fill_ids=frozenset(owner_fills),
                partial_fills=tuple(sorted(partial_fills.items())),
            )

        filled_ids = tuple(order.order_id for order in orders if order.filled > 0)
        venue_fills = self._venue.exit_fills(filled_ids) if filled_ids else ()
        for venue_fill in sorted(venue_fills, key=lambda item: (item.occurred_at, item.trade_id)):
            if venue_fill.order_id not in leg_of:
                self._store.save(command_id, recorded_with(state.fills))
                return self._hold_with_stop(command_id, long, recorded, orders, "unexplained_fill")
            leg = leg_of[venue_fill.order_id]
            is_owner_fill = venue_fill.order_id in owner_ids
            fill_id = f"demo:{venue_fill.order_id}:{venue_fill.trade_id}"
            deltas: tuple[tuple[int, Decimal], ...] = ()
            if venue_fill.order_id in partial_of:
                if any(item.fill_id == fill_id for item in state.fills):
                    continue  # recorded already; its resize is stored with it
                if terms.limits is not None:
                    deltas = plan_leg_resize(state, venue_fill.quantity, terms.limits)
            fill = ExitFill(
                fill_id=fill_id,
                # The owner's close is recorded as a stop fill; its reason is in evidence.
                kind="target"
                if leg is not None
                else "stop"
                if is_owner_fill or venue_fill.order_id in partial_of or state.pending_target_legs()
                else "runner_stop",
                leg_order=leg,
                quantity=venue_fill.quantity,
                price=venue_fill.price,
                occurred_at=venue_fill.occurred_at,
                leg_deltas=deltas,
            )
            outcome = apply_fill(state, fill)
            if outcome.status == "refused":
                self._store.save(command_id, recorded_with(state.fills))
                return self._hold_with_stop(
                    command_id, long, recorded, orders, f"fill_refused:{outcome.reason}"
                )
            if is_owner_fill and outcome.status == "applied":
                owner_fills.add(fill.fill_id)
            if venue_fill.order_id in partial_of and outcome.status == "applied":
                partial_fills[fill.fill_id] = partial_of[venue_fill.order_id]
            state = outcome.state
        record = recorded_with(state.fills)
        # A resting target is meant to be live; only a market close in flight holds.
        if any(order.state in _IN_FLIGHT and order.order_id not in resting_ids for order in orders):
            self._store.save(command_id, record)
            return DemoStepReport("held", "close_in_flight")
        live_resting = [
            order for order in orders if order.order_id in resting_ids and order.state in _IN_FLIGHT
        ]
        if state.is_closed:
            self._store.save(command_id, record)
            _, cancel_alerts = self._cancel_resting(live_resting)
            owner_filled = any(o.order_id in owner_ids and o.filled > 0 for o in orders)
            if owner_filled and self._backup_stop:
                cancel_alerts += self._clear_backup_stop(long)
            return DemoStepReport("closed", alerts=cancel_alerts)

        for move in self._planned_moves(
            state, terms, bars, evaluated_at, breakeven=self._breakeven
        ):
            state = apply_stop_move(state, move).state
        owner_moves, self.owner_skips = plan_owner_moves_detailed(state, owner_stops)
        for move in owner_moves:
            state = apply_stop_move(state, move).state
        record = replace(record, stop_moves=state.stop_moves)
        self._store.save(command_id, record)

        venue_quantity = self._venue.position_quantity()
        held_quantity = venue_quantity if long else -venue_quantity
        attempt_owner: _OwnerAttempt | None = None
        if close_requested:
            # Ahead of the stop and the targets: it closes the whole remainder itself.
            attempt_owner = self._owner_close(
                state,
                live_resting,
                owner_numbers=[
                    _attempt_number(prefix, o.client_order_id)
                    for o in orders
                    if o.order_id in owner_ids
                ],
                owner_attempts=owner_attempts,
                held_quantity=held_quantity,
                command_id=command_id,
                long=long,
            )
            live_resting = [o for o in live_resting if o.order_id not in attempt_owner.cancelled]
            held_quantity = attempt_owner.held
            if attempt_owner.kind in ("sent", "failed"):
                return self._after_owner_send(attempt_owner, state, long=long)
        mark = self._venue.mark_price()
        stop = state.current_stop
        attempt_partial: PartialReport | None = None
        partial_cancelled: frozenset[str] = frozenset()
        if owner_partials and not close_requested:
            attempt_partial, partial_cancelled, held_quantity = self._owner_partial(
                state,
                owner_partials[0],
                orders,
                live_resting,
                terms=terms,
                held_quantity=held_quantity,
                prefix=prefix,
                long=long,
                crossed=_crossed(mark, stop, long=long),
                evaluated_at=evaluated_at,
                blocked=partial_blocked,
                command_id=command_id,
                recorded_fill_ids=frozenset(
                    fid for fid, seq in partial_fills.items() if seq == owner_partials[0].sequence
                ),
            )
            live_resting = [o for o in live_resting if o.order_id not in partial_cancelled]
            if attempt_partial.status in ("sent", "failed"):
                return self._after_partial_send(attempt_partial, state, long=long)
        reason = hold
        stop_size = state.remaining_quantity
        if held_quantity != state.remaining_quantity:
            reason = "venue_position_mismatch"
            # Never more than the venue holds on our side; flat or flipped
            # leaves nothing of ours to reduce.
            stop_size = min(held_quantity, state.remaining_quantity)
        attempts: dict[int | None, int] = {}
        for order_id, leg in leg_of.items():
            if order_id not in owner_ids and order_id not in partial_of:
                attempts[leg] = attempts.get(leg, 0) + 1  # owner orders count their own

        # A close request that sent nothing this step falls through to the normal step:
        # the crossed stop, the targets and the backup stop keep protecting the position.
        pre_alerts: tuple[str, ...] = attempt_owner.alerts if attempt_owner else ()
        if attempt_partial is not None:
            pre_alerts += attempt_partial.alerts
        pre_placed: tuple[str, ...] = ()
        resting_legs: set[int] = set()
        if live_resting and (held_quantity <= 0 or _crossed(mark, stop, long=long)):
            # The position is gone (a stop or backup stop closed it) or the bot is about
            # to close the remainder: no target may rest on a position that is closing.
            cancelled, pre_alerts = self._cancel_resting(live_resting)
            if cancelled:
                live_resting = [o for o in live_resting if o.order_id not in cancelled]
                held_quantity = self._reread_held(long, held_quantity)
                stop_size = min(stop_size, held_quantity)
        # A resting target larger than its leg now (an owner partial close shrank the leg, and
        # the cancel before it did not land or the worker stopped between the two) must never
        # stand: it is cancelled here and rested again at the right size below.
        resized_cancelled: frozenset[str] = frozenset()
        oversized = [
            order
            for order in live_resting
            if (leg := leg_of[order.order_id]) is not None
            and order.size - order.filled > state.leg_open(leg)
        ]
        if oversized:
            resized_cancelled, resize_alerts = self._cancel_resting(oversized)
            pre_alerts += resize_alerts
            live_resting = [o for o in live_resting if o.order_id not in resized_cancelled]
            if resized_cancelled:
                held_quantity = self._reread_held(long, held_quantity)
        resting_legs.update(
            leg for order in live_resting if (leg := leg_of[order.order_id]) is not None
        )
        if attempt_owner is not None:
            # A target the owner close just cancelled may have filled during the cancel
            # (not yet read): never also close that leg at market this step.
            resting_legs.update(
                leg for oid in attempt_owner.cancelled if (leg := leg_of.get(oid)) is not None
            )

        crossed = _crossed(mark, stop, long=long)
        closes: list[tuple[str, Decimal]] = []
        if crossed:
            if stop_size > 0:
                closes.append(
                    (self.close_client_id(command_id, "x", attempts.get(None, 0)), stop_size)
                )
        else:
            if (
                self._resting_targets
                and attempt_owner is None  # the owner close cancels them; never re-rest them
                # A partial close that has not been sent (or not read back) cancelled them
                # for the old size: they come back once it is done or refused.
                and (attempt_partial is None or attempt_partial.status in ("done", "refused"))
                and reason in (None, *STOP_ONLY_HOLD_REASONS)
            ):
                # Placing a resting target only reduces the position, so the kill switch,
                # the pause and the loss lock do not stop it (they stop new risk).
                resting_placed, resting_alerts, more_legs = self._rest_targets(
                    state,
                    orders,
                    resting_legs,
                    held_quantity=held_quantity,
                    close_side=close_side,
                    command_id=command_id,
                    prefix=prefix,
                    live_resting=live_resting,
                    excluded=owner_cancelled_resting | resized_cancelled | partial_cancelled,
                )
                pre_alerts += resting_alerts
                pre_placed += resting_placed
                resting_legs |= more_legs
            if reason is None:
                for leg_order in state.pending_target_legs():
                    if leg_order in resting_legs:
                        continue  # BloFin fills it on touch; never also close it at market
                    ladder_leg = state.ladder.leg(leg_order)
                    if ladder_leg is None or ladder_leg.price is None:
                        continue
                    if not ((mark >= ladder_leg.price) if long else (mark <= ladder_leg.price)):
                        break
                    closes.append(
                        (
                            self.close_client_id(
                                command_id, f"t{leg_order}", attempts.get(leg_order, 0)
                            ),
                            state.leg_open(leg_order),
                        )
                    )
        placed, alerts = self._place(closes, close_side)
        placed, alerts = pre_placed + placed, pre_alerts + alerts
        # The backup stop is synced in the same step as target closes: with size -1 it
        # follows the position as targets fill (audit H-1). Only a crossed stop skips it,
        # because the bot is closing the whole remainder itself.
        if (
            self._backup_stop
            and not crossed
            and held_quantity > 0
            and reason in (None, *STOP_ONLY_HOLD_REASONS)
        ):
            synced, failed = self._sync_backup_stop(stop, long=long)
            placed, alerts = placed + synced, alerts + failed
        owner_kind: OwnerCloseOutcome = attempt_owner.kind if attempt_owner else ""
        owner_cancelled = tuple(sorted(attempt_owner.cancelled)) if attempt_owner else ()
        return DemoStepReport(
            "held" if reason is not None else "managed",
            reason or "",
            alerts,
            placed,
            owner_kind,
            owner_cancelled=owner_cancelled,
            partial=attempt_partial,
            resized_cancelled=tuple(sorted(resized_cancelled)),
        )

    def _after_owner_send(
        self, owner: _OwnerAttempt, state: PositionExitState, *, long: bool
    ) -> DemoStepReport:
        """Our owner close was sent (or may have been): no other close this step.

        The backup stop is still placed if missing and only ever tightened while the
        position is open, so the position is protected if the close does not fill.
        """

        placed, alerts = owner.placed, owner.alerts
        stop = state.current_stop
        if self._backup_stop and owner.held > 0:
            try:
                crossed = _crossed(self._venue.mark_price(), stop, long=long)
            except Exception:
                crossed = False
            if not crossed:
                synced, failed = self._sync_backup_stop(stop, long=long)
                placed, alerts = placed + synced, alerts + failed
        reason = "owner_close_sent" if owner.kind == "sent" else "owner_close_send_failed"
        return DemoStepReport(
            "managed",
            reason,
            alerts,
            placed,
            owner.kind,
            owner_sent=owner.placed,
            owner_cancelled=tuple(sorted(owner.cancelled)),
        )

    def _after_partial_send(
        self, partial: PartialReport, state: PositionExitState, *, long: bool
    ) -> DemoStepReport:
        """Our partial close order was sent (or may have been): no other close this step.

        The backup stop is still placed if missing and only tightened, as after an owner
        close. Its size is -1 (the whole position), which BloFin shrinks with the position,
        so it covers what is left without being amended."""

        placed: tuple[str, ...] = ()
        alerts = partial.alerts
        if self._backup_stop:
            try:
                crossed = _crossed(self._venue.mark_price(), state.current_stop, long=long)
            except Exception:
                crossed = False
            if not crossed:
                synced, failed = self._sync_backup_stop(state.current_stop, long=long)
                placed, alerts = placed + synced, alerts + failed
        reason = "owner_partial_sent" if partial.status == "sent" else "owner_partial_send_failed"
        return DemoStepReport("managed", reason, alerts, placed, partial=partial)

    def _owner_partial(
        self,
        state: PositionExitState,
        request: OwnerPartialTarget,
        orders: Sequence[VenueCloseOrder],
        live_resting: Sequence[VenueCloseOrder],
        *,
        terms: PartialExitTerms,
        held_quantity: Decimal,
        prefix: str,
        long: bool,
        crossed: bool,
        evaluated_at: datetime | None,
        blocked: str | None,
        command_id: UUID,
        recorded_fill_ids: frozenset[str] = frozenset(),
    ) -> tuple[PartialReport, frozenset[str], Decimal]:
        """Work on the oldest open partial close request. Returns (what happened, resting
        targets cancelled for it, the venue position on our side now).

        Called only with no close of ours in flight and no full close requested. The order of
        events is chosen so the targets never stand larger than the position:

        1. Read back: an order of ours for this request that filled is the answer (its fills
           are already folded, with the legs resized); one that filled nothing counts as a
           failed try. Nothing is ever sent for a request that has an order that filled.
        2. Not sent yet: refuse when told to (``blocked``), when it has expired, when the stop
           is crossed (the stop closes everything), or when the share cannot be sized (zero,
           under the minimum, leaves dust, is all of it). Wait when the venue position is not
           the recorded remainder.
        3. Cancel our resting targets, read the position again (a target may have filled
           meanwhile: then nothing is sent), and send ONE reduce-only market order for the
           rounded-down size. The next step reads its fill, resizes the legs and rests the
           targets again at their new size.
        """

        sequence = request.sequence
        mine = [
            o
            for o in orders
            if (m := _SUFFIX.fullmatch(o.client_order_id.removeprefix(prefix))) is not None
            and m["pseq"] == str(sequence)
        ]
        filled = [o for o in mine if o.filled > 0]
        if not filled and recorded_fill_ids:
            # Our order for this request filled and was recorded, but the venue no longer
            # lists it (read window): the stored fills are the answer; never send again.
            fills = [f for f in state.fills if f.fill_id in recorded_fill_ids]
            got = sum((f.quantity for f in fills), Decimal("0"))
            weighted = sum((f.quantity * f.price for f in fills), Decimal("0"))
            return (
                PartialReport(
                    sequence, "done", quantity=got, price=weighted / got if got > 0 else None
                ),
                frozenset(),
                held_quantity,
            )
        if filled:
            total = sum((o.filled for o in filled), Decimal("0"))
            ids = {o.order_id for o in filled}
            fills = [
                f
                for f in state.fills
                if f.fill_id.split(":")[1:2] and f.fill_id.split(":")[1] in ids
            ]
            weighted = sum((f.quantity * f.price for f in fills), Decimal("0"))
            got = sum((f.quantity for f in fills), Decimal("0"))
            price = weighted / got if got > 0 else None
            return (
                PartialReport(sequence, "done", quantity=total, price=price),
                frozenset(),
                held_quantity,
            )

        def refused(why: str) -> tuple[PartialReport, frozenset[str], Decimal]:
            return PartialReport(sequence, "refused", why), frozenset(), held_quantity

        if blocked is not None:
            return refused(blocked)
        if (
            request.failures >= MAX_PARTIAL_CLOSE_FAILURES
            or len(mine) >= MAX_PARTIAL_CLOSE_FAILURES
        ):
            return refused("send_failed")
        if evaluated_at is not None and evaluated_at - request.requested_at > PARTIAL_CLOSE_EXPIRES:
            return refused("expired")
        if crossed:
            return PartialReport(sequence, "waiting", "stop_crossed"), frozenset(), held_quantity
        if terms.limits is None:
            return refused("limits_unknown")
        remaining = state.remaining_quantity
        if held_quantity != remaining:
            return PartialReport(sequence, "mismatch"), frozenset(), held_quantity
        sized = size_partial_close(
            remaining=remaining, fraction=request.fraction, limits=terms.limits
        )
        if sized.quantity is None:
            return refused(sized.refusal or "no_size")
        attempt = max((_attempt_number(prefix, o.client_order_id) for o in mine), default=-1) + 1
        if attempt > MAX_ATTEMPT_NUMBER:
            return refused("send_failed")
        alerts: tuple[str, ...] = ()
        cancelled: frozenset[str] = frozenset()
        if live_resting:
            cancelled, alerts = self._cancel_resting(live_resting)
            if len(cancelled) != len(live_resting):
                waiting = PartialReport(
                    sequence,
                    "waiting",
                    "targets_not_cancelled",
                    cancelled=tuple(sorted(cancelled)),
                    alerts=alerts,
                )
                return waiting, cancelled, held_quantity
            try:
                quantity = self._venue.position_quantity()
            except Exception:
                waiting = PartialReport(
                    sequence,
                    "waiting",
                    "position_unreadable",
                    cancelled=tuple(sorted(cancelled)),
                    alerts=alerts,
                )
                return waiting, cancelled, held_quantity
            held_quantity = quantity if long else -quantity
            if held_quantity != remaining:
                mismatch = PartialReport(
                    sequence, "mismatch", cancelled=tuple(sorted(cancelled)), alerts=alerts
                )
                return mismatch, cancelled, held_quantity
        client_id = self.close_client_id(command_id, f"p{sequence}", attempt)
        _placed, failed = self._place([(client_id, sized.quantity)], "sell" if long else "buy")
        report = PartialReport(
            sequence,
            "failed" if failed else "sent",
            quantity=sized.quantity,
            cancelled=tuple(sorted(cancelled)),
            alerts=(*alerts, *failed),
        )
        return report, cancelled, held_quantity

    def _sync_backup_stop(
        self, stop: Decimal, *, long: bool
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Place the BloFin backup stop if missing; move it only to tighten."""

        return sync_backup_stop(self._venue, stop, long=long)

    def _hold_with_stop(
        self,
        command_id: UUID,
        long: bool,
        recorded: PositionExitState,
        orders: Sequence[VenueCloseOrder],
        reason: str,
    ) -> DemoStepReport:
        """Our own orders or fills cannot be explained: hold for an operator.

        A crossed stop still closes, at the recorded stop (moves never loosen)
        and for what is left on our side up to the recorded remainder. Nothing
        is sent while any of our closes is in flight.
        """

        prefix = self.client_prefix(command_id)
        resting = [order for order in orders if self._resting_leg(prefix, order) is not None]
        if any(order.state in _IN_FLIGHT for order in orders if order not in resting):
            return DemoStepReport("held", reason)
        venue_quantity = self._venue.position_quantity()
        size = min(venue_quantity if long else -venue_quantity, recorded.remaining_quantity)
        if size <= 0 or not _crossed(self._venue.mark_price(), recorded.current_stop, long=long):
            return DemoStepReport("held", reason)
        cancelled, cancel_alerts = self._cancel_resting(
            [order for order in resting if order.state in _IN_FLIGHT]
        )
        if cancelled:
            size = min(size, self._reread_held(long, size))
        attempt = 0
        for order in orders:
            match = _SUFFIX.fullmatch(order.client_order_id.removeprefix(prefix))
            if (
                order.client_order_id.startswith(prefix)
                and match
                and match["leg"] is None
                and match["rleg"] is None
                and match["owner"] is None
                and match["pseq"] is None
            ):
                attempt += 1
        client_id = self.close_client_id(command_id, "x", attempt)
        placed, alerts = self._place([(client_id, size)], "sell" if long else "buy")
        return DemoStepReport("held", reason, cancel_alerts + alerts, placed)

    def _owner_close(
        self,
        state: PositionExitState,
        live_resting: Sequence[VenueCloseOrder],
        *,
        owner_numbers: Sequence[int],
        owner_attempts: int,
        held_quantity: Decimal,
        command_id: UUID,
        long: bool,
    ) -> _OwnerAttempt:
        """Try to close the whole recorded remainder now, at market, with our own client id.

        Called only with no close of ours in flight. Checked first, with nothing
        cancelled: the venue position equals the recorded remainder (so resting targets
        stay live while it differs), the request has sends left, and the next id fits.
        Then the resting targets are cancelled; if any cancel fails, the position cannot
        be read again, or it changed (a target filled during the cancel; folded in next
        step), nothing is sent. The close is never larger than what is left and never
        opens or adds. The next id is one past the highest ``cn`` attempt seen, so a
        seen id is never reused.
        """

        remaining = state.remaining_quantity
        if held_quantity != remaining:
            return _OwnerAttempt("mismatch", held_quantity)
        if owner_attempts >= MAX_OWNER_CLOSE_ATTEMPTS:
            return _OwnerAttempt("exhausted", held_quantity, ("close_place_failed",))
        attempt = max(owner_numbers, default=-1) + 1
        if attempt > MAX_ATTEMPT_NUMBER:
            return _OwnerAttempt("no_id", held_quantity, ("close_place_failed",))
        alerts: tuple[str, ...] = ()
        cancelled: frozenset[str] = frozenset()
        if live_resting:
            cancelled, alerts = self._cancel_resting(live_resting)
            if len(cancelled) != len(live_resting):
                return _OwnerAttempt("waiting", held_quantity, alerts, cancelled=cancelled)
            try:
                quantity = self._venue.position_quantity()
            except Exception:
                return _OwnerAttempt("waiting", held_quantity, alerts, cancelled=cancelled)
            held_quantity = quantity if long else -quantity
            if held_quantity != remaining:
                return _OwnerAttempt("mismatch", held_quantity, alerts, cancelled=cancelled)
        client_id = self.close_client_id(command_id, "c", attempt)
        placed, failed = self._place([(client_id, remaining)], "sell" if long else "buy")
        # A send that raised may still have landed: the next step reads it back by
        # client id and never sends a second close while it is live.
        return _OwnerAttempt(
            "failed" if failed else "sent",
            held_quantity,
            (*alerts, *failed),
            placed,
            cancelled,
        )

    def _clear_backup_stop(self, long: bool) -> tuple[str, ...]:
        """An owner close emptied the ladder: cancel a backup stop still resting.

        Only on a flat position (our side); otherwise the stop stays as protection.
        BloFin normally cancels it itself; a leftover one would hold the exit proof.
        """

        venue: Any = self._venue
        try:
            quantity = venue.position_quantity()
            if (quantity if long else -quantity) > 0:
                return ()
            current = venue.backup_stop()
            if current is not None:
                venue.cancel_backup_stop(current[0])
        except Exception:
            return ("backup_stop_cancel_failed",)
        return ()

    @staticmethod
    def _resting_leg(prefix: str, order: VenueCloseOrder) -> int | None:
        """The leg of one of our resting limit orders (``r<leg>`` id), else None."""

        if not order.client_order_id.startswith(prefix):
            return None
        match = _SUFFIX.fullmatch(order.client_order_id[len(prefix) :])
        return int(match["rleg"]) if match and match["rleg"] else None

    def _cancel_resting(
        self, orders: Sequence[VenueCloseOrder]
    ) -> tuple[frozenset[str], tuple[str, ...]]:
        """Cancel resting targets: (ids the venue accepted a cancel for, alerts)."""

        cancelled: set[str] = set()
        alerts: list[str] = []
        for order in orders:
            try:
                cast(RestingTargetVenue, self._venue).cancel_closing_order(order.order_id)
            except Exception:
                alerts.append("resting_cancel_failed")
                continue
            cancelled.add(order.order_id)
        return frozenset(cancelled), tuple(dict.fromkeys(alerts))

    def _reread_held(self, long: bool, fallback: Decimal) -> Decimal:
        """The position on our side after a cancel (a target may have filled meanwhile)."""

        try:
            quantity = self._venue.position_quantity()
        except Exception:
            return fallback
        return max(quantity if long else -quantity, Decimal("0"))

    def _rest_targets(
        self,
        state: PositionExitState,
        orders: Sequence[VenueCloseOrder],
        resting_legs: set[int],
        *,
        held_quantity: Decimal,
        close_side: str,
        command_id: UUID,
        prefix: str,
        live_resting: Sequence[VenueCloseOrder],
        excluded: frozenset[str] = frozenset(),
    ) -> tuple[tuple[str, ...], tuple[str, ...], set[int]]:
        """Rest one reduce-only limit per pending target leg that has none.

        Returns (placed ids, alerts, legs now covered by a resting order). The total
        resting size never exceeds the venue position: a leg that would is left to the
        cycle check. A failed placement pages; the venue is then read again, and the leg
        is covered if the order did land, left to the cycle check only if it did not.
        Orders in ``excluded`` (cancelled by an owner close) do not count as tries; the
        next id is one past the highest seen for the leg, so a seen id is never reused.
        """

        placed: list[str] = []
        alerts: list[str] = []
        covered: set[int] = set()
        committed = sum((order.size - order.filled for order in live_resting), Decimal("0"))
        for leg_order in state.pending_target_legs():
            ladder_leg = state.ladder.leg(leg_order)
            if leg_order in resting_legs or ladder_leg is None or ladder_leg.price is None:
                continue
            ours = [o for o in orders if self._resting_leg(prefix, o) == leg_order]
            tries = sum(1 for o in ours if o.order_id not in excluded)
            size = state.leg_open(leg_order)
            if size <= 0 or committed + size > held_quantity:
                continue
            attempt = max((_attempt_number(prefix, o.client_order_id) for o in ours), default=-1)
            if tries >= MAX_RESTING_ATTEMPTS or attempt + 1 > MAX_ATTEMPT_NUMBER:
                alerts.append("resting_target_place_failed")
                continue
            client_id = self.close_client_id(command_id, f"r{leg_order}", attempt + 1)
            try:
                cast(RestingTargetVenue, self._venue).place_reduce_only_limit(
                    client_order_id=client_id,
                    side=close_side,
                    size=size,
                    price=ladder_leg.price,
                )
            except Exception:
                alerts.append("resting_target_place_failed")
                try:
                    landed = any(
                        order.client_order_id == client_id
                        for order in self._venue.closing_orders(prefix)
                    )
                except Exception:
                    landed = True  # unknown: never also close this leg at market now
                if landed:
                    covered.add(leg_order)
                    committed += size
                continue
            placed.append(client_id)
            covered.add(leg_order)
            committed += size
        return tuple(placed), tuple(dict.fromkeys(alerts)), covered

    def _place(
        self, closes: Sequence[tuple[str, Decimal]], side: str
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        placed: list[str] = []
        alerts: list[str] = []
        for client_id, size in closes:
            try:
                self._venue.place_reduce_only_market(
                    client_order_id=client_id, side=side, size=size
                )
            except Exception:
                alerts.append("close_place_failed")
                break
            placed.append(client_id)
        return tuple(placed), tuple(alerts)

    @staticmethod
    def _planned_moves(
        state: PositionExitState,
        terms: PartialExitTerms,
        bars: Sequence[ClosedBar],
        evaluated_at: datetime | None,
        *,
        breakeven: bool = True,
    ) -> tuple[StopMove, ...]:
        moves: list[StopMove] = []
        working = state
        breakeven_move = plan_breakeven_move(working) if breakeven else None
        if breakeven_move is not None:
            # After any owner move already recorded (TP1's fill may be read late).
            breakeven_move = replace(
                breakeven_move,
                effective_at=_after_moves(working, breakeven_move.effective_at),
            )
            working = apply_stop_move(working, breakeven_move).state
            moves.append(breakeven_move)
        if (
            terms.runner_rule is None
            or working.pending_target_legs()
            or not bars
            or evaluated_at is None
        ):
            return tuple(moves)
        closed = [bar for bar in bars if bar.interval_end <= evaluated_at]
        trailed = trail_runner_stop(
            rule=terms.runner_rule,
            direction=terms.direction,
            current_stop=working.current_stop,
            bars=closed,
            evaluated_at=evaluated_at,
        )
        if closed and trailed != working.current_stop:
            last = max(bar.interval_end for bar in closed)
            # Replay sorts moves by effective time; a trail must never sort
            # before the move it tightens or a fill it follows.
            effective = max(
                (
                    last,
                    *(move.effective_at for move in working.stop_moves),
                    *(fill.occurred_at for fill in working.fills),
                )
            )
            moves.append(
                StopMove(
                    key=f"trail:{last.isoformat()}",
                    reason="trail",
                    previous_stop=working.current_stop,
                    new_stop=trailed,
                    effective_at=effective,
                    tightened=True,
                )
            )
        return tuple(moves)


def sync_backup_stop(
    venue_port: object, stop: Decimal, *, long: bool
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Place the BloFin backup stop if missing; move it only to tighten."""

    venue: Any = venue_port
    try:
        trigger = venue.backup_trigger(stop)
        current = venue.backup_stop()
        if current is None:
            venue.place_backup_stop(trigger)
            return ("backup_stop",), ()
        tpsl_id, resting = current
        if (trigger > resting) if long else (trigger < resting):
            venue.amend_backup_stop(tpsl_id, trigger)
            return ("backup_stop_moved",), ()
    except Exception:
        return (), ("backup_stop_failed",)
    return (), ()


def protect_unsplittable_position(
    venue: DemoReduceOnlyVenue,
    *,
    command_id: UUID,
    stop: Decimal,
    long: bool,
    owned: Decimal,
    backup_stop: bool,
) -> DemoStepReport:
    """Audit H-3: a ladder entry that cannot be split still gets its stop.

    No legs exist, so there are no targets and no stop moves: the whole position
    is guarded at the plan's stop and nothing else. Same rules as ``step``:

    - A crossed stop closes the whole held position (never more than ``owned``, the
      recorded entry fills) with one reduce-only market
      order on the closing side. The client id counts our earlier stop closes
      (the ``step`` scheme), so a restart reuses an unaccepted id and a close
      that is live blocks any second one.
    - With ``backup_stop`` on and the stop not crossed, the whole-position BloFin
      stop is placed at the plan's stop if missing. It never moves (the stop never
      tightens), so a repeat cycle places nothing. Off: only the bot check runs.
    - A failed read or place pages (``alerts``); it never raises.
    """

    prefix = GovernedDemoPartialExitManager.client_prefix(command_id)
    close_side = "sell" if long else "buy"
    try:
        orders = venue.closing_orders(prefix)
        if any(order.state in _IN_FLIGHT for order in orders):
            return DemoStepReport("held", "close_in_flight")
        held = venue.position_quantity()
        held_quantity = held if long else -held
        held_quantity = min(held_quantity, owned)
        if held_quantity <= 0:
            return DemoStepReport("closed")  # flat: the exit proof takes over
        if _crossed(venue.mark_price(), stop, long=long):
            attempt = sum(1 for order in orders if order.client_order_id.startswith(prefix + "x"))
            client_id = GovernedDemoPartialExitManager.close_client_id(command_id, "x", attempt)
            try:
                venue.place_reduce_only_market(
                    client_order_id=client_id, side=close_side, size=held_quantity
                )
            except Exception:
                return DemoStepReport("managed", alerts=("close_place_failed",))
            return DemoStepReport("managed", placed=(client_id,))
    except Exception:
        return DemoStepReport("held", "unavailable", alerts=("step_failed",))
    if not backup_stop:
        return DemoStepReport("managed")
    placed, alerts = sync_backup_stop(venue, stop, long=long)
    return DemoStepReport("managed", alerts=alerts, placed=placed)
