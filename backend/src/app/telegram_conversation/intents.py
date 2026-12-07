"""Today's intents: a trade instruction, list, cancel.

``handle_trade`` is where "the brain never invents a price" is enforced. The brain
only proposes; this code accepts a field only when the owner's own words back it:

- coin and side must be written in the owner's text (spoken names count),
- "now" needs a now-word; a level needs a price the owner wrote,
- a stop is a price the owner wrote, a percent the owner wrote (resolved here from
  the current price) or "structure" (the last swing low or high, from the bot's own
  chart code, quoted back in the reply). No stop at all is a question, never a default.

The result is a typed ``TradeInstruction`` run through the unchanged validators,
risk claim and executor (``ConversationServices.run``).
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.telegram_conversation.aliases import ALL_WORDS, NOW_WORDS
from app.telegram_conversation.registry import (
    IntentContext,
    IntentOutcome,
    IntentRegistry,
    IntentSpec,
)
from app.telegram_trade_instructions.contracts import (
    CancelCommand,
    Conditions,
    EntryKind,
    ExpirySpec,
    ListCommand,
    Side,
    TradeInstruction,
)
from app.telegram_trade_instructions.llm_fallback import _decimal, _risk, message_numbers
from app.telegram_trade_instructions.messages import format_price
from app.telegram_trade_instructions.parser import message_coins, message_sides

# The owner agreeing to a number the bot offered ("yes", "the first one", "use the swing").
_APPROVAL = re.compile(
    r"(?<!\w)(?:yes|yep|yeah|ok|okay|sure|fine|go|do\s+it|go\s+ahead|first|second|"
    r"that\s+one|that|swing|structure|percent|use\s+it)(?!\w)",
    re.IGNORECASE,
)
_HALF_RISK = re.compile(r"(?<!\w)half\s+(?:the\s+)?(?:normal\s+)?risk(?!\w)", re.IGNORECASE)
_DEFAULT_PERCENT = Decimal("1.5")
_MAX_PERCENT = Decimal("50")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StopSpec(_Strict):
    """``price``: a price the owner wrote. ``percent``: a percent the owner wrote
    (distance from the entry). ``structure``: "under the low" (the last swing)."""

    kind: Literal["price", "percent", "structure"]
    value: str | None = Field(default=None, max_length=24)


class TradeArgs(_Strict):
    side: Literal["long", "short"] | None = None
    coin: str | None = Field(default=None, max_length=12)
    entry: Literal["now", "level"] | None = None
    level: str | None = Field(default=None, max_length=24)
    stop: StopSpec | None = None
    targets: list[str] = Field(default_factory=list, max_length=3)
    risk_r: str | None = Field(default=None, max_length=12)
    risk_usd: str | None = Field(default=None, max_length=12)
    expiry_minutes: int | None = Field(default=None, ge=1, le=10080)
    volume_slows: bool = False
    no_spike: bool = False
    close_timeframe: Literal["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h"] | None = None
    close_direction: Literal["above", "below"] | None = None
    instant: bool = False


class CancelArgs(_Strict):
    coin: str | None = Field(default=None, max_length=12)


class ListArgs(_Strict):
    pass


def _round_like(value: Decimal, like: Decimal) -> Decimal:
    exponent = like.as_tuple().exponent
    places = 2 if not isinstance(exponent, int) or exponent >= 0 else min(-exponent, 8)
    return value.quantize(Decimal(1).scaleb(-max(places, 2)))


def _ask(question: str, args: dict[str, object], ctx: IntentContext) -> IntentOutcome:
    return IntentOutcome(kind="ask", reply=question, pending_args=args, source_text=ctx.grounding)


def handle_trade(ctx: IntentContext, args: TradeArgs) -> IntentOutcome:
    svc = ctx.services
    text = ctx.grounding
    coins = svc.coins
    partial: dict[str, object] = args.model_dump(exclude_none=True, exclude_defaults=True)

    named = message_coins(text, coins)
    coin = args.coin.strip().upper() if args.coin else None
    if coin is None and len(named) == 1:
        coin = next(iter(named))
    if coin is None or coin not in coins or coin not in named:
        return _ask(f"Which coin? I trade {', '.join(sorted(coins))}.", partial, ctx)
    partial["coin"] = coin

    sides = message_sides(text)
    side = Side(args.side) if args.side else (next(iter(sides)) if len(sides) == 1 else None)
    if side is None or sides != {side}:
        return _ask(f"Long or short {coin}?", partial, ctx)
    partial["side"] = side.value

    numbers = message_numbers(text)
    if ctx.pending is not None and _APPROVAL.search(ctx.text):
        for offered in ctx.pending.args.get("_offered", []):
            try:
                numbers.add(Decimal(str(offered)).normalize())
            except ArithmeticError:
                continue

    if _HALF_RISK.search(text):
        numbers.add(Decimal("0.5"))  # "half risk" is the owner's own 0.5R

    entry = args.entry
    if entry is None:
        entry = "now" if NOW_WORDS.search(text) and args.level is None else None
    if entry is None:
        return _ask(f"{coin} {side.value}: enter now, or at what price?", partial, ctx)
    level: Decimal | None = None
    if entry == "now":
        if NOW_WORDS.search(text) is None or args.level is not None:
            return _ask(f"{coin} {side.value}: enter now, or at what price?", partial, ctx)
        kind = EntryKind.NOW
    else:
        level = _decimal(args.level, numbers)
        if level is None:
            return _ask(f"At what price should I enter {coin} {side.value}?", partial, ctx)
        kind = EntryKind.LEVEL
    partial["entry"] = entry
    if level is not None:
        partial["level"] = str(level)
    entry_words = "now" if level is None else f"at {format_price(level)}"

    base = level if level is not None else svc.reference_price(coin)
    stop, note, question = _resolve_stop(
        args, ctx, coin=coin, side=side, base=base, numbers=numbers, entry_words=entry_words
    )
    if stop is None:
        assert question is not None
        keep = {k: v for k, v in partial.items() if k != "stop"}
        keep["_offered"] = question[1]
        return _ask(question[0], keep, ctx)

    targets: list[Decimal] = []
    for raw in args.targets:
        target = _decimal(raw, numbers)
        if target is None:
            return _ask(
                "I couldn't match the take-profit prices to your words. Which prices?",
                {k: v for k, v in partial.items() if k != "targets"},
                ctx,
            )
        targets.append(target)
    risk = _risk(args, numbers)  # type: ignore[arg-type]
    if risk is None:
        return _ask(
            "How much should I risk? For example half risk, 0.5R, or $50.",
            {k: v for k, v in partial.items() if k not in ("risk_r", "risk_usd")},
            ctx,
        )
    if (args.close_timeframe is None) != (args.close_direction is None):
        return _ask("Which candle close should I wait for, and above or below?", partial, ctx)
    conditions = Conditions(
        volume_slows=args.volume_slows,
        no_spike=args.no_spike,
        close_timeframe=args.close_timeframe,
        close_direction=args.close_direction,
        raw=args.instant,
    )
    if kind is EntryKind.NOW and (conditions.any or conditions.raw):
        return _ask(
            f"Conditions need a price level. At what price should I enter {coin} {side.value}?",
            {k: v for k, v in partial.items() if k != "entry"},
            ctx,
        )
    minutes = args.expiry_minutes
    instruction = TradeInstruction(
        side=side,
        coin=coin,
        kind=kind,
        stop=stop,
        level=level,
        targets=tuple(targets),
        risk=risk,
        expiry=(
            ExpirySpec()
            if minutes is None
            else ExpirySpec(end_of_day=False, duration=timedelta(minutes=minutes))
        ),
        conditions=conditions,
    )
    reply = svc.run(
        instruction,
        update_id=ctx.update_id,
        message_id=ctx.message_id,
        text=ctx.text,
        stages=ctx.stages,
        prompt=ctx.prompt,
        note=note,
    )
    return IntentOutcome(kind="done", sent=True, reply=reply)


def _resolve_stop(
    args: TradeArgs,
    ctx: IntentContext,
    *,
    coin: str,
    side: Side,
    base: Decimal | None,
    numbers: set[Decimal],
    entry_words: str,
) -> tuple[Decimal | None, str | None, tuple[str, list[str]] | None]:
    """(stop, note shown in the reply, None) or (None, None, (question, offered numbers))."""

    spec = args.stop
    is_long = side is Side.LONG
    if spec is not None and spec.kind == "price":
        price = _decimal(spec.value, numbers)
        if price is not None:
            return price, None, None
    elif spec is not None and spec.kind == "percent":
        percent = _decimal(spec.value, numbers)
        if percent is not None and 0 < percent <= _MAX_PERCENT and base is not None:
            factor = (Decimal(100) - percent) if is_long else (Decimal(100) + percent)
            price = _round_like(base * factor / 100, base)
            where = "below" if is_long else "above"
            subject = "the entry" if "at" in entry_words else f"{coin} now"
            note = f"Stop at {format_price(price)} ({percent.normalize():f}% {where} {subject})."
            return price, note, None
        if percent is not None and base is None:
            return (
                None,
                None,
                (f"I can't read the {coin} price right now. Give the stop as a price.", []),
            )
    elif spec is not None and spec.kind == "structure":
        swing = None
        if base is not None:
            swing = ctx.services.structure_stop(coin, is_long=is_long, price=base)
        if swing is not None:
            what = "low" if is_long else "high"
            where = "below" if is_long else "above"
            note = f"Stop at {format_price(swing)}, {where} the last swing {what}."
            return swing, note, None
        return (
            None,
            None,
            (
                f"I couldn't find a clear swing level for {coin}. "
                "Give the stop as a price or a percent.",
                [],
            ),
        )
    return None, None, _stop_question(ctx, coin=coin, side=side, base=base, entry_words=entry_words)


def _stop_question(
    ctx: IntentContext, *, coin: str, side: Side, base: Decimal | None, entry_words: str
) -> tuple[str, list[str]]:
    is_long = side is Side.LONG
    where = "below" if is_long else "above"
    head = f"{coin.upper()} {side.value} {entry_words}, where should the stop go?"
    if base is None:
        return f"{head} Give a price, or a percent like 1.5% {where}.", []
    pct_price = _round_like(
        base
        * ((Decimal(100) - _DEFAULT_PERCENT) if is_long else (Decimal(100) + _DEFAULT_PERCENT))
        / 100,
        base,
    )
    offered = [str(_DEFAULT_PERCENT), str(pct_price)]
    text = f"{head} E.g. {format_price(pct_price)} ({_DEFAULT_PERCENT}% {where})"
    swing = ctx.services.structure_stop(coin, is_long=is_long, price=base)
    if swing is not None:
        what = "low" if is_long else "high"
        text += f" or {where} the last swing {what} at {format_price(swing)}"
        offered.append(str(swing))
    return text, offered


def handle_cancel(ctx: IntentContext, args: CancelArgs) -> IntentOutcome:
    svc = ctx.services
    coins = svc.coins
    views = svc.open_views()
    armed_coins = sorted({view.coin for view in views})
    coin = args.coin.strip().upper() if args.coin else None
    named = message_coins(ctx.grounding, coins)
    if coin is not None and coin not in coins:
        return IntentOutcome(kind="done", reply=f"I don't trade {coin}.")
    if coin is None:
        if ALL_WORDS.search(ctx.text):
            target = CancelCommand(coin=None)
        elif len(named) == 1:
            target = CancelCommand(coin=next(iter(named)))
        elif len(armed_coins) == 1:
            target = CancelCommand(coin=armed_coins[0])  # "cancel that": the only one open
        elif not armed_coins:
            return IntentOutcome(kind="done", reply="Nothing to cancel.")
        else:
            return _ask(
                f"Which one: {', '.join(armed_coins)}? Or say cancel all.",
                {},
                ctx,
            )
    else:
        # A coin the brain read from context ("that") must be open, or be named by the owner.
        if coin not in named and coin not in armed_coins:
            return IntentOutcome(kind="done", reply=f"I have no open {coin} instruction.")
        target = CancelCommand(coin=coin)
    reply = svc.run(
        target,
        update_id=ctx.update_id,
        message_id=ctx.message_id,
        text=ctx.text,
        stages=ctx.stages,
        prompt=ctx.prompt,
    )
    return IntentOutcome(kind="done", sent=True, reply=reply)


def handle_list(ctx: IntentContext, args: ListArgs) -> IntentOutcome:
    reply = ctx.services.run(
        ListCommand(),
        update_id=ctx.update_id,
        message_id=ctx.message_id,
        text=ctx.text,
        stages=ctx.stages,
        prompt=ctx.prompt,
    )
    return IntentOutcome(kind="done", sent=True, reply=reply)


def default_registry() -> IntentRegistry:
    registry = IntentRegistry()
    registry.register(
        IntentSpec(
            name="trade",
            description=(
                "Arm one trade on the demo account: now at market, or when price reaches "
                "a level, optionally with conditions. A stop is required."
            ),
            args_model=TradeArgs,
            handler=handle_trade,
            args_hint=(
                '{"side":"long|short","coin":"ETH","entry":"now|level","level":"price if level",'
                '"stop":{"kind":"price|percent|structure","value":"number the owner wrote; '
                'null for structure"} or null if the owner gave none,"targets":["prices"],'
                '"risk_r":"0.5"|null,"risk_usd":"50"|null,"expiry_minutes":int|null,'
                '"volume_slows":bool,"no_spike":bool,"close_timeframe":"5m"|null,'
                '"close_direction":"above|below"|null,"instant":bool}. Omit fields you do '
                "not know."
            ),
        )
    )
    registry.register(
        IntentSpec(
            name="list",
            description="Show the armed trade instructions.",
            args_model=ListArgs,
            handler=handle_list,
            args_hint="{}",
        )
    )
    registry.register(
        IntentSpec(
            name="cancel",
            description=(
                "Cancel armed instructions that have not triggered: one coin, or all. "
                "Use it for 'cancel that / drop it / forget the ETH one'."
            ),
            args_model=CancelArgs,
            handler=handle_cancel,
            args_hint='{"coin":"ETH"|null}  (null means all, only if the owner said all)',
        )
    )
    return registry
