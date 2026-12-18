"""Telegram pages for governed BloFin demo trade opens and final closes.

Opt-in. ``demo_trade_opened`` and ``demo_trade_closed`` are optional
safety-alert codes: they send only when listed in
``TELEGRAM_SAFETY_ALERT_ALLOWLIST`` and the existing ``telegram_bot_token``
and ``telegram_chat_id`` are set (``TELEGRAM_ALERTS_ENABLED`` does not gate
them, like every safety-alert code). No new secret is added. When off,
nothing is queued.

Pages are queued on the caller's session and sent after commit, so a
rolled-back write never notifies. They are sent on a background thread (each
HTTP attempt times out within 5 seconds), so a worker cycle never waits on
Telegram. The open page is retried until Telegram takes it: the entry
transaction stores ``open_page_due`` and a send Telegram accepted stores
``open_page_sent`` (``audit_logs``, ``resource_type`` ``demo_trade_open_page``,
the command id as ``resource_id``), and each reconcile of the trade queues the
page again while it is due and not sent, so it still goes out before the close
page. A restart therefore never sends it twice, except when the process dies
between Telegram's answer and that one write. Other pages are sent once; a
failed send is logged and not retried. Stepped-exit
take-profit fills and stop moves have their own message
(``services/demo_ladder_telegram.py``).

Stop, size and strategy family come from the immutable trade plan, not the
editable Journal row. Pages are plain text: coin, direction, strategy family,
prices, dollar risk/result and local times; never IDs, hashes or exit codes.
The close result is in dollars after fees (the verified Journal fee total, or
an estimate at the BloFin taker rate, labelled as such) and in R against the
plan stop. Funding is not included. The final price is the size-weighted
average exit price.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.candidate_alerts.content import ALERT_TIMEZONE
from app.core.config import Settings
from app.db.models import AuditLog, ExecutionCommand, JournalTrade
from app.guardrails.redaction import redact_text
from app.schemas.common import TradeDirection
from app.services.notifications.message_switches import telegram_message_switched_on
from app.services.paper_exit_monitor import ExitMonitorAlert
from app.services.safety_alerts import (
    queue_safety_alert,
    safety_alert_telegram_allowed,
    telegram_safety_configured,
)

DEMO_TRADE_OPENED = "demo_trade_opened"
DEMO_TRADE_CLOSED = "demo_trade_closed"
OPEN_PAGE_RESOURCE = "demo_trade_open_page"
OPEN_PAGE_DUE = "open_page_due"
OPEN_PAGE_SENT = "open_page_sent"
_R_QUANT = Decimal("0.01")


def demo_trade_pages_enabled(settings: Settings, code: str) -> bool:
    """True when this page is allowlisted and the bot token and chat id are set."""

    return safety_alert_telegram_allowed(settings, code) and telegram_safety_configured(settings)


def _price(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _text(value: str, limit: int) -> str:
    return redact_text(value.strip())[:limit]


def r_multiple(
    *, direction: TradeDirection, entry_price: Decimal, stop_price: Decimal, price: Decimal
) -> str:
    """Gross R of ``price`` from the entry against the stop, or ``unknown``."""

    long = direction is TradeDirection.LONG
    risk = entry_price - stop_price if long else stop_price - entry_price
    if risk <= 0 or not price.is_finite():
        return "unknown"
    reward = price - entry_price if long else entry_price - price
    return f"{(reward / risk).quantize(_R_QUANT)}R"


def target_r_multiples(
    *,
    direction: TradeDirection,
    entry_price: Decimal,
    stop_price: Decimal,
    targets: Sequence[Mapping[str, object]],
) -> list[tuple[str, str]]:
    """``(label, R)`` per planned target, measured from the actual entry, before fees."""

    rows: list[tuple[str, str]] = []
    for index, target in enumerate(targets, start=1):
        label = _text(str(target.get("label") or f"TP{index}"), 12)
        try:
            price = Decimal(str(target.get("price")))
        except (InvalidOperation, ValueError):
            rows.append((label, "unknown"))
            continue
        rows.append(
            (
                label,
                r_multiple(
                    direction=direction, entry_price=entry_price, stop_price=stop_price, price=price
                ),
            )
        )
    return rows


def _exit_text(exit_reason: str) -> str:
    """``target_hit`` -> ``Target hit``: the page shows words, not exit codes."""

    words = _text(exit_reason, 60).replace("_", " ").replace(":", ": ").strip() or "closed"
    return words[:1].upper() + words[1:]


_VERIFIED_EXIT_PREFIX = "verified_blofin_demo_"
_FAMILY_NAMES = {
    "nested_continuation": "Nested Continuation",
    "sfp": "Swing Failure Pattern",
    "d_line": "D-line",
}
# BloFin taker fee (market entry and triggered TP/SL), used only when the
# journal has no verified fee total; the page then labels fees as estimated.
_ESTIMATED_TAKER_FEE = Decimal("0.0006")


def strategy_family_name(setup_type: object) -> str:
    """``nested_continuation`` -> ``Nested Continuation``; no names, hashes or versions."""

    key = str(getattr(setup_type, "value", setup_type) or "").strip().lower()
    if key in _FAMILY_NAMES:
        return _FAMILY_NAMES[key]
    words = [w for w in key.replace("-", "_").split("_") if w]
    return " ".join(w.capitalize() for w in words)[:60]


def _coin(symbol: str) -> str:
    """``TAO-USDT`` / ``TAOUSDT`` -> ``TAO``."""

    compact = symbol.rsplit(":", 1)[-1].upper().replace("-", "").replace("_", "")
    for quote in ("USDT", "USDC", "USD"):
        if compact.endswith(quote) and len(compact) > len(quote):
            return compact[: -len(quote)]
    return compact or symbol


def _money(value: Decimal) -> str:
    sign = "+" if value > 0 else "-" if value < 0 else ""
    return f"{sign}${abs(value):,.2f}"


def _signed_r(value: Decimal) -> str:
    return f"{'+' if value > 0 else ''}{value.quantize(_R_QUANT)}R"


def _risk_per_unit(direction: TradeDirection, entry: Decimal, stop: Decimal) -> Decimal:
    return entry - stop if direction is TradeDirection.LONG else stop - entry


def _clock(at: datetime | None, *, with_day: bool = False, zone: bool = True) -> str | None:
    if at is None:
        return None
    local = at.astimezone(ALERT_TIMEZONE)
    return local.strftime(("%a " if with_day else "") + "%H:%M" + (" %Z" if zone else ""))


def _duration(start: datetime, end: datetime) -> str:
    minutes = max(0, int((end - start).total_seconds() // 60))
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {mins}m"
    return f"{mins}m"


def _exit_words(exit_reason: str) -> str:
    if not exit_reason.startswith(_VERIFIED_EXIT_PREFIX):
        return _exit_text(exit_reason).lower()
    kinds = set(exit_reason[len(_VERIFIED_EXIT_PREFIX) :].split("_"))
    if "owner" in kinds:  # verified_blofin_demo_owner_close: the owner's "Close now"
        return "closed by the owner (Close now)"
    if "sl" in kinds and kinds & {"tp", "normal"}:
        return "stop hit after a partial take-profit"
    if "sl" in kinds:
        return "stop-loss hit"
    if "tp" in kinds:
        return "take-profit hit"
    return "closed by the bot"


def target_net_dollars(
    *, direction: TradeDirection, entry_price: Decimal, price: Decimal, coins: Decimal
) -> Decimal:
    """Dollars a part of ``coins`` makes when it closes at ``price``, after estimated fees.

    Fees are estimated at the BloFin taker rate on the entry and the exit of this part.
    The "TP hit" message uses this same function for the part that filled, so a target's
    dollar figure equals the later "TP hit" figure when the leg fills at its price.
    """

    long = direction is TradeDirection.LONG
    move = price - entry_price if long else entry_price - price
    return move * coins - (entry_price + price) * coins * _ESTIMATED_TAKER_FEE


def share_text(part: Decimal, whole: Decimal) -> str:
    """``part`` of ``whole`` as a short percentage: ``15%``, or ``0.5%`` below one percent."""

    if whole <= 0:
        return "?"
    value = part / whole * 100
    rounded = value.quantize(Decimal("1"))
    if rounded == 0 and value > 0:
        rounded = value.quantize(Decimal("0.1"))
    return f"{_price(rounded)}%"


def target_r_and_dollars(
    r_text: str,
    *,
    direction: TradeDirection,
    entry_price: Decimal,
    price: object,
    coins: Decimal | None,
    position_coins: Decimal | None,
) -> str:
    """``1.55R ≈ +$186.00 on 15%``: a target's R with what that leg makes if it fills there.

    Only the R when the leg's size, the position size or the price is not known.
    """

    try:
        level = Decimal(str(price))
    except (InvalidOperation, ValueError):
        return r_text
    sized = coins is not None and coins > 0 and position_coins is not None and position_coins > 0
    if not sized or r_text == "unknown" or not level.is_finite():
        return r_text
    assert coins is not None and position_coins is not None
    net = target_net_dollars(direction=direction, entry_price=entry_price, price=level, coins=coins)
    return f"{r_text} \u2248 {_money(net)} on {share_text(coins, position_coins)}"


def _target_coins(
    targets: Sequence[Mapping[str, object]],
    quantity: Decimal | None,
    target_quantities: Sequence[Decimal | None] | None,
) -> list[Decimal | None]:
    """Coins each target closes: the ladder's own leg sizes when given, else its fraction."""

    coins: list[Decimal | None] = []
    for index, target in enumerate(targets):
        if target_quantities is not None and index < len(target_quantities):
            coins.append(target_quantities[index])
            continue
        try:
            fraction = Decimal(str(target.get("size_fraction")))
        except (InvalidOperation, ValueError):
            fraction = Decimal("1") if len(targets) == 1 else None  # type: ignore[assignment]
        sized = quantity is not None and fraction is not None and fraction.is_finite()
        coins.append(quantity * fraction if sized and quantity is not None else None)
    return coins


def _targets_line(
    rr: Sequence[tuple[str, str]],
    targets: Sequence[Mapping[str, object]],
    *,
    direction: TradeDirection,
    entry_price: Decimal,
    quantity: Decimal | None = None,
    target_quantities: Sequence[Decimal | None] | None = None,
) -> str:
    prices = [_text(str(t.get("price", "")), 24) for t in targets]
    try:
        coins = _target_coins(targets, quantity, target_quantities)
        values = [
            target_r_and_dollars(
                value,
                direction=direction,
                entry_price=entry_price,
                price=target.get("price"),
                coins=leg,
                position_coins=quantity,
            )
            for (_label, value), target, leg in zip(rr, targets, coins, strict=False)
        ]
    except Exception:
        # The dollar figures are an extra: the page still goes out with the R only.
        values = [value for _label, value in rr]
    if len(rr) == 1:
        return f"Target: {prices[0]} ({values[0]})"
    if not rr:
        return "Target: none"
    return "Targets: " + ", ".join(
        f"{label} {price} ({value})"
        for (label, _r), price, value in zip(rr, prices, values, strict=False)
    )


def format_demo_trade_opened_text(
    *,
    symbol: str,
    strategy: str,
    timeframe: str,
    direction: TradeDirection,
    entry_price: Decimal,
    stop_price: Decimal,
    targets: Sequence[Mapping[str, object]],
    quantity: Decimal | None = None,
    opened_at: datetime | None = None,
    risk_percent: Decimal | None = None,
    target_quantities: Sequence[Decimal | None] | None = None,
) -> str:
    """Plain open page. With ``quantity`` (coins) each target also shows the dollars that
    leg makes if it fills there, after estimated fees; ``target_quantities`` are the
    ladder's own leg sizes in coins (lot-rounded), else the planned fractions are used."""

    rr = target_r_multiples(
        direction=direction, entry_price=entry_price, stop_price=stop_price, targets=targets
    )
    risk = _risk_per_unit(direction, entry_price, stop_price)
    stop_line = f"Stop: {_price(stop_price)}"
    if quantity is not None and quantity > 0 and risk > 0:
        stop_line += f" (risk {_money(risk * quantity).lstrip('+')}"
        if risk_percent is not None:
            stop_line += f", {_price(risk_percent)}% of equity"
        stop_line += ")"
    elif risk_percent is not None:
        stop_line += f" (risk {_price(risk_percent)}% of equity)"
    opened = _clock(opened_at)
    lines = [
        f"🟢 Demo trade opened: {_coin(symbol)} {direction.value}",
        f"Strategy: {_text(strategy, 60) or 'unlabeled'}, {timeframe}",
        f"Entry: {_price(entry_price)}",
        stop_line,
        _targets_line(
            rr,
            targets,
            direction=direction,
            entry_price=entry_price,
            quantity=quantity,
            target_quantities=target_quantities,
        ),
        *([f"Opened: {opened}"] if opened else []),
    ]
    return "\n".join(lines)


def format_demo_trade_closed_text(
    *,
    symbol: str,
    strategy: str,
    timeframe: str,
    direction: TradeDirection,
    exit_reason: str,
    entry_price: Decimal,
    exit_price: Decimal,
    stop_price: Decimal,
    targets: Sequence[Mapping[str, object]] = (),
    quantity: Decimal | None = None,
    fees: Decimal | None = None,
    opened_at: datetime | None = None,
    closed_at: datetime | None = None,
) -> str:
    """Plain close page: outcome, dollars after fees, R, planned R:R and times."""

    risk = _risk_per_unit(direction, entry_price, stop_price)
    long = direction is TradeDirection.LONG
    move = exit_price - entry_price if long else entry_price - exit_price
    sized = quantity is not None and quantity > 0
    fee_line: str | None = None
    if sized:
        assert quantity is not None
        estimated = fees is None or not fees.is_finite()
        paid = (
            (entry_price + exit_price) * quantity * _ESTIMATED_TAKER_FEE if estimated else abs(fees)  # type: ignore[arg-type]
        )
        net = move * quantity - paid
        result = f"Result: {_money(net)} after fees"
        if risk > 0:
            result += f" ({_signed_r(net / (risk * quantity))})"
        fee_line = f"Fees: {_money(paid).lstrip('+')}" + (" (estimated)" if estimated else "")
        outcome = "win" if net > 0 else "loss" if net < 0 else "break-even"
    else:
        r = move / risk if risk > 0 else None
        result = f"Result: {_signed_r(r)} before fees" if r is not None else "Result: unknown"
        outcome = "win" if move > 0 else "loss" if move < 0 else "break-even"
    icon = {"win": "✅", "loss": "❌", "break-even": "⚪"}[outcome]
    rr = target_r_multiples(
        direction=direction, entry_price=entry_price, stop_price=stop_price, targets=targets
    )
    planned = ", ".join(value for _, value in rr)
    held: str | None = None
    if opened_at is not None and closed_at is not None:
        opened_day = opened_at.astimezone(ALERT_TIMEZONE).date()
        other_day = opened_day != closed_at.astimezone(ALERT_TIMEZONE).date()
        held = (
            f"Held: {_clock(opened_at, with_day=other_day, zone=False)} → "
            f"{_clock(closed_at, with_day=other_day)} ({_duration(opened_at, closed_at)})"
        )
    elif closed_at is not None:
        held = f"Closed: {_clock(closed_at)}"
    lines = [
        f"{icon} Demo trade closed: {_coin(symbol)} {direction.value} ({outcome})",
        f"Strategy: {_text(strategy, 60) or 'unlabeled'}, {timeframe}",
        f"Exit: {_exit_words(exit_reason)}",
        f"Price: {_price(entry_price)} → {_price(exit_price)}",
        result,
        *([fee_line] if fee_line else []),
        *([f"Planned reward:risk: {planned}"] if planned else []),
        *([held] if held else []),
    ]
    return "\n".join(lines)


def open_page_steps(session: Session, command: ExecutionCommand) -> set[str]:
    """The open-page steps stored for this command (``open_page_due``, ``open_page_sent``)."""

    return {
        str((metadata or {}).get("operation"))
        for metadata in session.scalars(
            select(AuditLog.redacted_metadata).where(
                AuditLog.organization_id == command.organization_id,
                AuditLog.resource_type == OPEN_PAGE_RESOURCE,
                AuditLog.resource_id == str(command.id),
            )
        )
    }


def _record_open_page_step(
    session: Session, organization_id: UUID, user_id: UUID, command_id: UUID, step: str
) -> None:
    from app.schemas.audit import AuditRecordCreate
    from app.schemas.common import AuditEventType
    from app.services.audit_service import AuditService

    AuditService(session).record(
        AuditRecordCreate(
            request_id=f"op:{step}:{command_id}",
            trace_id=f"op:{step}:{command_id}",
            event_type=AuditEventType.DEMO_LIFECYCLE_RECONCILED,
            resource_type=OPEN_PAGE_RESOURCE,
            user_id=user_id,
            organization_id=organization_id,
            resource_id=str(command_id),
            metadata={"operator_job": "governed_demo_reconcile_pending", "operation": step},
        )
    )


def record_open_page_due(session: Session, command: ExecutionCommand) -> None:
    """Store, in the caller's transaction, that this command's open page must go out."""

    if OPEN_PAGE_DUE not in open_page_steps(session, command):
        _record_open_page_step(
            session, command.organization_id, command.user_id, command.id, OPEN_PAGE_DUE
        )


def open_page_sent_recorder(session: Session, command: ExecutionCommand) -> Callable[[], None]:
    """A hook for the background send: stores ``open_page_sent`` in its own transaction."""

    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    organization_id, user_id, command_id = command.organization_id, command.user_id, command.id

    def mark_sent() -> None:
        with factory() as own:
            known = own.scalar(
                select(AuditLog.id)
                .where(
                    AuditLog.organization_id == organization_id,
                    AuditLog.resource_type == OPEN_PAGE_RESOURCE,
                    AuditLog.resource_id == str(command_id),
                    AuditLog.redacted_metadata["operation"].as_string() == OPEN_PAGE_SENT,
                )
                .limit(1)
            )
            if known is None:
                _record_open_page_step(own, organization_id, user_id, command_id, OPEN_PAGE_SENT)
                own.commit()

    return mark_sent


def _queue(
    session: Session,
    settings: Settings,
    code: str,
    trade: JournalTrade,
    body: str,
    on_delivered: Callable[[], None] | None = None,
) -> None:
    queue_safety_alert(
        session,
        settings,
        ExitMonitorAlert(
            code=code,
            severity="info",
            message=body,
            fields={"dedup_key": f"{code}:{trade.id}"},
            telegram_verbatim=True,
            background=True,
            on_delivered=on_delivered,
        ),
    )


def queue_demo_trade_opened_telegram(
    session: Session,
    settings: Settings,
    trade: JournalTrade,
    *,
    strategy: str,
    stop_price: Decimal,
    targets: Sequence[Mapping[str, object]],
    quantity: Decimal | None = None,
    risk_percent: Decimal | None = None,
    target_quantities: Sequence[Decimal | None] | None = None,
    on_delivered: Callable[[], None] | None = None,
) -> bool:
    """Queue the open page. False when off (server or Settings switch) or no entry yet.

    ``quantity`` is the position size in coins (from the immutable plan); the
    page shows the dollar risk only when it is known. ``risk_percent`` is a
    per-family risk recorded on the plan (SFP forward test). ``on_delivered``
    runs on the background thread once Telegram has taken the page.
    """

    if not demo_trade_pages_enabled(settings, DEMO_TRADE_OPENED) or trade.entry_price is None:
        return False
    if not telegram_message_switched_on(session, trade.organization_id, DEMO_TRADE_OPENED):
        return False  # switched off in Settings -> Alerts
    body = format_demo_trade_opened_text(
        symbol=trade.symbol,
        strategy=strategy,
        timeframe=trade.timeframe,
        direction=trade.direction,
        entry_price=trade.entry_price,
        stop_price=stop_price,
        targets=targets,
        quantity=quantity,
        opened_at=getattr(trade, "entry_time", None),
        risk_percent=risk_percent,
        target_quantities=target_quantities,
    )
    _queue(session, settings, DEMO_TRADE_OPENED, trade, body, on_delivered)
    return True


def queue_demo_trade_closed_telegram(
    session: Session,
    settings: Settings,
    trade: JournalTrade,
    *,
    strategy: str,
    stop_price: Decimal,
    targets: Sequence[Mapping[str, object]] = (),
    quantity: Decimal | None = None,
) -> bool:
    """Queue the final-close page. False when off (server or Settings switch) or no exit facts."""

    if not demo_trade_pages_enabled(settings, DEMO_TRADE_CLOSED):
        return False
    if trade.entry_price is None or trade.exit_price is None:
        return False
    if not telegram_message_switched_on(session, trade.organization_id, DEMO_TRADE_CLOSED):
        return False  # switched off in Settings -> Alerts
    fees = getattr(trade, "fees", None)
    body = format_demo_trade_closed_text(
        symbol=trade.symbol,
        strategy=strategy,
        timeframe=trade.timeframe,
        direction=trade.direction,
        exit_reason=trade.exit_reason or "",
        entry_price=trade.entry_price,
        exit_price=trade.exit_price,
        stop_price=stop_price,
        targets=targets,
        quantity=quantity,
        fees=fees if isinstance(fees, Decimal) else None,
        opened_at=getattr(trade, "entry_time", None),
        closed_at=getattr(trade, "exit_time", None),
    )
    _queue(session, settings, DEMO_TRADE_CLOSED, trade, body)
    return True
