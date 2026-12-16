"""Telegram texts for trade instructions. Plain words: no ids, hashes or codes.

Dollar amounts sit next to each R, like the demo trade pages
(``services/demo_trade_telegram.py``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from app.candidate_alerts.content import ALERT_TIMEZONE
from app.telegram_trade_instructions.contracts import NeedsInput, Side
from app.telegram_trade_instructions.market_conditions import describe_all
from app.telegram_trade_instructions.validation import ArmedPlan, Refusal

CALLBACK_PREFIX = "ti1:"
_CANCEL = "c"
_R_QUANT = Decimal("0.01")

HELP = (
    "Examples: 'long ETH now sl 3120', 'short BTC 98500 sl 99200 tp 97000', "
    "'long ETH @3180 sl 3120 if vol slows exp 4h', "
    "'long ETH @3180 sl 3120 if funding is negative and OI rising 1% over 1h', "
    "'list', 'cancel ETH', 'cancel all'."
)


@dataclass(frozen=True, slots=True)
class InstructionView:
    """What a list or cancel message needs from a stored instruction."""

    instruction_id: UUID
    coin: str
    side: str
    kind: str
    level: Decimal | None
    stop: Decimal
    trigger_direction: str | None
    expires_at: datetime
    state: str
    # ``venue``: resting on BloFin as a trigger order (Option 2); ``watch``: the bot's
    # feed watches it (Option 1); None for "now" trades and older rows.
    route: str | None = None
    execution_command_id: UUID | None = None


def cancel_callback_data(instruction_id: UUID) -> str:
    return f"{CALLBACK_PREFIX}{_CANCEL}:{instruction_id.hex}"


def parse_cancel_callback(data: str | None) -> UUID | None:
    if not data or not data.startswith(CALLBACK_PREFIX):
        return None
    parts = data[len(CALLBACK_PREFIX) :].split(":")
    if len(parts) != 2 or parts[0] != _CANCEL:
        return None
    try:
        return UUID(hex=parts[1])
    except ValueError:
        return None


def cancel_keyboard(instruction_id: UUID) -> dict[str, object]:
    button = {"text": "Cancel", "callback_data": cancel_callback_data(instruction_id)}
    return {"inline_keyboard": [[button]]}


def format_armed(
    plan: ArmedPlan,
    *,
    risk_usd: Decimal | None,
    entered: bool = False,
    on_venue: bool = False,
    note: str | None = None,
    data_note: str | None = None,
) -> str:
    instruction = plan.instruction
    head = "✅ Entered" if entered else "✅ Armed"
    lines = [f"{head}: {instruction.coin} {instruction.side.value}"]
    lines.append(f"Entry: {_entry_words(plan)}")
    if on_venue:
        lines.append(
            f"Resting on BloFin at {_grouped(plan.entry_reference)} (fills instantly when touched)"
        )
        if note:
            lines.append(note)
    stop = f"Stop: {_price(plan.stop)}"
    if risk_usd is not None:
        stop += f" (risk {_money(risk_usd)})"
    lines.append(stop)
    lines.extend(_target_lines(plan, risk_usd))
    if plan.runner_fraction > 0:
        lines.append(f"Runner: {_percent(plan.runner_fraction)} after the last target")
    source = _targets_source_words(plan)
    if source:
        lines.append(source)
    conditions = _condition_words(plan)
    if conditions:
        lines.append(f"Only if: {conditions}")
    if data_note:
        lines.append(f"Exchange data at entry:\n{data_note}")
    lines.append(f"Expires: {_clock(plan.expires_at)}")
    if not entered:
        lines.append("Tap Cancel to undo.")
    return "\n".join(lines)


def format_refusal(refusal: Refusal) -> str:
    return f"Not armed: {refusal.message}"


def format_needs_input(needs: NeedsInput) -> str:
    detail = needs.detail or "I couldn't read that instruction."
    return f"Not armed: {detail}\n{HELP}"


def format_unavailable() -> str:
    return "Not armed: trading from Telegram isn't switched on yet."


def format_list(views: Sequence[InstructionView]) -> str:
    if not views:
        return "No open instructions."
    lines = ["Open instructions:"]
    for index, view in enumerate(views, start=1):
        lines.append(f"{index}. {_summary(view)}")
    return "\n".join(lines)


def format_cancelled(views: Sequence[InstructionView]) -> str:
    if not views:
        return "Nothing to cancel."
    if len(views) == 1:
        return f"Cancelled: {_summary(views[0])}"
    return "Cancelled:\n" + "\n".join(f"- {_summary(view)}" for view in views)


def format_too_late(views: Sequence[InstructionView]) -> str:
    lines = [f"Too late to cancel, it already triggered: {_summary(view)}" for view in views]
    lines.append("The trade is managed like any bot trade (Bot page, Journal).")
    return "\n".join(lines)


def format_watch_lost(view: InstructionView) -> str:
    return (
        f"Stopped watching: {_summary(view)}\n"
        "The bot restarted and could not resume watching it. Nothing was sent; "
        "send it again if you still want it."
    )


def format_expired(view: InstructionView) -> str:
    text = f"Expired, nothing entered: {_summary(view)}"
    return text + "\nRemoved from BloFin." if view.route == "venue" else text


def format_released_cancel(view: InstructionView) -> str:
    return (
        f"Cancelled, nothing entered: {_summary(view)}\n"
        "The kill switch was turned on after you sent it, so it is not resumed. "
        "Send it again if you still want it."
    )


_VENUE_CANCEL_WORDS = {
    "kill_switch": "the kill switch is on",
    "kill_switch_released": "the kill switch was turned on after you sent it",
    "daily_loss_lock": "the daily loss limit is reached",
    "venue_triggers_disabled": "BloFin-held level orders were switched off",
    "venue_cancelled": "BloFin cancelled the resting order",
    "venue_failed": "BloFin could not place the order when the price touched it",
    "venue_absent": "BloFin never received the order (no answer, and none rests there)",
}


def format_venue_entered(
    view: InstructionView,
    *,
    price: Decimal | None,
    fill_ms: int | None,
    check: object = None,
) -> str:
    """The trigger fired on BloFin and the bot took the trade over. ``check`` (a
    ``venue.FillCheck``) says when the fill slipped past the planned entry or stop."""

    at = f" at {_grouped(price)}" if price is not None else ""
    timing = f", filled in {fill_ms} ms" if fill_ms is not None else ""
    head = f"✅ Entered{at} (BloFin trigger{timing})\n{_summary(view)}\n"
    outcome = getattr(check, "outcome", None)
    if outcome == "beyond_stop":
        return (
            f"⚠️ Filled{at} (BloFin trigger{timing}), beyond your stop {_price(view.stop)} "
            f"in a fast market. The bot is closing it now.\n{_summary(view)}"
        )
    if outcome == "outside_zone":
        risk_r = getattr(check, "risk_r", None)
        actual = f" Your stop is now {risk_r}R away (planned 1R)." if risk_r is not None else ""
        return (
            head + f"The fill slipped past your planned entry.{actual}\n"
            "Managed like any bot trade from here (Bot page, Journal)."
        )
    return head + "Managed like any bot trade from here (Bot page, Journal)."


def format_venue_cancelled(view: InstructionView, reason: str) -> str:
    why = _VENUE_CANCEL_WORDS.get(reason, reason.replace("_", " "))
    return f"Cancelled on BloFin: {why}. Nothing entered.\n{_summary(view)}"


def summary(view: InstructionView) -> str:
    return _summary(view)


def _summary(view: InstructionView) -> str:
    if view.kind == "now":
        entry = "now"
    elif view.trigger_direction == "rises_to":
        entry = f"rises to {_price(view.level)}"
    elif view.trigger_direction == "falls_to":
        entry = f"falls to {_price(view.level)}"
    else:
        entry = f"at {_price(view.level)}"
    where = " (on BloFin)" if view.route == "venue" else ""
    return (
        f"{view.coin} {view.side}, {entry}{where}, stop {_price(view.stop)}, "
        f"until {_clock(view.expires_at)}"
    )


def _entry_words(plan: ArmedPlan) -> str:
    if plan.trigger_direction is None:
        return f"now at market (about {_price(plan.reference.price)})"
    verb = "rises to" if plan.trigger_direction == "rises_to" else "falls to"
    return f"when price {verb} {_price(plan.entry_reference)} (now {_price(plan.reference.price)})"


def _target_lines(plan: ArmedPlan, risk_usd: Decimal | None) -> list[str]:
    lines: list[str] = []
    for index, target in enumerate(plan.targets, start=1):
        r_value = target.r_multiple.quantize(_R_QUANT)
        text = f"TP{index}: {_price(target.price)} · {r_value}R"
        if risk_usd is not None:
            text += f" = {_money(risk_usd * target.r_multiple * target.fraction, sign=True)}"
        text += f" on {_percent(target.fraction)}"
        lines.append(text)
    return lines


def _targets_source_words(plan: ArmedPlan) -> str:
    if plan.targets_source == "structure":
        kind = "resistance" if plan.instruction.side is Side.LONG else "support"
        return f"Targets: the next {kind} levels on the chart."
    if plan.targets_source == "standard":
        return "No clear level found: standard ladder (TP1 1R, TP2 2R)."
    return ""


def _condition_words(plan: ArmedPlan) -> str:
    conditions = plan.instruction.conditions
    words: list[str] = []
    if conditions.close_timeframe is not None:
        words.append(f"a {conditions.close_timeframe} candle closes {conditions.close_direction}")
    if conditions.volume_slows:
        words.append("volume slows")
    if conditions.no_spike:
        words.append("no big pump" if plan.instruction.side is Side.SHORT else "no big dump")
    words.extend(describe_all(conditions.data))
    return ", ".join(words)


def format_price(value: Decimal) -> str:
    """3180 -> 3,180; 1467.5 -> 1,467.5 (for replies that quote a price)."""

    return _grouped(value)


def _price(value: Decimal | None) -> str:
    if value is None:
        return "?"
    text = format(value.normalize(), "f")
    return text


def _grouped(value: Decimal) -> str:
    """3180 -> 3,180; 3180.40 -> 3,180.4."""

    return format(value.normalize(), ",f")


def _money(value: Decimal, *, sign: bool = False) -> str:
    prefix = "+" if sign and value > 0 else ""
    return f"{prefix}${abs(value):,.2f}"


def _percent(fraction: Decimal) -> str:
    return f"{format((fraction * 100).normalize(), 'f')}%"


def _clock(at: datetime) -> str:
    local = at.astimezone(ALERT_TIMEZONE)
    return local.strftime("%a %H:%M %Z")
