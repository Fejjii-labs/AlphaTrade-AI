"""Read model for the Bot page "Telegram instructions" card. Read-only; no IO beyond the DB.

The owner sees his own instruction rows. A guest sandbox sees the sample rows seeded
into it (``guest_demo_seed_telegram``), labelled as a simulation, plus a sample
Telegram exchange built from those rows. List and cancel commands are not shown.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.guest_sandbox import organization_is_guest
from app.db.telegram_trade_instructions import TelegramTradeInstructionRow
from app.schemas.telegram_instructions import (
    InstructionCardState,
    TelegramAlertItem,
    TelegramExchangeLine,
    TelegramInstructionItem,
    TelegramInstructionsView,
)
from app.services.guest_demo_seed_telegram import DATA_SAMPLE_MESSAGE
from app.telegram_trade_instructions.alert_store import alert_card_items
from app.telegram_trade_instructions.alerts import KIND_ALERT
from app.telegram_trade_instructions.market_conditions import describe_payload

CARD_LIMIT = 20
_SKIP_REASONS = {
    "sliced_through": "price sliced through the level (no exhaustion)",
    "stop_traded": "price traded through the stop before an entry",
}
_REFUSAL_WORDS = {
    "execution_unavailable": "Telegram trading was off",
    "price_stale": "the price could not be read fresh",
    "level_too_far": "the level was too far from the price",
    "stop_too_far": "the stop was too far from the entry",
    "stop_wrong_side": "the stop was on the wrong side",
    "risk_above_configured": "the risk was above the normal risk per trade",
    "safety_epoch_blocking": "the kill switch or a safety hold was on",
    "planned_reward_risk_below_minimum": "the targets gave less than 1:1",
}


# Guest sample of the trade-control commands (docs/plans/2026-12-07-telegram-control-gate.md
# A3), on the sample "long ETH now sl 3120" trade. The words are those of
# ``telegram_trade_control.service``; numbers are sample data.
CONTROL_SAMPLE: tuple[tuple[str, str], ...] = (
    ("owner", "move ETH stop to break-even"),
    (
        "bot",
        "OK: moving the stop on ETH long to break-even (from 3,120) (entry plus costs).\n"
        "The bot moves it on its next step (within about 15 s) and the stop resting on "
        "BloFin follows, so it fills on touch.",
    ),
    ("bot", "🛡️ Stop moved as you asked: ETH long\nStop moved to break-even: 3,151.6"),
    ("owner", "close ETH at 3,240"),
    (
        "bot",
        "OK: I'll close ETH long when the price rises to 3,240 (now 3,205); at 3,240 that "
        "is +$46.80, +1.56R on what's open.\nThe bot checks it every step (about 15 s) and "
        "closes at market. Your stop stays where it is. Say 'cancel close ETH' to drop it.",
    ),
    ("owner", "close half ETH"),
    (
        "bot",
        "OK: closing 0.26 ETH (half of your ETH long, rounded down to BloFin's step) at "
        "market, leaving 0.27.\nThe bot sends it on its next step (within about 15 s), then "
        "resizes your take-profits to what's left. Your stop stays where it is and covers all "
        "of it. You'll get a message when it's done.",
    ),
    (
        "bot",
        "Closed 49% of ETH long as you asked: 0.26 ETH at 3,205 (+$14.30 on this part, after "
        "est. fees).\nStill open: 0.27 ETH. Take-profits resized to what's left; the stop at "
        "3,151.6 covers all of it.",
    ),
    ("owner", "close a third and move the stop to 3,180"),
    (
        "bot",
        "OK: closing 0.09 ETH (a third of your ETH long) at market, leaving 0.18.\nThe bot "
        "sends it on its next step (within about 15 s), then resizes your take-profits to "
        "what's left. Your stop stays where it is and covers all of it. You'll get a message "
        "when it's done.\n\nOK: moving the stop on ETH long to 3,180 (from 3,151.6); at 3,180 "
        "that is +$5.40, +0.18R on what's open.\nThe bot moves it on its next step (within "
        "about 15 s) and the stop resting on BloFin follows, so it fills on touch.",
    ),
    ("owner", "close ETH now"),
    (
        "bot",
        "Closing now: ETH long (+$29.40, +0.98R).\nThe bot sends one market close on its "
        "next step (within about 15 s); you'll get its close message.",
    ),
)


def telegram_instructions_view(
    session: Session, settings: Settings, *, organization_id: UUID, now: datetime | None = None
) -> TelegramInstructionsView:
    rows = list(
        session.scalars(
            select(TelegramTradeInstructionRow)
            .where(
                TelegramTradeInstructionRow.organization_id == organization_id,
                TelegramTradeInstructionRow.outcome == "instruction",
                # Alerts have their own section and limit; they never crowd the trades.
                or_(
                    TelegramTradeInstructionRow.kind.is_(None),
                    TelegramTradeInstructionRow.kind != KIND_ALERT,
                ),
            )
            .order_by(TelegramTradeInstructionRow.received_at.desc())
            .limit(CARD_LIMIT)
        )
    )
    items = [item for item in (_item(row) for row in rows) if item is not None]
    items.sort(key=lambda item: (item.state not in {"watching", "triggered"}, -_ts(item)))
    guest = organization_is_guest(session, organization_id)
    alerts = alert_card_items(
        session,
        organization_id,
        volume_timeframe=settings.telegram_alert_volume_timeframe,
        level_timeframe=settings.telegram_alert_level_timeframe,
        now=now,
    )
    return TelegramInstructionsView(
        enabled=settings.telegram_trade_instructions_enabled or guest,
        simulation=guest,
        items=items,
        # The sample exchange is the guest sandbox's simulation only.
        example=[*_example(items, alerts), *_strategy_example()] if guest else [],
        alerts_enabled=settings.telegram_market_alerts_enabled or guest,
        alerts=alerts,
    )


def _ts(item: TelegramInstructionItem) -> float:
    return item.received_at.timestamp()


def _item(row: TelegramTradeInstructionRow) -> TelegramInstructionItem | None:
    if row.coin is None or row.side not in {"long", "short"} or row.stop is None:
        return None
    plan = row.plan or {}
    targets = [_price(str(t.get("price"))) for t in plan.get("targets", []) if isinstance(t, dict)]
    state, reason = _state(row)
    return TelegramInstructionItem(
        id=str(row.id),
        message=row.raw_text[:300],
        coin=row.coin,
        side=cast(Any, row.side),
        entry=_entry(row),
        stop=_price(row.stop),
        targets=targets,
        conditions=_conditions(row),
        state=state,
        reason=reason,
        received_at=row.received_at,
        expires_at=row.expires_at,
        latency_ms=_latency(row) if state in {"entered", "closed"} else None,
        route=_route(row),
    )


def _route(row: TelegramTradeInstructionRow) -> Literal["venue", "bot"] | None:
    """Where a level instruction waits: on BloFin (trigger order) or watched by the bot."""

    if row.kind != "level":
        return None
    if row.venue_algo_id or (row.plan or {}).get("route") == "venue":
        return "venue"
    return "bot"


def _state(row: TelegramTradeInstructionRow) -> tuple[InstructionCardState, str | None]:
    reason = row.reason or ""
    if row.state == "armed":
        return "watching", None
    if row.state in {"triggered", "entered", "expired", "closed", "failed"}:
        return cast(InstructionCardState, row.state), None
    if row.state == "cancelled":
        if reason in _SKIP_REASONS:
            return "skipped", _SKIP_REASONS[reason]
        return "cancelled", None
    if row.state == "refused":
        return "refused", _REFUSAL_WORDS.get(reason, "a safety check refused it")
    return "refused", None


def _entry(row: TelegramTradeInstructionRow) -> str:
    if row.kind == "now" or row.level is None:
        return "now"
    verb = "rises to" if row.trigger_direction == "rises_to" else "falls to"
    return f"{verb} {_price(row.level)}"


def _conditions(row: TelegramTradeInstructionRow) -> list[str]:
    plan = row.plan or {}
    parsed = row.parsed or {}
    conditions = plan.get("conditions") or parsed.get("conditions") or {}
    words: list[str] = []
    if not isinstance(conditions, dict):
        return words
    if conditions.get("raw"):
        return ["instant (no guards)"]
    if conditions.get("close_timeframe"):
        words.append(
            f"{conditions['close_timeframe']} close {conditions.get('close_direction') or 'beyond'}"
        )
    if conditions.get("volume_slows"):
        words.append("volume slows")
    if conditions.get("no_spike"):
        words.append("no big pump/dump")
    words.extend(describe_payload(conditions.get("data")))
    return words


def _latency(row: TelegramTradeInstructionRow) -> int | None:
    stages = row.latency_ms or {}
    # A BloFin trigger: touch to fill on BloFin (arming happened long before).
    keys = (
        ("venue_fill_ms",) if _route(row) == "venue" else ("order_acknowledged", "armed", "replied")
    )
    for key in keys:
        value = stages.get(key)
        if isinstance(value, int) and value >= 0:
            return value
    return None


def _price(value: object) -> str:
    try:
        text = format(Decimal(str(value)).normalize(), "f")
    except Exception:
        return str(value)
    return text


def _grouped(value: str) -> str:
    try:
        return format(Decimal(value).normalize(), ",f")
    except Exception:
        return value


def _data_example(items: list[TelegramInstructionItem]) -> list[TelegramExchangeLine]:
    """Exchange-data conditions in the sandbox: the reply and a waiting note, with
    clearly labelled sample values (no exchange is read in the demo)."""

    sample = next((i for i in items if i.message == DATA_SAMPLE_MESSAGE), None)
    if sample is None:
        return []
    only_if = ", ".join(sample.conditions)
    return [
        TelegramExchangeLine(speaker="owner", text=sample.message),
        TelegramExchangeLine(
            speaker="bot",
            text=f"✅ Armed: {sample.coin} {sample.side}\nEntry: {sample.entry}\n"
            f"Stop: {sample.stop}\nOnly if: {only_if}",
            button="Cancel",
        ),
        TelegramExchangeLine(
            speaker="bot",
            text="Waiting: your level is reached but the exchange data does not allow the "
            "entry yet.\n✓ funding -0.0041% (needed below 0%)\n"
            "✗ open interest +0.42% over 1h (needed +1% or more)\n"
            "Data: sample values (simulation; the live bot reads Binance USD-M)",
        ),
    ]


def _example(
    items: list[TelegramInstructionItem], alerts: Sequence[TelegramAlertItem] = ()
) -> list[TelegramExchangeLine]:
    """A sample Telegram exchange from the sandbox's own sample instructions."""

    lines: list[TelegramExchangeLine] = []
    entered = next((i for i in items if i.state == "entered" and i.route != "venue"), None)
    if entered is not None:
        lines.append(TelegramExchangeLine(speaker="owner", text=entered.message))
        plan = (
            f"✅ Armed: {entered.coin} {entered.side}\nEntry: {entered.entry}\n"
            f"Stop: {entered.stop}\n"
            + "\n".join(f"TP{n}: {p}" for n, p in enumerate(entered.targets, start=1))
        )
        lines.append(TelegramExchangeLine(speaker="bot", text=plan, button="Cancel"))
        seconds = (entered.latency_ms or 400) / 1000
        lines.append(
            TelegramExchangeLine(
                speaker="bot", text=f"✅ Entered: {entered.coin} {entered.side} in {seconds:.1f} s"
            )
        )
    resting = next((i for i in items if i.state == "entered" and i.route == "venue"), None)
    if resting is not None:
        level = resting.entry.split()[-1]
        lines.append(TelegramExchangeLine(speaker="owner", text=resting.message))
        lines.append(
            TelegramExchangeLine(
                speaker="bot",
                text=f"✅ Armed: {resting.coin} {resting.side}\nEntry: {resting.entry}\n"
                f"Resting on BloFin at {_grouped(level)} (fills instantly when touched)\n"
                f"Stop: {resting.stop}",
                button="Cancel",
            )
        )
        filled = f", filled in {resting.latency_ms} ms" if resting.latency_ms is not None else ""
        lines.append(
            TelegramExchangeLine(
                speaker="bot",
                text=f"✅ Entered at {_grouped(level)} (BloFin trigger{filled})",
            )
        )
    if entered is not None:
        # Trade control (plan A3): close / close at a level / move the stop, as a sample.
        lines.extend(
            TelegramExchangeLine(speaker=speaker, text=text) for speaker, text in CONTROL_SAMPLE
        )
    lines.extend(_data_example(items))
    alert = next((a for a in alerts if a.last_message), None)
    if alert is not None:
        lines.append(TelegramExchangeLine(speaker="owner", text=alert.message))
        lines.append(
            TelegramExchangeLine(
                speaker="bot",
                text=f"🔔 Alert set: {alert.watch}\nOnce, then it stops. Alerts never trade.",
                button="Cancel",
            )
        )
        lines.append(TelegramExchangeLine(speaker="bot", text=str(alert.last_message)))
    # Watchlist and status commands, sample data (telegram_trade_instructions.control).
    from app.telegram_trade_instructions.control import sample_exchange

    for speaker, text, button in sample_exchange():
        lines.append(TelegramExchangeLine(speaker=speaker, text=text, button=button))
    skipped = next((i for i in items if i.state == "skipped"), None)
    if skipped is not None:
        lines.append(TelegramExchangeLine(speaker="owner", text=skipped.message))
        lines.append(
            TelegramExchangeLine(
                speaker="bot",
                text=f"Skipped: {skipped.reason or 'the conditions did not hold'}. "
                f"{skipped.coin} {skipped.side}, {skipped.entry}, stop {skipped.stop}",
            )
        )
    return lines


def _strategy_example() -> list[TelegramExchangeLine]:
    """Per-coin strategy control, as a sample exchange (no account data)."""

    from app.telegram_trade_instructions.strategy_control import sample_exchange

    return [
        TelegramExchangeLine(speaker=speaker, text=text, button=button)
        for speaker, text, button in sample_exchange()
    ]
