"""Open-trade intents for free-form wording: ``close_trade``, ``close_trade_at_level``,
``move_stop`` (registered only when ``TELEGRAM_TRADE_CONTROL_ENABLED`` is on).

The exact commands ("close ETH now", "move ETH stop to break-even") are read by the trade
control handler before the brain. These intents are what the brain may call when the owner
says the same thing in other words. They run the SAME typed intents, through
``telegram_trade_control.handler.run_intent``, so the owner check, the demo-account scope,
the price check and "a stop only ever tightens" are the service's own, not repeated here.

Verification against the owner's own words (the model only proposes):

- the coin is written in the current message (or in the words of the question this message
  answers), or it is the ONE coin with an open bot trade; with two or more open and none
  named, the bot asks which. The model's coin never wins over the owner's words.
- "all" closes every open trade only when the owner wrote all/everything and did not negate
  it ("not all"); the model's ``all_trades`` alone is never enough.
- a price (a level to close at, a new stop) is a number the owner wrote, not next to a
  percent sign; break-even only when the owner wrote break-even / b/e / BE / "to entry".
- a share ("half", "a third", "30%") is read from the owner's words, never from the model; the
  service sizes it (rounded down to the lot) and refuses plainly when it is too small.
- several of these in one message ("close half and move the stop to break-even") run in order
  as separate steps, each checked here first (``IntentContext.plan_only``); see the router.
- a question ("should I close ETH?"), a musing or a negation never acts: the bot asks "Do
  you want me to do it?" (a plain yes then runs what code stored) or says nothing changed.
"""

from __future__ import annotations

import re
from dataclasses import replace
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.telegram_conversation.aliases import ALL_WORDS
from app.telegram_conversation.features import Missing, Plan, coin_in_text, gate
from app.telegram_conversation.registry import IntentContext, IntentOutcome
from app.telegram_conversation.trade_refs import journal_trade
from app.telegram_conversation.wording import negates_all, order_refusal, without_percents
from app.telegram_trade_control.intents import CloseAtLevelArgs, CloseTradeArgs, MoveStopArgs
from app.telegram_trade_instructions.llm_fallback import _decimal, message_numbers
from app.telegram_trade_instructions.parser import message_coins

_I = re.IGNORECASE
_UNAVAILABLE = "Trade control isn't available from Telegram right now. Nothing changed."
_NO_READ = "I can't read your open trades right now. Nothing changed."
_NO_TRADE = "You have no open bot trade."
_SHARE_HELP = "say half, a quarter, a third or a percent like 30%"

_PARTIAL = re.compile(
    r"(?<!\w)(?:(?P<half>half)|(?P<quarter>a?\s*quarter)|(?P<third>a?\s*third)|"
    r"(?P<pct>\d{1,3}(?:\.\d+)?)\s*(?:%|percent(?!\w)|per\s*cent(?!\w)))",
    _I,
)
_PART_WORDS = re.compile(r"(?<!\w)(?:part|some|portion|piece|bit)\s+of(?!\w)", _I)
_CANCEL = re.compile(r"(?<!\w)(?:cancel|remove|clear|delete|undo)(?!\w)", _I)
_CLOSE_WORD = re.compile(r"(?<!\w)(?:clos\w*|exit)(?!\w)", _I)
# Break-even: spelled out, "b/e", an upper-case BE, or "to / at entry". A lower-case "be"
# is an everyday word ("should I be careful") and never counts.
_BREAKEVEN = re.compile(
    r"(?<!\w)(?:break[\s-]?even|b/e|(?:to|at)\s+(?:the\s+)?entry)(?!\w)|(?<![\w/])BE(?![\w/])",
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CloseTradeToolArgs(_Strict):
    coin: str | None = Field(default=None, max_length=16)
    all_trades: bool = False
    fraction: str | None = Field(default=None, max_length=8)


class CloseAtLevelToolArgs(_Strict):
    coin: str | None = Field(default=None, max_length=16)
    level: str | None = Field(default=None, max_length=24)
    cancel: bool = False


class MoveStopToolArgs(_Strict):
    coin: str | None = Field(default=None, max_length=16)
    stop: str | None = Field(default=None, max_length=24)
    breakeven: bool = False


CLOSE_HINT = (
    '{"coin":"ETH"|null,"all_trades":bool,"fraction":"0.5"|null}  (coin: the one the owner '
    "named in THIS message, null if none; all_trades true only if the owner said all or "
    "everything; fraction only if the owner named a share: half 0.5, a quarter 0.25, "
    "30% 0.3)"
)
CLOSE_AT_HINT = (
    '{"coin":"ETH"|null,"level":"price the owner wrote"|null,"cancel":bool}  (cancel true '
    "only if the owner asked to cancel the pending close-at-price)"
)
MOVE_STOP_HINT = (
    '{"coin":"ETH"|null,"stop":"price the owner wrote"|null,"breakeven":bool}  (breakeven '
    "only if the owner wrote break-even)"
)


# --------------------------------------------------------------------------- shared checks


class _All:
    """Every open bot trade (the owner said "all")."""


_ALL = _All()


def _scope(ctx: IntentContext, name: str) -> str:
    """The owner's words this request may rest on: this message, plus the words of the
    question it answers when it continues one of this very intent."""

    pending = ctx.pending
    if pending is not None and (pending.intent == name or pending.multi):
        return ctx.grounding
    return ctx.current or ctx.text


def _bot_id(ctx: IntentContext) -> str:
    return str(ctx.services.inbound.recipient.bot_id)


def _resolve_coin(
    ctx: IntentContext,
    name: str,
    model_coin: str | None,
    *,
    all_trades: bool,
    allow_all: bool,
    what: str,
) -> str | _All | Missing | IntentOutcome:
    """The coin the owner means, from their words, else the single open trade, else a
    question. An IntentOutcome means "answer now, nothing to ask"."""

    service = ctx.services.trade_control
    if service is None:
        return IntentOutcome(kind="done", reply=_UNAVAILABLE, failed=True)
    open_coins = service.open_coins()
    if open_coins is None:
        return IntentOutcome(kind="done", reply=_NO_READ, failed=True)
    text = _scope(ctx, name)
    coins = frozenset(ctx.services.coins) | frozenset(open_coins)
    wants_all = ALL_WORDS.search(text) is not None and not negates_all(text)
    pending = ctx.pending
    approved = ctx.approved and pending is not None and pending.intent == name and pending.confirm
    model = model_coin.strip().upper() if model_coin else None
    if approved:
        # A plain yes to "Do you want me to do it?": what code stored, checked again.
        if allow_all and all_trades and wants_all:
            return _ALL
        if model is not None and coin_in_text(model, text):
            return model
    named = message_coins(text, coins)
    if len(named) > 1:
        return Missing(f"Which one: {', '.join(sorted(named))}? Say one coin{what}.", {})
    if named:
        return next(iter(named))  # the owner's word, not the model's
    if allow_all and wants_all:
        return _ALL
    if not open_coins:
        return IntentOutcome(kind="done", reply=_NO_TRADE, failed=True)
    if len(open_coins) == 1 and (model is None or model == open_coins[0]):
        return open_coins[0]  # "close that": the only open trade
    return Missing(f"Which coin? You have {', '.join(open_coins)} open.", {})


def _share(text: str) -> Decimal | str | None:
    """The share of the position the owner wrote: a Decimal below 1, ``"part"`` for "some of
    it" with no size, or None when they wrote none."""

    match = _PARTIAL.search(text)
    if match is not None:
        if match.group("half"):
            return Decimal("0.5")
        if match.group("quarter"):
            return Decimal("0.25")
        if match.group("third"):
            return Decimal(1) / Decimal(3)
        percent = Decimal(match.group("pct"))
        if percent <= 0 or percent > 100:
            return "part"
        return percent / 100
    return "part" if _PART_WORDS.search(text) else None


def _price(value: str | None, text: str) -> Decimal | None:
    """A price the owner wrote (a number that is not a percent figure)."""

    return _decimal(value, message_numbers(without_percents(text)))


def _run(ctx: IntentContext, name: str, args: BaseModel) -> IntentOutcome:
    from app.telegram_trade_control.handler import run_intent

    service = ctx.services.trade_control
    if service is None:
        return IntentOutcome(kind="done", reply=_UNAVAILABLE, failed=True)
    # The update id is the request's source key: a replayed update records each step once
    # (the steps of one message are different audit event types).
    reply = run_intent(service, name, args, source_key=f"telegram:{_bot_id(ctx)}:{ctx.update_id}")
    refs = tuple(journal_trade(identity) for identity in getattr(reply, "trade_ids", ()))
    return IntentOutcome(kind="done", reply=reply.text, failed=not reply.ok, refs=refs)


def _gate(ctx: IntentContext, name: str, model: type[BaseModel], args: Any, verify: Any) -> Any:
    """``features.gate`` with one addition: ``verify`` may return a finished IntentOutcome
    (nothing open, cannot read), which is sent as is instead of asking a question."""

    early: list[IntentOutcome] = []

    def checked(a: Any) -> Plan | Missing:
        result = verify(a)
        if isinstance(result, IntentOutcome):
            early.append(result)
            return Missing("", {})
        return result  # type: ignore[no-any-return]

    # "close ETH, not all of them" is an order about ETH, not a refusal (as for cancel).
    ctx = replace(ctx, refusal=order_refusal(ctx.current or ctx.text, ignore_not_all=True))
    outcome = gate(ctx, name, model, args, checked)
    return early[0] if early else outcome


# --------------------------------------------------------------------------- handlers


def handle_close_trade(ctx: IntentContext, args: CloseTradeToolArgs) -> IntentOutcome:
    return _gate(ctx, "close_trade", CloseTradeToolArgs, args, lambda a: _verify_close(ctx, a))


def _verify_close(ctx: IntentContext, args: CloseTradeToolArgs) -> Plan | Missing | IntentOutcome:
    coin = _resolve_coin(
        ctx,
        "close_trade",
        args.coin,
        all_trades=args.all_trades,
        allow_all=True,
        what=", or close all",
    )
    if isinstance(coin, (Missing, IntentOutcome)):
        return coin
    text = _scope(ctx, "close_trade")
    share = _share(text)
    label = "every open trade" if isinstance(coin, _All) else coin
    kept_coin: dict[str, Any] = {} if isinstance(coin, _All) else {"coin": coin}
    if share == "part":
        return Missing(f"How much of {label}? Close all of it, or {_SHARE_HELP}.", kept_coin)
    fraction = Decimal(1)
    if isinstance(share, Decimal):
        fraction = share
    elif args.fraction is not None:
        # The model thinks part of it; the owner wrote no share: ask, never close whole.
        wrote = _decimal(args.fraction, {Decimal(1)})
        if wrote is None:
            return Missing(
                f"Close all of {label}, or part of it? If part, {_SHARE_HELP}.", kept_coin
            )
    if isinstance(coin, _All):
        if fraction != 1:
            return Missing(
                "A share applies to one trade at a time. Which coin do you want part of?", {}
            )
        kept: dict[str, Any] = {"all_trades": True}
        built = CloseTradeArgs(all_trades=True, fraction=Decimal(1))
        summary = "Close every open bot trade now"
    else:
        kept = {"coin": coin}
        if fraction != 1:
            kept["fraction"] = format(fraction, "f")
        built = CloseTradeArgs(coin=coin, fraction=fraction)
        summary = (
            f"Close {coin} now" if fraction == 1 else f"Close {_share_words(fraction)} of {coin}"
        )
    return Plan(kept, summary, lambda: _run(ctx, "close_trade", built))


def _share_words(fraction: Decimal) -> str:
    if fraction == Decimal("0.5"):
        return "half"
    if fraction == Decimal("0.25"):
        return "a quarter"
    if abs(fraction * 3 - 1) < Decimal("0.000001"):
        return "a third"
    return f"{format((fraction * 100).quantize(Decimal('0.1')).normalize(), 'f')}%"


def handle_close_trade_at_level(ctx: IntentContext, args: CloseAtLevelToolArgs) -> IntentOutcome:
    return _gate(
        ctx,
        "close_trade_at_level",
        CloseAtLevelToolArgs,
        args,
        lambda a: _verify_close_at(ctx, a),
    )


def _verify_close_at(
    ctx: IntentContext, args: CloseAtLevelToolArgs
) -> Plan | Missing | IntentOutcome:
    name = "close_trade_at_level"
    coin = _resolve_coin(ctx, name, args.coin, all_trades=False, allow_all=False, what="")
    if isinstance(coin, (Missing, IntentOutcome)):
        return coin
    assert isinstance(coin, str)
    text = _scope(ctx, name)
    cancelling = _CANCEL.search(text) is not None and _CLOSE_WORD.search(text) is not None
    if cancelling:
        built = CloseAtLevelArgs(coin=coin)
        return Plan(
            {"coin": coin, "cancel": True},
            f"Cancel the pending close of {coin} at a price",
            lambda: _run(ctx, name, built),
        )
    level = _price(args.level, text)
    if level is None:
        return Missing(f"At what price should I close {coin}?", {"coin": coin})
    built = CloseAtLevelArgs(coin=coin, level=level)
    return Plan(
        {"coin": coin, "level": format(level.normalize(), "f")},
        f"Close {coin} when the price reaches {format(level.normalize(), 'f')}",
        lambda: _run(ctx, name, built),
    )


def handle_move_stop(ctx: IntentContext, args: MoveStopToolArgs) -> IntentOutcome:
    return _gate(ctx, "move_stop", MoveStopToolArgs, args, lambda a: _verify_stop(ctx, a))


def _verify_stop(ctx: IntentContext, args: MoveStopToolArgs) -> Plan | Missing | IntentOutcome:
    name = "move_stop"
    coin = _resolve_coin(ctx, name, args.coin, all_trades=False, allow_all=False, what="")
    if isinstance(coin, (Missing, IntentOutcome)):
        return coin
    assert isinstance(coin, str)
    text = _scope(ctx, name)
    breakeven = _BREAKEVEN.search(text) is not None
    price = _price(args.stop, text)
    if breakeven and price is not None:
        return Missing(f"Move the {coin} stop to break-even, or to {format(price, 'f')}?", {})
    if breakeven:
        built = MoveStopArgs(coin=coin, breakeven=True)
        return Plan(
            {"coin": coin, "breakeven": True},
            f"Move the {coin} stop to break-even",
            lambda: _run(ctx, name, built),
        )
    if price is None:
        return Missing(
            f"Where should the {coin} stop go? Give a price, or say break-even.", {"coin": coin}
        )
    built = MoveStopArgs(coin=coin, stop=price)
    return Plan(
        {"coin": coin, "stop": format(price.normalize(), "f")},
        f"Move the {coin} stop to {format(price.normalize(), 'f')}",
        lambda: _run(ctx, name, built),
    )


__all__ = [
    "CLOSE_AT_HINT",
    "CLOSE_HINT",
    "MOVE_STOP_HINT",
    "CloseAtLevelToolArgs",
    "CloseTradeToolArgs",
    "MoveStopToolArgs",
    "handle_close_trade",
    "handle_close_trade_at_level",
    "handle_move_stop",
]
