"""Intents of the sibling Telegram features, for free-form wording.

Each feature keeps its exact-command fast path (alerts in the router, watchlist/status
and strategy commands in the controller, all before the brain). The intents here are
what the brain may call when the owner words the same thing freely: ``create_alert``,
``watchlist_replace`` / ``watchlist_add`` / ``watchlist_remove``, ``status``,
``strategy_control`` / ``strategy_status``. Each is registered only when its feature
flag is on (``intents.default_registry``) and calls the feature's own typed handler.

The conversation layer's verification rule applies to every one of them: the model only
proposes, and every field it fills is checked against the owner's own words (this message,
plus the pending question's words when it continues one). A coin, price, direction,
timeframe or strategy the owner did not write is dropped or asked about, never used. A
question or a musing never executes: the bot asks "Do you want me to do it?" and only a
plain yes to that very question runs what code stored. Watchlist and strategy changes
reply with their own Undo button; alerts reply with their Cancel button and never trade.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.telegram_conversation.aliases import COIN_ALIASES
from app.telegram_conversation.registry import IntentContext, IntentOutcome
from app.telegram_trade_instructions.alert_eval import AlertParameters
from app.telegram_trade_instructions.alerts import (
    AlertArgs,
    AlertNeedsInput,
    _base_coin,
    args_from_tool,
    watch_words,
)
from app.telegram_trade_instructions.control import (
    StatusArgs,
    WatchlistAddArgs,
    WatchlistRemoveArgs,
    WatchlistReplaceArgs,
)
from app.telegram_trade_instructions.control_grammar import coin_token
from app.telegram_trade_instructions.llm_fallback import _decimal, message_numbers
from app.telegram_trade_instructions.strategy_intent import (
    FAMILY_LABEL,
    StrategyChange,
    StrategyRefusal,
    StrategyStatus,
    change_from_args,
    status_from_args,
)

_I = re.IGNORECASE
_NOT_DONE = "I haven't changed anything. If you want it, tell me as a request."
_NOT_DONE_NEGATED = "Understood, nothing changed."
_UNAVAILABLE = "That isn't available from Telegram right now."


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- gate


@dataclass(slots=True)
class Plan:
    """Verified against the owner's words. ``kept``: what a plain yes runs (code-written)."""

    kept: dict[str, Any]
    summary: str
    run: Callable[[], IntentOutcome]


@dataclass(slots=True)
class Missing:
    """Something the owner's words do not give: ask, and keep what was checked."""

    question: str
    kept: dict[str, Any]


def _done(reply: str) -> IntentOutcome:
    return IntentOutcome(kind="done", reply=reply)


def gate(
    ctx: IntentContext,
    name: str,
    model: type[Any],
    args: Any,
    verify: Callable[[Any], Plan | Missing],
) -> IntentOutcome:
    """The shared rule: negation and questions never execute; a plain yes to the bot's own
    "Do you want me to do it?" runs the args code stored (verified again, against the words
    of the question plus the yes)."""

    pending = ctx.pending if ctx.pending is not None and ctx.pending.intent == name else None
    approved = ctx.approved and pending is not None and pending.confirm
    if approved and pending is not None:
        try:
            args = model.model_validate(pending.args)
        except ValidationError:
            return _done(_NOT_DONE)
    elif ctx.refusal == "negated":
        return IntentOutcome(kind="done", reply=_NOT_DONE_NEGATED, failed=True)
    held = ctx.refusal is not None and not approved
    result = verify(args)
    if isinstance(result, Missing):
        if held:
            return IntentOutcome(kind="done", reply=_NOT_DONE, failed=True)
        return IntentOutcome(
            kind="ask", reply=result.question, pending_args=result.kept, source_text=ctx.grounding
        )
    if held:
        return IntentOutcome(
            kind="ask",
            reply=f"{result.summary}. Do you want me to do it?",
            pending_args=result.kept,
            source_text=ctx.grounding,
            confirm=True,
        )
    if ctx.plan_only:
        return IntentOutcome(kind="plan", run=result.run, summary=result.summary)
    return result.run()


def coin_in_text(coin: str, text: str) -> bool:
    """The coin is written in the owner's words, by ticker, ``$``-ticker, ``-USDT`` form or
    a spoken name ("solana")."""

    low = text.lower()
    names = {coin.lower()} | {n for n, ticker in COIN_ALIASES.items() if ticker == coin.upper()}
    return any(
        re.search(rf"(?<![\w-])\$?{re.escape(n)}(?:-?usdt(?:-?perp)?|-perp)?(?![\w-])", low)
        for n in names
    )


def _has(pattern: re.Pattern[str], text: str) -> bool:
    return pattern.search(text) is not None


def _polarity(text: str, own: re.Pattern[str], other: re.Pattern[str]) -> str:
    """``ok``: only the wanted kind of word; ``none``: neither; ``conflict``: the other or both."""

    mine, theirs = _has(own, text), _has(other, text)
    if mine and not theirs:
        return "ok"
    return "none" if not (mine or theirs) else "conflict"


# --------------------------------------------------------------------------- alerts


class AlertToolArgs(_Strict):
    """``create_alert`` (``alerts.ALERT_INTENT``); numbers are strings the owner wrote."""

    coin: str = Field(max_length=16)
    kind: Literal["price_cross", "volume_spike", "volume_dry", "level_touch"]
    price: str | None = Field(default=None, max_length=24)
    direction: Literal["above", "below", "support", "resistance", "either"] | None = None
    timeframe: Literal["1m", "5m", "1h", "2h", "4h"] | None = None
    proximity_percent: str | None = Field(default=None, max_length=12)
    volume_condition: Literal["slows", "spikes"] | None = None
    repeat: bool = False
    cooldown_minutes: int | None = Field(default=None, ge=1, le=1440)
    expiry_hours: str | None = Field(default=None, max_length=12)


_VOL = re.compile(r"(?<!\w)(?:vol|volume)(?!\w)", _I)
_LEVEL = re.compile(r"(?<!\w)(?:support|resistance|levels?|s/r|sr)(?!\w)", _I)
_SUPPORT = re.compile(r"(?<!\w)support(?!\w)", _I)
_RESISTANCE = re.compile(r"(?<!\w)resistance(?!\w)", _I)
_UP = re.compile(
    r"(?<!\w)(?:above|over|exceeds?|rises?|climbs?|pumps?|breaks?\s+(?:above|out)|higher|"
    r"goes\s+up|up\s+to)(?!\w)",
    _I,
)
_DOWN = re.compile(
    r"(?<!\w)(?:below|under|drops?|falls?|dips?|dumps?|crash\w*|lower|goes\s+down)(?!\w)", _I
)
_SPIKE = re.compile(
    r"(?<!\w)(?:spikes?|spiking|increas\w+|jumps?|surges?|picks?\s+up|rises?|explodes?)(?!\w)", _I
)
_DRY = re.compile(
    r"(?<!\w)(?:dries\s+up|drying\s+up|dry|slows?|slowing|drops?|fades?|dies\s+down|quiet)(?!\w)",
    _I,
)
_REPEAT = re.compile(
    r"(?<!\w)(?:every\s+time|each\s+time|whenever|repeatedly|on\s+repeat|again\s+and\s+again)"
    r"(?!\w)",
    _I,
)


def _timeframe_written(timeframe: str, text: str) -> bool:
    n, unit = timeframe[:-1], timeframe[-1]
    words = r"(?:h|hrs?|hours?)" if unit == "h" else r"(?:m|mins?|minutes?)"
    return re.search(rf"(?<![\w.]){n}\s*{words}(?!\w)", text, _I) is not None


_A_DAY = re.compile(r"(?<!\w)(?:a|one)\s+day(?!\w)|(?<!\w)(?:today|eod)(?!\w)")


def _expiry_backed(hours: Decimal, text: str) -> bool:
    """The expiry is hours, days or weeks the owner wrote with their unit ("6h", "2 days",
    "a week", "today")."""

    low = text.lower()

    def written(amount: Decimal, units: str) -> bool:
        number = re.escape(format(amount.normalize(), "f"))
        return re.search(rf"(?<![\w.]){number}\s*{units}(?!\w)", low) is not None

    if written(hours, r"(?:h|hrs?|hours?)"):
        return True
    if hours % 24 == 0 and (
        written(hours / 24, r"(?:d|days?)")
        or (
            hours == 24
            and re.search(r"(?<!\w)(?:a|one)\s+day(?!\w)|(?<!\w)(?:today|eod)(?!\w)", low)
        )
    ):
        return True
    return hours % 168 == 0 and (
        written(hours / 168, r"(?:w|weeks?)")
        or (hours == 168 and re.search(r"(?<!\w)(?:a|one)\s+week(?!\w)", low) is not None)
    )


def handle_create_alert(ctx: IntentContext, args: AlertToolArgs) -> IntentOutcome:
    return gate(ctx, "create_alert", AlertToolArgs, args, lambda a: _verify_alert(ctx, a))


def _verify_alert(ctx: IntentContext, args: AlertToolArgs) -> Plan | Missing:
    svc, text = ctx.services, ctx.grounding
    kept = args.model_dump(exclude_none=True, exclude_defaults=True)
    if svc.alerts is None:
        return Missing(_UNAVAILABLE, {})
    coin = _base_coin(args.coin.lower())
    if coin is None or not coin_in_text(coin, text):
        return Missing("Which coin should I watch?", {k: v for k, v in kept.items() if k != "coin"})
    numbers = message_numbers(text)
    raw: dict[str, Any] = {"coin": coin, "kind": args.kind}
    if args.kind == "price_cross":
        price = _decimal(args.price, numbers)
        if price is None:
            return Missing(
                f"At which price should I alert you for {coin}? Say the number.",
                {k: v for k, v in kept.items() if k != "price"},
            )
        raw["price"] = str(price)
        direction = args.direction
        if direction in {"support", "resistance", "either"}:
            direction = None
        if direction is not None:
            own, other = (_UP, _DOWN) if direction == "above" else (_DOWN, _UP)
            verdict = _polarity(text, own, other)
            if verdict == "conflict":
                return Missing(
                    f"Should I alert you when {coin} goes above or below that price?", kept
                )
            direction = direction if verdict == "ok" else None  # "hits": whichever side
        raw["direction"] = direction
    elif args.kind in {"volume_spike", "volume_dry"}:
        if not _has(_VOL, text):
            return Missing("Is that a volume alert? Say 'volume spikes' or 'volume dries up'.", {})
        own, other = (_SPIKE, _DRY) if args.kind == "volume_spike" else (_DRY, _SPIKE)
        if _polarity(text, own, other) == "conflict":
            return Missing(f"Should I tell you when {coin} volume spikes, or when it dries up?", {})
    else:
        if not _has(_LEVEL, text):
            return Missing("Say support, resistance, or both.", {})
        direction = args.direction if args.direction in {"support", "resistance"} else None
        if direction == "support" and not _has(_SUPPORT, text):
            direction = None
        if direction == "resistance" and not _has(_RESISTANCE, text):
            direction = None
        raw["direction"] = direction
        percent = _decimal(args.proximity_percent, numbers)
        raw["proximity_percent"] = None if percent is None else str(percent)
    if args.timeframe is not None and _timeframe_written(args.timeframe, text):
        raw["timeframe"] = args.timeframe
    if args.kind in {"price_cross", "level_touch"} and args.volume_condition is not None:
        own, other = (_DRY, _SPIKE) if args.volume_condition == "slows" else (_SPIKE, _DRY)
        if not _has(_VOL, text) or _polarity(text, own, other) != "ok":
            return Missing("Should I also wait for volume to slow down, or to spike?", {})
        raw["volume_condition"] = args.volume_condition
    if args.repeat and _has(_REPEAT, text):
        raw["repeat"] = True
        if args.cooldown_minutes is not None and Decimal(args.cooldown_minutes) in numbers:
            raw["cooldown_minutes"] = args.cooldown_minutes
    raw["repeat"] = raw.get("repeat", False)
    if args.expiry_hours is not None:
        try:
            hours = Decimal(args.expiry_hours.strip())
        except ArithmeticError:
            hours = Decimal(0)
        if hours > 0 and _expiry_backed(hours, text):
            raw["expiry_hours"] = str(hours)
    outcome = args_from_tool(raw)
    if isinstance(outcome, AlertNeedsInput):
        return Missing(outcome.detail or "I couldn't read that alert.", kept)
    params = AlertParameters.from_settings(svc.settings)
    summary = "Alert: " + watch_words(
        outcome, volume_timeframe=params.volume_timeframe, level_timeframe=params.level_timeframe
    )
    return Plan(
        kept=AlertToolArgs.model_validate(raw).model_dump(exclude_none=True, exclude_defaults=True),
        summary=summary,
        run=lambda: _run_alert(ctx, outcome),
    )


def _run_alert(ctx: IntentContext, outcome: AlertArgs) -> IntentOutcome:
    reply = ctx.services.run(
        outcome,
        update_id=ctx.update_id,
        message_id=ctx.message_id,
        text=ctx.text,
        stages=ctx.stages,
        prompt=ctx.prompt,
        claim=ctx.claim,
        refs=ctx.refs,
    )
    return IntentOutcome(kind="done", sent=True, reply=reply)


# --------------------------------------------------------------------------- watchlist

_REMOVE = re.compile(
    r"(?<!\w)(?:remove|drop|delete|ditch|unwatch|untrack|exclude|stop\s+(?:watching|tracking|"
    r"following|monitoring|scanning)|take\s+(?:\w+\s+){0,3}off|no\s+longer|get\s+rid\s+of)(?!\w)",
    _I,
)
_ADD = re.compile(
    r"(?<!\w)(?:watch|add|track|follow|include|monitor|scan|start|put|bring|look\s+at)(?!\w)", _I
)
_SWAP = re.compile(
    r"(?<!\w)(?:instead|replace|replacing|swap|swapping|switch|switching|rather\s+than|"
    r"in\s+place\s+of|change|exchange)(?!\w)",
    _I,
)
_OUT_AFTER = re.compile(r"(?:instead\s+of|rather\s+than|in\s+place\s+of)\s+(?P<rest>.+)$", _I)
_OUT_FIRST = re.compile(
    r"(?:replace|replacing|swap|swapping|switch|switching|change|exchange)\s+(?P<out>.+?)\s+"
    r"(?:for|with|to|by|into)\s+(?P<in>.+)$",
    _I,
)


def _canonical_coins(raw: list[str], text: str) -> tuple[str, ...] | None:
    """The base coins, each one written in the owner's words; None when one is not."""

    found: list[str] = []
    for item in raw:
        coin = coin_token(item, item.upper())
        if coin is None or not coin_in_text(coin, text):
            return None
        found.append(coin)
    return tuple(found)


def _mentions(coins: tuple[str, ...], text: str) -> bool:
    return all(coin_in_text(coin, text) for coin in coins)


def _swap_direction(text: str, coins_out: tuple[str, ...], coins_in: tuple[str, ...]) -> bool:
    """False when the owner's wording puts the coins the other way round."""

    after = _OUT_AFTER.search(text)
    if after is not None:
        tail, head = after.group("rest"), text[: after.start()]
        return (
            _mentions(coins_out, tail)
            and not any(coin_in_text(c, tail) for c in coins_in)
            and (not any(coin_in_text(c, head) for c in coins_out))
        )
    first = _OUT_FIRST.search(text)
    if first is not None:
        gone, wanted = first.group("out"), first.group("in")
        return (
            _mentions(coins_out, gone)
            and _mentions(coins_in, wanted)
            and not any(coin_in_text(c, gone) for c in coins_in)
            and not any(coin_in_text(c, wanted) for c in coins_out)
        )
    return True  # no pattern read: both sets are named; the Undo button covers a wrong guess


def _watchlist_reply(ctx: IntentContext, tool: str, arguments: dict[str, object]) -> IntentOutcome:
    control = ctx.services.control
    if control is None:
        return _done(_UNAVAILABLE)
    reply = control.call_tool(tool, arguments)
    ctx.services.send(reply.text, reply.keyboard)
    return IntentOutcome(kind="done", sent=True, reply=reply.text)


def handle_watchlist_add(ctx: IntentContext, args: WatchlistAddArgs) -> IntentOutcome:
    def verify(a: WatchlistAddArgs) -> Plan | Missing:
        text = ctx.grounding
        coins = _canonical_coins(a.coins, text)
        if coins is None:
            return Missing("Which coins should I start watching? Name them.", {})
        if _has(_REMOVE, text) or not _has(_ADD, text):
            return Missing(f"Do you want me to start watching {', '.join(coins)}?", {})
        kept = {"coins": list(coins)}
        return Plan(
            kept,
            f"Watch {', '.join(coins)}",
            lambda: _watchlist_reply(ctx, "watchlist_add", kept),
        )

    return gate(ctx, "watchlist_add", WatchlistAddArgs, args, verify)


def handle_watchlist_remove(ctx: IntentContext, args: WatchlistRemoveArgs) -> IntentOutcome:
    def verify(a: WatchlistRemoveArgs) -> Plan | Missing:
        text = ctx.grounding
        coins = _canonical_coins(a.coins, text)
        if coins is None:
            return Missing("Which coins should I stop watching? Name them.", {})
        if not _has(_REMOVE, text):
            return Missing(f"Do you want me to stop watching {', '.join(coins)}?", {})
        kept = {"coins": list(coins)}
        return Plan(
            kept,
            f"Stop watching {', '.join(coins)}",
            lambda: _watchlist_reply(ctx, "watchlist_remove", kept),
        )

    return gate(ctx, "watchlist_remove", WatchlistRemoveArgs, args, verify)


def handle_watchlist_replace(ctx: IntentContext, args: WatchlistReplaceArgs) -> IntentOutcome:
    def verify(a: WatchlistReplaceArgs) -> Plan | Missing:
        text = ctx.grounding
        coins_out = _canonical_coins(a.coins_out, text)
        coins_in = _canonical_coins(a.coins_in, text)
        if coins_out is None or coins_in is None:
            return Missing("Which coins should I stop watching, and which should I watch?", {})
        if not _has(_SWAP, text) and not (_has(_REMOVE, text) and _has(_ADD, text)):
            return Missing(
                f"Do you want me to swap {', '.join(coins_out)} for {', '.join(coins_in)}?", {}
            )
        if not _swap_direction(text, coins_out, coins_in):
            return Missing(
                "Which coins should I stop watching, and which should I watch instead?", {}
            )
        kept = {"coins_out": list(coins_out), "coins_in": list(coins_in)}
        return Plan(
            kept,
            f"Swap {', '.join(coins_out)} for {', '.join(coins_in)} on the watchlist",
            lambda: _watchlist_reply(ctx, "watchlist_replace", kept),
        )

    return gate(ctx, "watchlist_replace", WatchlistReplaceArgs, args, verify)


def handle_status(ctx: IntentContext, args: StatusArgs) -> IntentOutcome:
    """Read-only: a question is exactly what it answers, so no confirmation step."""

    return _watchlist_reply(ctx, "status", {"kind": args.kind})


# --------------------------------------------------------------------------- strategies


class StrategyControlArgs(_Strict):
    coin: str = Field(max_length=16)
    strategy: Literal["d_line", "nested", "sfp"] | None = None
    action: Literal["on", "off", "only", "pause", "resume"]


class StrategyStatusArgs(_Strict):
    coin: str | None = Field(default=None, max_length=16)


_FAMILY_WORDS: dict[str, re.Pattern[str]] = {
    "d_line": re.compile(r"(?<!\w)d[\s_-]?lines?(?!\w)", _I),
    "nested": re.compile(r"(?<!\w)nested(?:[\s-]continuations?)?(?!\w)", _I),
    "sfp": re.compile(r"(?<!\w)(?:sfps?|swing[\s-]failures?(?:\s+patterns?)?)(?!\w)", _I),
}
_ACTION_WORDS: dict[str, re.Pattern[str]] = {
    "pause": re.compile(r"(?<!\w)(?:pause|halt|freeze|stop\s+(?:trading|the\s+bot|all))(?!\w)", _I),
    "resume": re.compile(r"(?<!\w)(?:resume|unpause|restart|re-?enable)(?!\w)", _I),
    "off": re.compile(
        r"(?<!\w)(?:turn(?:\s+\w+){0,3}\s+off|switch(?:\s+\w+){0,3}\s+off|disable|deactivate|"
        r"stop|drop|off|no\s+more)(?!\w)",
        _I,
    ),
    "on": re.compile(
        r"(?<!\w)(?:turn(?:\s+\w+){0,3}\s+on|switch(?:\s+\w+){0,3}\s+on|enable|activate|"
        r"start)(?!\w)",
        _I,
    ),
    "only": re.compile(r"(?<!\w)(?:only|just)(?!\w)", _I),
}


def _families_written(text: str) -> set[str]:
    return {family for family, pattern in _FAMILY_WORDS.items() if _has(pattern, text)}


def handle_strategy_control(ctx: IntentContext, args: StrategyControlArgs) -> IntentOutcome:
    return gate(
        ctx, "strategy_control", StrategyControlArgs, args, lambda a: _verify_strategy(ctx, a)
    )


def _verify_strategy(ctx: IntentContext, args: StrategyControlArgs) -> Plan | Missing:
    text = ctx.grounding
    coin = coin_token(args.coin, args.coin.upper())
    if coin is None or not coin_in_text(coin, text):
        return Missing("Which coin? e.g. 'turn off Nested on HYPE' or 'pause the bot on ZEC'.", {})
    written = _families_written(text)
    strategy = args.strategy
    if strategy is not None and strategy not in written:
        return Missing(f"Which strategy on {coin}: D-line, Nested or SFP?", {"coin": coin})
    if strategy is None and len(written) == 1 and args.action in {"on", "off", "only"}:
        strategy = next(iter(written))
    if len(written) > 1 and strategy is not None:
        return Missing(f"One strategy at a time on {coin}: which one?", {"coin": coin})
    found = {name for name, pattern in _ACTION_WORDS.items() if _has(pattern, text)}
    if args.action not in found or not (len(found) == 1 or found == {"on", "only"}):
        return Missing(f"Do you want a strategy turned on or off for {coin}?", {"coin": coin})
    action = args.action
    # Same reading as the exact grammar: a named strategy turns on/off, no strategy is the bot.
    if strategy is not None and action in {"pause", "resume"}:
        action = "off" if action == "pause" else "on"
    if strategy is None and action in {"on", "off"}:
        action = "resume" if action == "on" else "pause"
    if strategy is None and action == "only":
        return Missing(f"Only which strategy on {coin}: D-line, Nested or SFP?", {"coin": coin})
    intent = change_from_args({"coin": coin, "strategy": strategy, "action": action})
    if intent is None:
        return Missing(f"Which strategy on {coin}: D-line, Nested or SFP?", {"coin": coin})
    kept: dict[str, Any] = {"coin": coin, "action": args.action}
    if strategy is not None:
        kept["strategy"] = strategy
    return Plan(
        kept,
        _strategy_summary(intent, action, strategy, coin),
        lambda: _run_strategy(ctx, intent),
    )


def _strategy_summary(
    intent: StrategyChange | StrategyRefusal, action: str, strategy: str | None, coin: str
) -> str:
    label = FAMILY_LABEL.get(strategy or "", "")
    phrases = {
        "pause": f"Pause the bot on {coin}",
        "resume": f"Resume the bot on {coin}",
        "off": f"Turn off {label} on {coin}",
        "on": f"Turn on {label} on {coin}",
        "only": f"Run only {label} on {coin}",
    }
    return phrases.get(action, f"Change strategies on {coin}")


def _run_strategy(
    ctx: IntentContext, intent: StrategyChange | StrategyRefusal | StrategyStatus
) -> IntentOutcome:
    hook = ctx.services.strategy
    if hook is None:
        return _done(_UNAVAILABLE)
    reply = hook.run_intent(intent, message=ctx.text, update_id=ctx.update_id)
    return IntentOutcome(kind="done", sent=True, reply=reply)


def handle_strategy_status(ctx: IntentContext, args: StrategyStatusArgs) -> IntentOutcome:
    """Read-only. A coin must be one the owner wrote."""

    coin: str | None = None
    if args.coin:
        coin = coin_token(args.coin, args.coin.upper())
        if coin is None or not coin_in_text(coin, ctx.grounding):
            coin = None  # the owner named none: every watched coin
    return _run_strategy(ctx, status_from_args({"coin": coin}))
