"""Today's intents: a trade instruction, list, cancel.

``handle_trade`` is where "the brain never invents a price" is enforced. The brain
only proposes; this code accepts a field only when the owner's own words back it:

- coin and side must be written in the owner's text (spoken names count),
- "now" needs a now-word; a level needs a price the owner wrote,
- a stop is a price the owner wrote (a number NOT next to a percent sign), a percent the
  owner wrote WITH "%" or "percent" next to it (resolved here from the current price,
  rounded to the tick toward the entry) or "structure" (the owner wrote swing, low, high,
  structure, support or resistance; the last swing from the bot's own chart code, one
  tick beyond it, quoted back in the reply). No stop at all is a question, never a default.
- the half-risk 0.5 is usable for the risk field only, never for a price or a stop.
- a question ("should I...?"), a musing ("maybe", "thinking about") or a negation
  ("not now", "don't") never places anything; at most the bot asks "Do you want me to
  place it?" and a plain yes then counts.
- offered numbers (the bot's own suggestions) are written by code and count only when the
  owner's next message is a plain yes to that very question.

The result is a typed ``TradeInstruction`` run through the unchanged validators,
risk claim and executor (``ConversationServices.run``).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.telegram_conversation.aliases import ALL_WORDS, NOW_WORDS
from app.telegram_conversation.registry import (
    ConversationFeatures,
    IntentContext,
    IntentOutcome,
    IntentRegistry,
    IntentSpec,
)
from app.telegram_conversation.wording import (
    ABANDON,
    HALF_RISK,
    STRUCTURE_WORDS,
    negates_all,
    order_refusal,
    percent_numbers,
    without_percents,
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
from app.telegram_trade_instructions.market_conditions import (
    MAX_CONDITIONS,
    LlmMarketCondition,
    MarketCondition,
    condition_from_llm,
)
from app.telegram_trade_instructions.messages import format_price
from app.telegram_trade_instructions.parser import message_coins, message_sides, normalized

_DEFAULT_PERCENT = Decimal("1.5")
_MAX_PERCENT = Decimal("50")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StopSpec(_Strict):
    """``price``: a price the owner wrote. ``percent``: a percent the owner wrote
    (distance from the entry). ``structure``: "under the low" (the last swing)."""

    kind: Literal["price", "percent", "structure"]
    value: str | None = Field(default=None, max_length=24)


class DataConditionArgs(_Strict):
    """One exchange-data condition (funding, open interest, long/short ratio, CVD) on a
    trade. Checked field by field against the owner's words by the conditions module's own
    validator (``market_conditions.condition_from_llm``), never taken as written."""

    kind: Literal["funding", "open_interest_change", "long_short_ratio", "cvd", "liquidations"]
    comparator: Literal["below", "above", "rising", "falling"]
    threshold: str | None = Field(default=None, max_length=12)
    window_minutes: int | None = Field(default=None, ge=5, le=720)
    candles: int | None = Field(default=None, ge=1, le=50)
    timeframe: Literal["1m", "5m", "15m", "1h"] | None = None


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
    data_conditions: list[DataConditionArgs] = Field(default_factory=list, max_length=4)


class CancelArgs(_Strict):
    coin: str | None = Field(default=None, max_length=12)


class ListArgs(_Strict):
    pass


class AbandonArgs(_Strict):
    pass


def _round_like(value: Decimal, like: Decimal) -> Decimal:
    exponent = like.as_tuple().exponent
    places = 2 if not isinstance(exponent, int) or exponent >= 0 else min(-exponent, 8)
    return value.quantize(Decimal(1).scaleb(-max(places, 2)))


def _to_tick(value: Decimal, tick: Decimal | None, *, like: Decimal, up: bool) -> Decimal:
    """``value`` on the coin's tick grid, rounded up or down (``up``); with no tick known,
    two or more decimals like the reference price."""

    if tick is None or tick <= 0:
        return _round_like(value, like)
    return (value / tick).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR) * tick


def _ask(question: str, args: dict[str, object], ctx: IntentContext) -> IntentOutcome:
    return IntentOutcome(kind="ask", reply=question, pending_args=args, source_text=ctx.grounding)


_NOT_PLACED_NEGATED = (
    "Understood, I haven't placed anything. Tell me the order when you want it, "
    "for example 'long ETH @1480 sl 1460'."
)
_NOT_PLACED_QUESTION = (
    "I haven't placed anything. If you want it, tell me as an order, "
    "for example 'long ETH now sl 1467'."
)


def _offer_tokens(pending: object) -> tuple[set[Decimal], set[Decimal], bool]:
    """(offered prices, offered percents, swing offered) from the bot's own last question."""

    prices: set[Decimal] = set()
    percents: set[Decimal] = set()
    swing = False
    for raw in getattr(pending, "offered", ()):
        kind, _, value = str(raw).partition(":")
        if kind == "swing":
            swing = True
            continue
        try:
            number = Decimal(value).normalize()
        except ArithmeticError:
            continue
        (percents if kind == "pct" else prices).add(number)
    return prices, percents, swing


def handle_trade(ctx: IntentContext, args: TradeArgs) -> IntentOutcome:
    svc = ctx.services
    pending = ctx.pending if ctx.pending is not None and ctx.pending.intent == "trade" else None
    approved = ctx.approved and pending is not None
    if approved and pending is not None and pending.confirm:
        # "Do you want me to place it?" answered yes: run what CODE stored, not the model's echo.
        try:
            args = TradeArgs.model_validate(pending.args)
        except ValidationError:
            return IntentOutcome(kind="done", reply=_NOT_PLACED_QUESTION)
    refusal = None if approved else ctx.refusal
    if refusal == "negated":
        return IntentOutcome(kind="done", reply=_NOT_PLACED_NEGATED)
    hold_back = refusal is not None  # a question or a musing: at most ask to place it

    def ask(question: str, kept: dict[str, object], offered: tuple[str, ...] = ()) -> IntentOutcome:
        if hold_back:
            return IntentOutcome(kind="done", reply=_NOT_PLACED_QUESTION)
        return IntentOutcome(
            kind="ask",
            reply=question,
            pending_args=kept,
            source_text=ctx.grounding,
            offered=offered,
        )

    text = ctx.grounding
    coins = svc.coins
    partial: dict[str, object] = args.model_dump(exclude_none=True, exclude_defaults=True)

    named = message_coins(text, coins)
    coin = args.coin.strip().upper() if args.coin else None
    if coin is None and len(named) == 1:
        coin = next(iter(named))
    if coin is None or coin not in coins or coin not in named:
        return ask(f"Which coin? I trade {', '.join(sorted(coins))}.", partial)
    partial["coin"] = coin

    sides = message_sides(text)
    side = Side(args.side) if args.side else (next(iter(sides)) if len(sides) == 1 else None)
    if side is None or sides != {side}:
        return ask(f"Long or short {coin}?", partial)
    partial["side"] = side.value

    # Prices and stops come from numbers NOT next to a percent sign; percents from the ones
    # that are; the half-risk 0.5 belongs to the risk field alone.
    prices = message_numbers(without_percents(text))
    percents = percent_numbers(text)
    risk_numbers = message_numbers(text)
    if HALF_RISK.search(text):
        risk_numbers.add(Decimal("0.5"))
    offered_prices: set[Decimal] = set()
    offered_percents: set[Decimal] = set()
    offered_swing = False
    if approved:
        offered_prices, offered_percents, offered_swing = _offer_tokens(pending)

    entry = args.entry
    if entry is None:
        entry = "now" if NOW_WORDS.search(text) and args.level is None else None
    if entry is None:
        return ask(f"{coin} {side.value}: enter now, or at what price?", partial)
    level: Decimal | None = None
    if entry == "now":
        if NOW_WORDS.search(text) is None or args.level is not None:
            return ask(f"{coin} {side.value}: enter now, or at what price?", partial)
        kind = EntryKind.NOW
    else:
        level = _decimal(args.level, prices)
        if level is None:
            return ask(f"At what price should I enter {coin} {side.value}?", partial)
        kind = EntryKind.LEVEL
    partial["entry"] = entry
    if level is not None:
        partial["level"] = str(level)
    entry_words = "now" if level is None else f"at {format_price(level)}"

    base = level if level is not None else svc.reference_price(coin)
    stop, note, question = _resolve_stop(
        args,
        ctx,
        coin=coin,
        side=side,
        base=base,
        entry_words=entry_words,
        prices=prices | offered_prices,
        percents=percents | offered_percents,
        structure_ok=STRUCTURE_WORDS.search(text) is not None or offered_swing,
    )
    if stop is None:
        assert question is not None
        keep = {k: v for k, v in partial.items() if k != "stop"}
        return ask(question[0], keep, question[1])

    targets: list[Decimal] = []
    for raw in args.targets:
        target = _decimal(raw, prices)
        if target is None:
            return ask(
                "I couldn't match the take-profit prices to your words. Which prices?",
                {k: v for k, v in partial.items() if k != "targets"},
            )
        targets.append(target)
    risk = _risk(args, risk_numbers)  # type: ignore[arg-type]
    if risk is None:
        return ask(
            "How much should I risk? For example half risk, 0.5R, or $50.",
            {k: v for k, v in partial.items() if k not in ("risk_r", "risk_usd")},
        )
    if (args.close_timeframe is None) != (args.close_direction is None):
        return ask("Which candle close should I wait for, and above or below?", partial)
    data: list[MarketCondition] = []
    if args.data_conditions:
        if not svc.settings.telegram_market_conditions_enabled:
            return IntentOutcome(
                kind="done",
                reply="Exchange-data conditions (funding, open interest, long/short ratio, "
                "CVD) aren't switched on. Nothing placed.",
            )
        words, written = normalized(text), message_numbers(text)
        for item in args.data_conditions:
            built = condition_from_llm(
                LlmMarketCondition.model_validate(
                    {
                        "kind": item.kind,
                        "comparator": item.comparator,
                        "threshold": item.threshold,
                        "window_minutes": item.window_minutes,
                        "candles": item.candles,
                        "timeframe": item.timeframe,
                    }
                ),
                message=words,
                numbers=written,
            )
            if isinstance(built, str):
                return ask(built, {k: v for k, v in partial.items() if k != "data_conditions"})
            data.append(built)
        if len({c.kind for c in data}) != len(data):
            return ask(
                "Give each exchange-data condition once.",
                {k: v for k, v in partial.items() if k != "data_conditions"},
            )
        if len(data) > MAX_CONDITIONS:
            return ask(f"At most {MAX_CONDITIONS} exchange-data conditions.", partial)
    conditions = Conditions(
        volume_slows=args.volume_slows,
        no_spike=args.no_spike,
        close_timeframe=args.close_timeframe,
        close_direction=args.close_direction,
        raw=args.instant,
        data=tuple(data),
    )
    if conditions.raw and conditions.any:
        return ask("'Instant' means no conditions. Drop one of them.", partial)
    if kind is EntryKind.NOW and (conditions.candle_any or conditions.raw):
        return ask(
            f"Conditions need a price level. At what price should I enter {coin} {side.value}?",
            {k: v for k, v in partial.items() if k != "entry"},
        )
    if hold_back:
        # Everything checks out against the owner's words, but the message was a question:
        # keep what code verified and ask; only a plain yes to THIS question places it.
        # Store the RESOLVED stop shown in the question; "yes" places exactly that.
        summary = f"{coin} {side.value} {entry_words}, stop {format_price(stop)}"
        return IntentOutcome(
            kind="ask",
            reply=f"{summary}. Do you want me to place it?",
            pending_args={**partial, "stop": {"kind": "price", "value": str(stop)}},
            source_text=ctx.grounding,
            offered=(f"price:{stop}",),
            confirm=True,
        )
    if approved and pending is not None and pending.confirm and base is not None:
        wrong_side = stop >= base if side is Side.LONG else stop <= base
        if wrong_side:
            question = _stop_question(ctx, coin=coin, side=side, base=base, entry_words=entry_words)
            return ask(
                f"The price moved: a stop at {format_price(stop)} no longer works for "
                f"{coin} {side.value} {entry_words}. {question[0]}",
                {k: v for k, v in partial.items() if k != "stop"},
                question[1],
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
        claim=ctx.claim,
        refs=ctx.refs,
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
    entry_words: str,
    prices: set[Decimal],
    percents: set[Decimal],
    structure_ok: bool,
) -> tuple[Decimal | None, str | None, tuple[str, tuple[str, ...]] | None]:
    """(stop, note shown in the reply, None) or (None, None, (question, offered tokens))."""

    spec = args.stop
    is_long = side is Side.LONG
    svc = ctx.services
    if spec is not None and spec.kind == "price":
        price = _decimal(spec.value, prices)
        if price is not None:
            return price, None, None
    elif spec is not None and spec.kind == "percent":
        percent = _decimal(spec.value, percents)
        if percent is not None and 0 < percent <= _MAX_PERCENT and base is not None:
            factor = (Decimal(100) - percent) if is_long else (Decimal(100) + percent)
            # Toward the entry (up for a long, down for a short): never wider than asked.
            price = _to_tick(base * factor / 100, svc.tick_size(coin), like=base, up=is_long)
            where = "below" if is_long else "above"
            subject = "the entry" if "at" in entry_words else f"{coin} now"
            note = f"Stop at {format_price(price)} ({percent.normalize():f}% {where} {subject})."
            return price, note, None
        if percent is not None and base is None:
            return (
                None,
                None,
                (f"I can't read the {coin} price right now. Give the stop as a price.", ()),
            )
    elif spec is not None and spec.kind == "structure" and structure_ok:
        swing = None
        if base is not None:
            swing = svc.structure_stop(coin, is_long=is_long, price=base)
        if swing is not None:
            tick = svc.tick_size(coin)
            stop = swing - tick if (tick and is_long) else swing + tick if tick else swing
            what = "low" if is_long else "high"
            where = "below" if is_long else "above"
            beyond = "one tick " if tick else ""
            note = (
                f"Stop at {format_price(stop)}, {beyond}{where} the last swing {what} "
                f"at {format_price(swing)}."
            )
            return stop, note, None
        return (
            None,
            None,
            (
                f"I couldn't find a clear swing level for {coin}. "
                "Give the stop as a price or a percent.",
                (),
            ),
        )
    return None, None, _stop_question(ctx, coin=coin, side=side, base=base, entry_words=entry_words)


def _stop_question(
    ctx: IntentContext, *, coin: str, side: Side, base: Decimal | None, entry_words: str
) -> tuple[str, tuple[str, ...]]:
    is_long = side is Side.LONG
    where = "below" if is_long else "above"
    head = f"{coin.upper()} {side.value} {entry_words}, where should the stop go?"
    if base is None:
        return f"{head} Give a price, or a percent like 1.5% {where}.", ()
    pct_price = _to_tick(
        base
        * ((Decimal(100) - _DEFAULT_PERCENT) if is_long else (Decimal(100) + _DEFAULT_PERCENT))
        / 100,
        ctx.services.tick_size(coin),
        like=base,
        up=is_long,
    )
    offered = [f"pct:{_DEFAULT_PERCENT}", f"price:{pct_price}"]
    text = f"{head} E.g. {format_price(pct_price)} ({_DEFAULT_PERCENT}% {where})"
    swing = ctx.services.structure_stop(coin, is_long=is_long, price=base)
    if swing is not None:
        what = "low" if is_long else "high"
        text += f" or {where} the last swing {what} at {format_price(swing)}"
        offered += ["swing", f"price:{swing}"]
    return text, tuple(offered)


_NOTHING_CANCELLED = "Nothing cancelled. To cancel, say 'cancel ETH' or 'cancel all'."


def handle_abandon(ctx: IntentContext, args: AbandonArgs) -> IntentOutcome:
    """ "Forget it" / "never mind": drop the question in progress and nothing else."""

    if ctx.pending is None:
        return IntentOutcome(
            kind="done", reply="Nothing was pending. Your armed instructions are unchanged."
        )
    return IntentOutcome(
        kind="done", reply="Okay, dropped it. Nothing placed and nothing cancelled."
    )


def handle_cancel(ctx: IntentContext, args: CancelArgs) -> IntentOutcome:
    svc = ctx.services
    coins = svc.coins
    current = ctx.current or ctx.text
    if ABANDON.search(current):
        return handle_abandon(ctx, AbandonArgs())
    refusal = order_refusal(current, ignore_not_all=True)
    if refusal is not None and not ctx.approved:
        return IntentOutcome(kind="done", reply=_NOTHING_CANCELLED)
    views = svc.open_views()
    armed_coins = sorted({view.coin for view in views})
    # Coins come from THIS message only; the owner's own words beat the model's coin.
    named = message_coins(current, coins)
    wants_all = ALL_WORDS.search(current) is not None and not negates_all(current)
    model_coin = args.coin.strip().upper() if args.coin else None
    if model_coin is not None and model_coin not in coins:
        return IntentOutcome(kind="done", reply=f"I don't trade {model_coin}.")
    if len(named) > 1:
        names = ", ".join(sorted(named))
        return _ask(f"Which one: {names}? Say one coin, or cancel all.", {}, ctx)
    if named:
        coin = next(iter(named))  # the model's coin is used only when it is the named one
        if coin not in armed_coins:
            return IntentOutcome(kind="done", reply=f"I have no open {coin} instruction.")
        target = CancelCommand(coin=coin)
    elif wants_all:
        target = CancelCommand(coin=None)
    elif ctx.pending is not None and ctx.pending.intent == "trade":
        # "cancel that" while a question is open: the thing just discussed is that question.
        return handle_abandon(ctx, AbandonArgs())
    elif not armed_coins:
        return IntentOutcome(kind="done", reply="Nothing to cancel.")
    elif len(armed_coins) == 1 and (model_coin is None or model_coin == armed_coins[0]):
        target = CancelCommand(coin=armed_coins[0])  # "cancel that": the only one open
    else:
        return _ask(f"Which one: {', '.join(armed_coins)}? Or say cancel all.", {}, ctx)
    reply = svc.run(
        target,
        update_id=ctx.update_id,
        message_id=ctx.message_id,
        text=ctx.text,
        stages=ctx.stages,
        prompt=ctx.prompt,
        claim=ctx.claim,
        refs=ctx.refs,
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
        claim=ctx.claim,
        refs=ctx.refs,
    )
    return IntentOutcome(kind="done", sent=True, reply=reply)


_TRADE_HINT = (
    '{"side":"long|short","coin":"ETH","entry":"now|level","level":"price if level",'
    '"stop":{"kind":"price|percent|structure","value":"number the owner wrote; '
    'null for structure"} or null if the owner gave none,"targets":["prices"],'
    '"risk_r":"0.5"|null,"risk_usd":"50"|null,"expiry_minutes":int|null,'
    '"volume_slows":bool,"no_spike":bool,"close_timeframe":"5m"|null,'
    '"close_direction":"above|below"|null,"instant":bool%s}. Omit fields you do not know.'
)
_DATA_HINT = (
    ',"data_conditions":[{"kind":"funding|open_interest_change|long_short_ratio|cvd",'
    '"comparator":"below|above|rising|falling","threshold":"number the owner wrote, with its '
    'minus sign"|null,"window_minutes":int|null,"candles":int|null,'
    '"timeframe":"1m|5m|15m|1h"|null}] (only when the owner asked for an exchange-data '
    "condition; never for liquidations)"
)


def default_registry(features: ConversationFeatures | None = None) -> IntentRegistry:
    """The trade intents, plus each sibling feature's intents whose flag is on."""

    features = features or ConversationFeatures()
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
            args_hint=_TRADE_HINT % (_DATA_HINT if features.market_conditions else ""),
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
            name="abandon",
            description=(
                "Drop the question in progress only ('forget it', 'never mind', 'scrap that'). "
                "It places nothing and cancels nothing."
            ),
            args_model=AbandonArgs,
            handler=handle_abandon,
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
            args_hint='{"coin":"ETH"|null}  (the coin the owner named in THIS message; null only '
            "for all, and only if the owner said all)",
        )
    )
    _register_feature_intents(registry, features)
    _register_position_intents(registry, features)
    return registry


def _register_feature_intents(registry: IntentRegistry, features: ConversationFeatures) -> None:
    """Sibling features' intents, each only when its own flag is on (``features``)."""

    from app.telegram_conversation import features as f
    from app.telegram_trade_instructions import control

    if features.alerts:
        registry.register(
            IntentSpec(
                name="create_alert",
                description=(
                    "Tell the owner once on Telegram when a coin's price reaches a level, "
                    "its volume spikes or dries up, or it reaches support or resistance. "
                    "Never trades. Not for 'buy/sell when' (that is trade) and not for "
                    "questions."
                ),
                args_model=f.AlertToolArgs,
                handler=f.handle_create_alert,
                args_hint=(
                    '{"coin":"SOL","kind":"price_cross|volume_spike|volume_dry|level_touch",'
                    '"price":"number the owner wrote (price_cross only)"|null,'
                    '"direction":"above|below (price_cross) or support|resistance|either '
                    '(level_touch)"|null,"timeframe":"1m|5m|1h|2h|4h"|null,'
                    '"proximity_percent":"within N%"|null,"volume_condition":"slows|spikes"|null,'
                    '"repeat":bool,"cooldown_minutes":int|null,"expiry_hours":"6"|null}. '
                    "Only what the owner wrote; leave the rest null."
                ),
            )
        )
    if features.watchlist:
        coins = '"coins":["SOL","LINK"]'
        registry.register(
            IntentSpec(
                name="watchlist_replace",
                description="Watch other coins instead of some watched ones, at once (Undo).",
                args_model=control.WatchlistReplaceArgs,
                handler=f.handle_watchlist_replace,
                args_hint='{"coins_out":["TAO"],"coins_in":["SOL"]}  (coins the owner named)',
            )
        )
        registry.register(
            IntentSpec(
                name="watchlist_add",
                description="Start watching coins, when a watchlist slot is free (Undo).",
                args_model=control.WatchlistAddArgs,
                handler=f.handle_watchlist_add,
                args_hint="{" + coins + "}  (coins the owner named)",
            )
        )
        registry.register(
            IntentSpec(
                name="watchlist_remove",
                description=("Stop watching coins; open trades on them keep being managed (Undo)."),
                args_model=control.WatchlistRemoveArgs,
                handler=f.handle_watchlist_remove,
                args_hint="{" + coins + "}  (coins the owner named)",
            )
        )
    if features.status or features.watchlist:
        registry.register(
            IntentSpec(
                name="status",
                description=(
                    "Read-only report: open positions, today's P&L and budget, everything, "
                    "or the watched coins."
                ),
                args_model=control.StatusArgs,
                handler=f.handle_status,
                args_hint='{"kind":"open|pnl|status|watching"}',
            )
        )
    if features.strategy:
        registry.register(
            IntentSpec(
                name="strategy_control",
                description=(
                    "Switch the bot's strategies on or off for one coin, at once (Undo). "
                    "Not for risk numbers, timeframes or long/short."
                ),
                args_model=f.StrategyControlArgs,
                handler=f.handle_strategy_control,
                args_hint=(
                    '{"coin":"HYPE","strategy":"d_line|nested|sfp"|null,'
                    '"action":"on|off|only|pause|resume"}  (pause or resume with no strategy '
                    "means the whole bot on that coin)"
                ),
            )
        )
        registry.register(
            IntentSpec(
                name="strategy_status",
                description="Which strategies run per coin (one coin, or every watched coin).",
                args_model=f.StrategyStatusArgs,
                handler=f.handle_strategy_status,
                args_hint='{"coin":"ETH"|null}',
            )
        )


def _register_position_intents(registry: IntentRegistry, features: ConversationFeatures) -> None:
    """Close and move-stop on an open bot trade, only when ``TELEGRAM_TRADE_CONTROL_ENABLED``
    is on. Each handler checks every field against the owner's words (``position_intents``)
    and runs the trade-control service's own typed intent."""

    if not features.trade_control:
        return
    from app.telegram_conversation import position_intents as p

    registry.register(
        IntentSpec(
            name="close_trade",
            description=(
                "Close an open bot trade at market now, one coin or all of them, or a share of "
                "one coin ('close half of ETH', 'take 30% off SOL'). Only for an order "
                "('close ETH', 'get me out of SOL'), never for a question or a thought. "
                "Not for a trade that is only armed (that is cancel)."
            ),
            args_model=p.CloseTradeToolArgs,
            handler=p.handle_close_trade,
            plannable=True,
            args_hint=p.CLOSE_HINT,
        )
    )
    registry.register(
        IntentSpec(
            name="close_trade_at_level",
            description=(
                "Close an open bot trade when its price reaches a level the owner named, or "
                "cancel that pending close."
            ),
            args_model=p.CloseAtLevelToolArgs,
            handler=p.handle_close_trade_at_level,
            plannable=True,
            args_hint=p.CLOSE_AT_HINT,
        )
    )
    registry.register(
        IntentSpec(
            name="move_stop",
            description=(
                "Move an open bot trade's stop to a price the owner wrote or to break-even; "
                "the bot only ever tightens a stop."
            ),
            args_model=p.MoveStopToolArgs,
            handler=p.handle_move_stop,
            plannable=True,
            args_hint=p.MOVE_STOP_HINT,
        )
    )
