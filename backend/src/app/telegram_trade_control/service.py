"""What each trade-control intent does (A3). BloFin DEMO ladder trades only.

Every intent runs these checks first, fresh per message: the feature flag, demo partial
exits on (which need the demo exchange mode and real trading off), the bound recipient's
organization is the configured governed demo organization and the recipient is an
owner of it. Then it reads the open positions exactly as the dashboard does
(``services/dashboard/open_positions.py``) and acts only on the coin's open bot
**ladder** trades:

- close now: the owner "Close now" request (``open_demo_close_request``); the next
  ladder step sends one reduce-only market close.
- close part ("close half of ETH"): a partial close request (``request_partial_close``)
  for that share of what is open, sized here (rounded down to the lot; refused plainly when
  it rounds to nothing or would leave less than the minimum, then "close all" is offered);
  the next ladder step sends ONE reduce-only market order, resizes the take-profits to what
  is left and rests them again. One at a time per trade.
- close at a level: on the profit side, a close-at-level request the ladder step checks
  against the mark; on the stop side, a stop move to that level (it rests on BloFin as
  the backup stop).
- move stop: a price or break-even, only when it tightens the current stop and is not
  already past a fresh BloFin price; a price is rounded to the tick away from the market
  (as the ladder does), break-even is the ladder's own level (entry plus costs); the
  ladder step applies it, and tells the owner if it later skips it. The reply says the
  stop rests on BloFin only when the BloFin backup stop is on.

The owner's manual trades are read-only: the reply says to close them on BloFin. No
venue call is made here (one public ticker read on the demo host when the saved price
is stale). Requests are audit events carrying the Telegram update (``source_key``), so a
replayed message records nothing twice.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.models import ExecutionCommand, JournalTrade, Membership
from app.schemas.common import MembershipRole
from app.schemas.dashboard_open_positions import OpenPosition
from app.security.tenant import TenantContext
from app.telegram_trade_control.intents import (
    CloseAtLevelArgs,
    CloseTradeArgs,
    MoveStopArgs,
    WhichCoinArgs,
)

logger = structlog.get_logger(__name__)

PriceOf = Callable[[str], Decimal | None]
_CYCLE_WORDS = "on its next step (within about 15 s)"
_DONE_OUTCOMES = frozenset(
    {
        "close_requested",
        "close_part_requested",
        "close_part_replayed",
        "close_at_requested",
        "close_at_cancelled",
        "stop_move_requested",
    }
)


@dataclass(frozen=True, slots=True)
class ControlReply:
    """The Telegram answer and a short outcome code (logged; never shown)."""

    text: str
    outcome: str
    # Journal trade ids of the positions this answer is about (server ids; conversation
    # memory tags the turn with them).
    trade_ids: tuple[UUID, ...] = ()

    @property
    def ok(self) -> bool:
        """The request was recorded (or already was): what was asked is under way."""

        return self.outcome in _DONE_OUTCOMES


@dataclass(frozen=True, slots=True)
class ControlRecipient:
    organization_id: UUID
    user_id: UUID


def public_last_price(instrument: str) -> Decimal | None:
    """``GET /api/v1/market/tickers`` on the BloFin demo host (public, no key)."""

    import httpx

    from app.core.exchange_safety import assert_demo_host
    from app.telegram_trade_instructions.feed import DEMO_PUBLIC_REST_URL

    assert_demo_host(DEMO_PUBLIC_REST_URL)
    response = httpx.get(
        f"{DEMO_PUBLIC_REST_URL}/api/v1/market/tickers", params={"instId": instrument}, timeout=3.0
    )
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("data") if isinstance(payload, dict) else None
    row = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    try:
        price = Decimal(str(row.get("last")))
    except (InvalidOperation, ValueError):
        return None
    return price if price.is_finite() and price > 0 else None


def control_refusal(settings: Settings, organization_id: UUID) -> str | None:
    """Why no trade-control request may be recorded, or None."""

    from app.services.partial_exits.flags import BLOFIN_DEMO_VENUE, partial_exits_enabled

    if not settings.telegram_trade_control_enabled:
        return "Trade control from Telegram isn't switched on."
    if not partial_exits_enabled(settings, BLOFIN_DEMO_VENUE):
        return "The bot can't manage demo trades right now (demo partial exits are off)."
    if settings.governed_blofin_demo_organization_id != str(organization_id):
        return "This chat isn't bound to the bot's demo account."
    return None


class TradeControlService:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        recipient: ControlRecipient,
        price_of: PriceOf | None = None,
    ) -> None:
        self._settings = settings
        self._factory = session_factory
        self._recipient = recipient
        self._price_of = price_of if price_of is not None else _safe_public_price

    # ------------------------------------------------------------------ intents

    def close_trade(self, args: CloseTradeArgs, *, source_key: str | None) -> ControlReply:
        refs: list[UUID] = []
        reply = self._close_trade(refs, args, source_key=source_key)
        return replace(reply, trade_ids=tuple(dict.fromkeys(refs)))

    def close_at_level(self, args: CloseAtLevelArgs, *, source_key: str | None) -> ControlReply:
        refs: list[UUID] = []
        reply = self._close_at_level(refs, args, source_key=source_key)
        return replace(reply, trade_ids=tuple(dict.fromkeys(refs)))

    def move_stop(self, args: MoveStopArgs, *, source_key: str | None) -> ControlReply:
        refs: list[UUID] = []
        reply = self._move_stop_request(refs, args, source_key=source_key)
        return replace(reply, trade_ids=tuple(dict.fromkeys(refs)))

    def _close_trade(
        self, refs: list[UUID], args: CloseTradeArgs, *, source_key: str | None
    ) -> ControlReply:
        from app.services.demo_close_requests import demo_close_state, open_demo_close_request

        with self._factory() as session:
            refused = self._refusal(session)
            if refused is not None:
                return refused
            if args.coin is None and not args.all_trades:
                return ControlReply("Which coin should I close?", "which_coin")
            positions = self._positions(session, args.coin, refs)
            if isinstance(positions, ControlReply):
                return positions
            if args.fraction < 1:
                return self._close_part(session, args, positions, source_key)
            lines: list[str] = []
            already = 0
            for position, command in positions:
                before = demo_close_state(
                    session, organization_id=command.organization_id, command_id=command.id
                )
                already += before.open
                open_demo_close_request(
                    session,
                    command=command,
                    symbol=position.symbol,
                    user_id=self._recipient.user_id,
                    extra={"source": "telegram", **_source(source_key)},
                )
                lines.append(f"{_name(position)}{_pnl_words(position)}")
            session.commit()
        head = "Closing now" if len(lines) == 1 else f"Closing {len(lines)} trades now"
        text = f"{head}: " + "; ".join(lines)
        text += f".\nThe bot sends one market close {_CYCLE_WORDS}; you'll get its close message."
        if already == len(lines):
            text = "Already closing: " + "; ".join(lines) + "."
        return ControlReply(text, "close_requested")

    def _close_part(
        self,
        session: Session,
        args: CloseTradeArgs,
        positions: Sequence[tuple[OpenPosition, ExecutionCommand]],
        source_key: str | None,
    ) -> ControlReply:
        """Part of one open bot trade: sized and checked here, sent by the ladder step.

        The share is of what is open now, rounded DOWN to BloFin's lot. Refused plainly when
        it rounds to nothing, is under the smallest order, would leave less than the smallest
        position, or is everything; the answer then suggests closing all. The request is an
        audit event; the next ladder step sends ONE reduce-only market order, resizes the
        take-profits to what is left and rests them again. A repeat of the same message
        records nothing twice, and a second request waits for the first."""

        from app.services.demo_close_requests import demo_close_state
        from app.services.demo_owner_requests import (
            ladder_partial_terms,
            open_partial_closes,
            partial_close_replayed,
            request_partial_close,
        )

        coin = args.coin or "the trade"
        if len(positions) > 1:
            return _ambiguous(coin, positions)
        ((position, command),) = positions
        label = _name(position)
        closing_state = demo_close_state(
            session, organization_id=command.organization_id, command_id=command.id
        )
        if closing_state.open:
            return ControlReply(
                f"{label} is already being closed; part of it can't be closed as well.",
                "close_part_closing",
            )
        if partial_close_replayed(session, command=command, source_key=source_key):
            return ControlReply(
                f"Already closing part of {label}; I'll message you when it's done.",
                "close_part_replayed",
            )
        if open_partial_closes(
            session, organization_id=command.organization_id, command_id=command.id
        ):
            return ControlReply(
                f"I'm already closing part of {label}; I'll message you when it's done. "
                "Ask again after that.",
                "close_part_pending",
            )
        terms = ladder_partial_terms(session, command=command)
        if terms is None:
            return ControlReply(
                f"I can't read the bot's exit plan for {label}, so nothing was changed. "
                "Use the Bot page for this one.",
                "ladder_terms_unreadable",
            )
        sized = terms.size(args.fraction)
        per = terms.coins_per_contract
        have = terms.remaining * per
        if sized.quantity is None:
            reason = sized.refusal or "no_size"
            step = terms.limits.lot_size * per
            least = terms.limits.minimum_quantity * per
            wanted = _p((have * args.fraction).quantize(Decimal("0.00000001")).normalize())
            why = {
                "no_size": f"{_share(args.fraction)} of {_p(have)} is {wanted}, which is less "
                f"than BloFin's smallest step of {_p(step)}",
                "below_minimum": f"{_share(args.fraction)} of {_p(have)} is under BloFin's "
                f"smallest order of {_p(least)}",
                "leaves_dust": f"that would leave less than BloFin's smallest position "
                f"({_p(least)}) open",
                "is_all": "that is all of it",
            }.get(reason, "that share can't be closed")
            return ControlReply(
                f"I can't close {_share(args.fraction)} of {label}: {why}. Nothing was "
                f"changed. Say 'close {_coin(position)} now' to close all of it.",
                "close_part_refused",
            )
        closing = sized.quantity * per
        left = have - closing
        _sequence, new = request_partial_close(
            session,
            command=command,
            user_id=self._recipient.user_id,
            fraction=args.fraction,
            symbol=position.symbol,
            source_key=source_key,
        )
        session.commit()
        if not new:
            return ControlReply(
                f"Already closing part of {label}; I'll message you when it's done.",
                "close_part_replayed",
            )
        exact = "" if closing == have * args.fraction else ", rounded down to BloFin's step"
        return ControlReply(
            f"OK: closing {_p(closing)} {_coin(position)} ({_share(args.fraction)} of your "
            f"{label}{exact}) at market, leaving {_p(left)}.\n"
            f"The bot sends it {_CYCLE_WORDS}, then resizes your take-profits to what's left. "
            "Your stop stays where it is and covers all of it. You'll get a message when "
            "it's done.",
            "close_part_requested",
        )

    def open_coins(self) -> list[str] | None:
        """The coins with an open bot ladder trade (sorted), empty when there is none, or None
        when trade control is refused or the account cannot be read. Read-only."""

        try:
            with self._factory() as session:
                if self._refusal(session) is not None:
                    return None
                positions = self._positions(session, None)
                if isinstance(positions, ControlReply):
                    return []
                return sorted({_coin(position) for position, _ in positions})
        except Exception:
            return None

    def which_coin(self, args: WhichCoinArgs) -> ControlReply:
        """No coin was given: ask which one, naming what is open. Changes nothing."""

        with self._factory() as session:
            refused = self._refusal(session)
            if refused is not None:
                return refused
            refs: list[UUID] = []
            positions = self._positions(session, None, refs)
            if isinstance(positions, ControlReply):
                return replace(positions, trade_ids=tuple(refs))
            coins = sorted({_coin(position) for position, _ in positions})
        return ControlReply(
            f"Which coin? (you have {', '.join(coins)} open)", "which_coin", tuple(refs)
        )

    def _close_at_level(
        self, refs: list[UUID], args: CloseAtLevelArgs, *, source_key: str | None
    ) -> ControlReply:
        from app.services.demo_owner_requests import request_close_at

        with self._factory() as session:
            refused = self._refusal(session)
            if refused is not None:
                return refused
            positions = self._positions(session, args.coin, refs)
            if isinstance(positions, ControlReply):
                return positions
            if len(positions) > 1:
                return _ambiguous(args.coin, positions)
            ((position, command),) = positions
            if args.level is None:
                request_close_at(
                    session,
                    command=command,
                    user_id=self._recipient.user_id,
                    level=None,
                    source_key=source_key,
                )
                session.commit()
                return ControlReply(
                    f"Cancelled the close-at-level on {_name(position)}.", "close_at_cancelled"
                )
            price = self._price(position)
            if price is None:
                return _no_price(position)
            long = position.direction == "long"
            level = args.level
            if level == price:
                return ControlReply(
                    f"{_p(level)} is the price now. Say 'close {args.coin} now' to close it.",
                    "close_at_is_market",
                )
            profit_side = level > price if long else level < price
            if not profit_side:
                # On the stop side: the same as moving the stop there (rests on BloFin).
                stop_args = MoveStopArgs(coin=args.coin, stop=level)
                return self._move_stop(
                    session, position, command, stop_args, source_key, price, close_at=True
                )
            request_close_at(
                session,
                command=command,
                user_id=self._recipient.user_id,
                level=level,
                direction="above" if long else "below",
                source_key=source_key,
            )
            session.commit()
        verb = "rises to" if long else "falls to"
        return ControlReply(
            f"OK: I'll close {_name(position)} when the price {verb} {_p(level)} "
            f"(now {_p(price)}){_at_level_words(position, level)}.\n"
            "The bot checks it every step (about 15 s) and closes at market. Your stop stays "
            "where it is. Say 'cancel close "
            f"{args.coin}' to drop it.",
            "close_at_requested",
        )

    def _move_stop_request(
        self, refs: list[UUID], args: MoveStopArgs, *, source_key: str | None
    ) -> ControlReply:
        if args.breakeven == (args.stop is not None):
            return ControlReply(
                "Give a stop price or say break-even, e.g. 'move ETH stop to 3120'.",
                "stop_unreadable",
            )
        with self._factory() as session:
            refused = self._refusal(session)
            if refused is not None:
                return refused
            positions = self._positions(session, args.coin, refs)
            if isinstance(positions, ControlReply):
                return positions
            if len(positions) > 1:
                return _ambiguous(args.coin, positions)
            ((position, command),) = positions
            price = self._price(position)
            if price is None:
                return _no_price(position)
            return self._move_stop(session, position, command, args, source_key, price)

    # ------------------------------------------------------------------ internals

    def _move_stop(
        self,
        session: Session,
        position: OpenPosition,
        command: ExecutionCommand,
        args: MoveStopArgs,
        source_key: str | None,
        price: Decimal,
        *,
        close_at: bool = False,
    ) -> ControlReply:
        from app.services.demo_owner_requests import (
            ladder_stop_terms,
            pending_owner_stop_request,
            request_owner_stop_move,
        )

        long = position.direction == "long"
        current = position.stop_price
        terms = ladder_stop_terms(session, command=command)
        if terms is None:
            return ControlReply(
                f"I can't read the bot's exit plan for {_name(position)}, so nothing was "
                "changed. Use the Bot page for this one.",
                "ladder_terms_unreadable",
            )
        note = ""
        if args.breakeven:
            level = terms.breakeven  # the ladder's own level: entry plus costs, on the tick
            what = f"break-even ({_p(level)}, entry plus costs)"
        else:
            assert args.stop is not None
            # The ladder rounds a stop to the tick away from the market, so it never sits
            # closer to the price than asked; the checks below use that rounded level.
            rounding = ROUND_FLOOR if long else ROUND_CEILING
            level = (args.stop / terms.tick_size).to_integral_value(rounding) * terms.tick_size
            what = _p(level)
            if level != args.stop:
                note = f" (your {_p(args.stop)} rounded to BloFin's {_p(terms.tick_size)} tick)"
        if level <= 0:
            return ControlReply("That stop is not a valid price.", "stop_unreadable")
        if (level >= price) if long else (level <= price):
            side = "below" if long else "above"
            return ControlReply(
                f"A stop at {what} would close {_name(position)} at once: the BloFin price is "
                f"{_p(price)} and a {position.direction}'s stop must be {side} it. Say 'close "
                f"{_coin(position)} now' to close it.",
                "stop_past_price",
            )
        if current is not None and ((level <= current) if long else (level >= current)):
            return ControlReply(
                f"Not moved: {what} is not tighter than the current stop {_p(current)} on "
                f"{_name(position)}. From Telegram the stop only ever moves closer to the price "
                "(it never loosens).",
                "stop_not_tighter",
            )
        pending = pending_owner_stop_request(
            session, command=command, applied_keys=_applied_move_keys(session, command)
        )
        request_owner_stop_move(
            session,
            command=command,
            user_id=self._recipient.user_id,
            stop=None if args.breakeven else level,
            breakeven=args.breakeven,
            source_key=source_key,
        )
        session.commit()
        moved_from = f" (from {_p(current)})" if current is not None else ""
        head = (
            f"OK: closing {_name(position)} if the price reaches {what}: the stop moves there"
            if close_at
            else f"OK: moving the stop on {_name(position)} to {what}{moved_from}"
        )
        if self._settings.governed_demo_ladder_backup_stop:
            follow = "the stop resting on BloFin follows, so it fills on touch."
        else:
            follow = (
                "the bot watches the price and closes at market when it reaches it "
                "(no stop is placed on BloFin)."
            )
        earlier = ""
        if pending is not None and pending.sequence != 0:
            was = "break-even" if pending.breakeven else _p(pending.stop or Decimal(0))
            earlier = (
                f"\nNote: your earlier request to move it to {was} isn't applied yet; "
                "requests are applied in order, and a looser one is skipped."
            )
        return ControlReply(
            f"{head}{note}{_at_level_words(position, level)}.\nThe bot moves it {_CYCLE_WORDS} "
            f"and {follow}{earlier}",
            "stop_move_requested",
        )

    def _refusal(self, session: Session) -> ControlReply | None:
        reason = control_refusal(self._settings, self._recipient.organization_id)
        if reason is not None:
            return ControlReply(reason, "refused")
        role = session.scalar(
            select(Membership.role).where(
                Membership.organization_id == self._recipient.organization_id,
                Membership.user_id == self._recipient.user_id,
            )
        )
        if role != MembershipRole.OWNER:
            return ControlReply("Only the account owner can change trades.", "not_owner")
        return None

    def _positions(
        self, session: Session, coin: str | None, refs: list[UUID] | None = None
    ) -> list[tuple[OpenPosition, ExecutionCommand]] | ControlReply:
        """The coin's open bot ladder trades with their commands, or the reply saying why
        there are none (no trade, a manual trade, a trade the bot cannot close). The
        journal trade ids the answer is about are appended to ``refs``."""

        from app.services.dashboard.open_positions import open_positions

        tenant = TenantContext(
            user_id=self._recipient.user_id,
            organization_id=self._recipient.organization_id,
            email="",
            membership_role=MembershipRole.OWNER,
        )
        view = open_positions(session, self._settings, tenant, demo_marks=True)
        on_coin = [p for p in view.items if coin is None or _coin(p) == coin]
        bots = [p for p in on_coin if p.kind == "bot" and p.can_close]
        if refs is not None:
            refs.extend(p.trade_id for p in (bots or on_coin[:1]))
        if not bots:
            what = f"{coin} " if coin else ""
            manual = [p for p in on_coin if p.kind == "manual"]
            if manual:
                return ControlReply(
                    f"{_name(manual[0])} is your own manual trade on BloFin, not a bot trade. "
                    "The bot can't change it; close or move it on BloFin.",
                    "manual_trade",
                )
            if on_coin:
                return ControlReply(
                    f"{_name(on_coin[0])} isn't a bot ladder trade, so the bot can't close or "
                    "move it from here. Use the Bot page or BloFin.",
                    "not_closable",
                )
            return ControlReply(f"No open {what}bot trade.", "no_trade")
        commands = _commands(session, [p.trade_id for p in bots])
        found = [(p, commands[p.trade_id]) for p in bots if p.trade_id in commands]
        if not found:
            return ControlReply(f"No open {coin or ''} bot trade.".replace("  ", " "), "no_trade")
        return found

    def _price(self, position: OpenPosition) -> Decimal | None:
        """A fresh BloFin ticker read for the instrument (never the dashboard's mark, which
        can be two minutes old or from another source): the price a stop is checked against."""

        return self._price_of(f"{_coin(position)}-USDT")


def _applied_move_keys(session: Session, command: ExecutionCommand) -> frozenset[str]:
    from app.repositories.position_exit_events import PositionExitEventRepository
    from app.services.partial_exits.flags import BLOFIN_DEMO_VENUE

    _fills, moves = PositionExitEventRepository(session).load(
        organization_id=command.organization_id,
        execution_lifecycle_id=command.id,
        venue=BLOFIN_DEMO_VENUE,
    )
    return frozenset(move.key for move in moves)


def _safe_public_price(instrument: str) -> Decimal | None:
    try:
        return public_last_price(instrument)
    except Exception as exc:
        logger.warning("telegram_control_price_unreadable", error_class=type(exc).__name__)
        return None


def _commands(session: Session, trade_ids: Sequence[UUID]) -> dict[UUID, ExecutionCommand]:
    rows = session.execute(
        select(JournalTrade.id, ExecutionCommand)
        .join(ExecutionCommand, ExecutionCommand.id == JournalTrade.execution_lifecycle_id)
        .where(JournalTrade.id.in_(list(trade_ids)))
    ).all()
    return {trade_id: command for trade_id, command in rows}  # noqa: C416


def _source(source_key: str | None) -> dict[str, object]:
    return {"source_key": source_key} if source_key else {}


def _coin(position: OpenPosition) -> str:
    symbol = position.symbol.upper().replace("-", "")
    return symbol[:-4] if symbol.endswith("USDT") and len(symbol) > 4 else symbol


def _name(position: OpenPosition) -> str:
    return f"{_coin(position)} {position.direction}"


def _p(value: Decimal) -> str:
    return format(value.normalize(), ",f")


def _share(fraction: Decimal) -> str:
    if fraction == Decimal("0.5"):
        return "half"
    if fraction == Decimal("0.25"):
        return "a quarter"
    if abs(fraction * 3 - 1) < Decimal("0.000001"):
        return "a third"
    return f"{format((fraction * 100).quantize(Decimal('0.1')).normalize(), 'f')}%"


def _money(value: Decimal) -> str:
    sign = "+" if value > 0 else "-" if value < 0 else ""
    return f"{sign}${abs(value):,.2f}"


def _r_per_dollar(position: OpenPosition) -> Decimal | None:
    pnl, r = position.unrealized_pnl, position.unrealized_r
    if pnl is None or r is None or r == 0 or pnl == 0:
        return None
    return r / pnl


def _pnl_words(position: OpenPosition) -> str:
    pnl = position.unrealized_pnl
    if pnl is None:
        return ""
    r = position.unrealized_r
    return f" ({_money(pnl)}" + (f", {r:+.2f}R)" if r is not None else ")")


def _at_level_words(position: OpenPosition, level: Decimal) -> str:
    """What the open size makes or loses at ``level``: $ with R next to it."""

    if position.quantity is None:
        return ""
    sign = Decimal("1") if position.direction == "long" else Decimal("-1")
    dollars = (level - position.entry_price) * sign * position.quantity
    per = _r_per_dollar(position)
    r = f", {dollars * per:+.2f}R" if per is not None else ""
    return f"; at {_p(level)} that is {_money(dollars)}{r} on what's open"


def _ambiguous(
    coin: str, positions: Sequence[tuple[OpenPosition, ExecutionCommand]]
) -> ControlReply:
    return ControlReply(
        f"There are {len(positions)} open {coin} bot trades; I won't guess which one. "
        "Use the Bot page for this one.",
        "ambiguous",
    )


def _no_price(position: OpenPosition) -> ControlReply:
    return ControlReply(
        f"I can't read a fresh {_coin(position)} price right now, so nothing was changed. "
        "Try again in a moment.",
        "price_unavailable",
    )
