"""Deterministic fast-path grammar for Telegram trade instructions (no LLM).

Claims a message only when it names one side (long/buy or short/sell), a coin
on the bot's list and at least one number, or is exactly ``list``, ``cancel
<coin>`` or ``cancel all``. Questions (a trailing ``?``) and everything else go
to the agent unchanged. A claimed message either parses into an exact
instruction or returns ``NeedsInput`` naming the missing piece; it never
guesses a price.

Examples::

    long ETH now sl 3120
    short BTC 98500 sl 99200
    long ETH @3180 sl 3120 tp 3260 3340
    when BTC hits 98.5k short sl 99,200 if vol slows exp 4h
    long sol @180 sl 172 on 5m close above risk 0.5R
    long ETH @3180 sl 3120 if funding is negative and OI rising 1% over 1h
    list | cancel ETH | cancel all

Exchange-data phrases (funding, OI, long/short ratio, CVD) are read by
``market_conditions.extract``; see that module for the few phrasings it knows.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

from app.telegram_trade_instructions.contracts import (
    CANDLE_TIMEFRAMES,
    CancelCommand,
    Conditions,
    EntryKind,
    ExpirySpec,
    ListCommand,
    NeedsInput,
    NotAnInstruction,
    ParseOutcome,
    RiskKind,
    RiskSpec,
    Side,
    TradeInstruction,
)
from app.telegram_trade_instructions.market_conditions import extract as extract_market_conditions
from app.telegram_trade_instructions.market_conditions import protect_phrases

MAX_TEXT_LENGTH = 300
MAX_TARGETS = 3

_SIDES = {"long": Side.LONG, "buy": Side.LONG, "short": Side.SHORT, "sell": Side.SHORT}
# The bot's coins (watchlist defaults and the market watcher's symbols). Callers
# pass the configured list (``TELEGRAM_TRADE_COINS``); this is the fallback.
DEFAULT_COINS: frozenset[str] = frozenset({"BTC", "ETH", "SOL", "ZEC", "TAO", "HYPE"})
_COIN_SUFFIXES = ("usdt-perp", "usdtperp", "-usdt", "/usdt", "usdt", "-perp", "perp", ".p")
_NOW_WORDS = frozenset({"now", "market", "mkt"})
_LEVEL_WORDS = frozenset({"@", "at", "hits", "hit", "reaches", "reach", "touches", "touch", "to"})
_STOP_WORDS = frozenset({"sl", "stop", "stoploss", "stop-loss", "s/l", "invalidation"})
_TARGET_WORDS = frozenset({"tp", "tps", "target", "targets", "tp1", "tp2", "tp3"})
_FILLER = frozenset(
    {
        "when",
        "if",
        "then",
        "and",
        "but",
        "only",
        "please",
        "a",
        "an",
        "the",
        "entry",
        "enter",
        "go",
        "open",
        "position",
        "with",
        "of",
        "on",
        "price",
        "it",
        "in",
        "loss",
        "profit",
        "take",
        "usdt",
        "perp",
        "my",
    }
)
_KEYWORDS = (
    frozenset(_SIDES)
    | _NOW_WORDS
    | _LEVEL_WORDS
    | _STOP_WORDS
    | _TARGET_WORDS
    | _FILLER
    | frozenset({"risk", "exp", "expires", "expiry", "valid", "for", "cancel", "list", "all"})
)

_NUMBER = re.compile(r"^\$?(\d+(?:\.\d+)?)(k)?\$?$")
# A ticker: 2-12 letters/digits with at least one letter (``1000pepe`` too).
_COIN = re.compile(r"^(?=[a-z0-9]*[a-z])[a-z0-9]{2,12}$")
_DURATION = re.compile(r"^(\d{1,3})(m|min|mins|h|hr|hrs|d)$")

# Clauses removed before the word walk. Order matters: longer phrases first.
_RAW = re.compile(r"\b(?:instant|limit|raw|no\s+guards?)\b")
_VOLUME = re.compile(
    r"\b(?:if\s+|when\s+|only\s+if\s+)?(?:the\s+)?(?:vol|volume)\s+(?:slows?|slowing|"
    r"drops?|dries\s+up|fades?)(?:\s+down)?\b"
)
_SPIKE = re.compile(
    r"\b(?:if\s+|and\s+|only\s+if\s+)?no\s+(?:huge\s+|big\s+)?(?:pump|dump|spike)"
    r"(?:\s*(?:/|or)?\s*(?:huge\s+|big\s+)?(?:pump|dump|spike))?\b"
)
_CLOSE = re.compile(
    r"\b(?:on\s+(?:a\s+)?)?(?:(\d{1,2}[mh])\s+)?(?:candle\s+)?close[sd]?\s+(above|below)\b"
)
_RISK = re.compile(
    r"(?<!\w)(?:risk\s+(?P<r1>\d+(?:\.\d+)?)\s*r|(?P<r2>\d+(?:\.\d+)?)\s*r\s+risk|"
    r"risk\s+\$\s*(?P<u1>\d+(?:\.\d+)?)|risk\s+(?P<u2>\d+(?:\.\d+)?)\s*(?:\$|usd|usdt|dollars?)|"
    r"\$\s*(?P<u3>\d+(?:\.\d+)?)\s+risk)(?!\w)"
)
_EXPIRY = re.compile(
    r"\b(?:exp|expires?|expiry|valid|for)\s+(?:in\s+|for\s+)?(?P<value>eod|today|"
    r"\d{1,3}\s*(?:m|min|mins|h|hr|hrs|d))\b"
)


def claims(text: str, coins: frozenset[str] = DEFAULT_COINS) -> bool:
    """True only for an exact command or a side + known coin + number message."""

    if text.strip().endswith("?"):
        return False
    words = [
        word.lstrip("/") if i == 0 else word for i, word in enumerate(_normalize(text).split())
    ]
    if not words:
        return False
    if words == ["list"]:
        return True
    if words[0] == "cancel" and 2 <= len(words) <= 3:
        return _cancel_target(words[1:], coins) is not None
    sides = {_SIDES[word] for word in words if word in _SIDES}
    return (
        len(sides) == 1
        and any(_coin(word, coins) is not None for word in words)
        and any(_number(word) is not None for word in words)
    )


PriceOf = Callable[[str], Decimal | None]


def message_sides(text: str) -> set[Side]:
    """The sides the message names (``long``/``buy``, ``short``/``sell``)."""

    return {_SIDES[word] for word in _normalize(text).split() if word in _SIDES}


def message_coins(text: str, coins: frozenset[str] = DEFAULT_COINS) -> set[str]:
    """The listed coins the message names (``btc``, ``BTCUSDT``, ``btc-perp``)."""

    found = {_coin(word, coins) for word in _normalize(text).split()}
    return {coin for coin in found if coin is not None}


def parse(
    text: str, coins: frozenset[str] = DEFAULT_COINS, price_of: PriceOf | None = None
) -> ParseOutcome:
    """``price_of(coin)``: a cached current price, used only to read ``98,500`` vs a list."""

    if not claims(text, coins):
        return NotAnInstruction()
    if len(text) > MAX_TEXT_LENGTH:
        return NeedsInput("unreadable", "That message is too long for an instruction.")
    price = None
    if price_of is not None:
        coin = next(
            (c for c in (_coin(w, coins) for w in _normalize(text).split()) if c is not None),
            None,
        )
        price = None if coin is None else price_of(coin)
    normalized = _normalize(text, price=price)
    words = normalized.split()
    head = words[0].lstrip("/")
    if head == "list":
        return ListCommand()
    if head == "cancel":
        return _parse_cancel(words[1:], coins)
    return _parse_trade(normalized, coins)


_GROUPED = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,])")


def normalized(text: str) -> str:
    """The text as the grammar reads it (lower case, data phrases folded)."""

    return _normalize(text)


def _normalize(text: str, *, price: Decimal | None = None) -> str:
    lowered = _GROUPED.sub(lambda m: _grouped(m.group(0), price), text.strip().lower())
    lowered = protect_phrases(lowered)
    lowered = lowered.replace("@", " @ ")
    lowered = re.sub(r"[,;:=]|(?<!s)/(?!usdt)", " ", lowered)
    return " ".join(lowered.split())


def _grouped(token: str, price: Decimal | None) -> str:
    """``98,500`` is a thousands separator or a list (``185,190,195``).

    With a current price, the reading that lands within half to twice the price
    wins (a list when every part does). Without one: two groups are a thousands
    separator, three or more are a list. A wrong reading is still bounded by the
    distance checks in validation.
    """

    joined = token.replace(",", "")
    parts = token.split(",")
    if price is not None and price > 0:

        def near(value: str) -> bool:
            return price / 2 <= Decimal(value) <= price * 2

        if near(joined):
            return joined
        if all(near(part) for part in parts):
            return " ".join(parts)
    if len(parts) == 2:
        return joined
    return " ".join(parts)


_CANCEL_SCOPES: dict[str, Literal["alerts", "trades"]] = {
    "alert": "alerts",
    "alerts": "alerts",
    "trade": "trades",
    "trades": "trades",
}


def _cancel_target(rest: list[str], coins: frozenset[str]) -> CancelCommand | None:
    """``cancel ETH``, ``cancel all``, ``cancel [all] alerts|trades``, ``cancel ETH alert``."""

    scope: Literal["all", "alerts", "trades"] = "all"
    if len(rest) == 2 and rest[1] in _CANCEL_SCOPES:
        scope = _CANCEL_SCOPES[rest[1]]
        rest = rest[:1]
    elif len(rest) == 1 and rest[0] in _CANCEL_SCOPES:
        return CancelCommand(coin=None, scope=_CANCEL_SCOPES[rest[0]])
    if len(rest) != 1:
        return None
    if rest[0] == "all":
        return CancelCommand(coin=None, scope=scope)
    coin = _coin(rest[0], coins)
    return None if coin is None else CancelCommand(coin=coin, scope=scope)


def _parse_cancel(rest: list[str], coins: frozenset[str]) -> ParseOutcome:
    command = _cancel_target(rest, coins)
    if command is None:
        return NeedsInput("coin", "Say 'cancel ETH' or 'cancel all'.")
    return command


def _parse_trade(text: str, coins: frozenset[str]) -> ParseOutcome:
    market = extract_market_conditions(text)
    if isinstance(market, str):
        return NeedsInput("conditions", market)
    data, text = market
    conditions, text = _conditions(text)
    conditions = replace(conditions, data=data)
    risk, text = _risk(text)
    if isinstance(risk, NeedsInput):
        return risk
    expiry, text = _expiry(text)
    if isinstance(expiry, NeedsInput):
        return expiry
    walked = _walk(text.split(), coins)
    if isinstance(walked, NeedsInput):
        return walked
    side, coin, now, level, stop, targets = walked
    if side is None:
        return NeedsInput("side", "Say long or short.")
    if coin is None:
        return NeedsInput("coin", "Which coin? For example: long ETH now sl 3120.")
    if now and level is not None:
        return NeedsInput("entry", "Give either 'now' or an entry price, not both.")
    if not now and level is None:
        return NeedsInput("entry", "Say 'now' or give the entry price.")
    if stop is None:
        return NeedsInput("stop", "A stop is required. Add 'sl <price>'.")
    if conditions.close_timeframe == "invalid":
        return NeedsInput("conditions", "Candle closes work on 1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h.")
    if conditions.raw and conditions.any:
        return NeedsInput("conditions", "'instant' means no conditions; drop one of them.")
    if now and conditions.raw:
        return NeedsInput("entry", "'instant' needs an entry price; 'now' is already instant.")
    if now and conditions.candle_any:
        return NeedsInput("entry", "Candle conditions need an entry price, not 'now'.")
    if len(targets) > MAX_TARGETS:
        return NeedsInput("targets", f"At most {MAX_TARGETS} take-profit prices.")
    return TradeInstruction(
        side=side,
        coin=coin,
        kind=EntryKind.NOW if now else EntryKind.LEVEL,
        stop=stop,
        level=level,
        targets=tuple(targets),
        risk=risk,
        expiry=expiry,
        conditions=conditions,
    )


_Walked = tuple[Side | None, str | None, bool, Decimal | None, Decimal | None, list[Decimal]]


def _walk(words: list[str], coins: frozenset[str]) -> _Walked | NeedsInput:
    side: Side | None = None
    coin: str | None = None
    now = False
    level: Decimal | None = None
    stop: Decimal | None = None
    targets: list[Decimal] = []
    mode = "level"  # what a bare number means at this point
    for word in words:
        number = _number(word)
        if word in _SIDES:
            if side is not None and _SIDES[word] is not side:
                return NeedsInput("side", "The message says both long and short.")
            side = _SIDES[word]
            mode = "level"
        elif word in _NOW_WORDS:
            now = True
        elif word in _LEVEL_WORDS:
            mode = "level"
        elif word in _STOP_WORDS:
            mode = "stop"
        elif word in _TARGET_WORDS:
            mode = "target"
        elif number is not None:
            if mode == "stop":
                if stop is not None:
                    return NeedsInput("stop", "Give one stop price.")
                stop = number
                mode = "done"
            elif mode == "target":
                targets.append(number)
            elif mode == "level" and level is None:
                level = number
                mode = "done"
            else:
                return NeedsInput("unreadable", f"I couldn't place the number {word}.")
        elif word in _FILLER:
            continue
        elif coin is None and (parsed := _coin(word, coins)) is not None:
            coin = parsed
        else:
            return NeedsInput("unreadable", f"I didn't understand '{word[:20]}'.")
    return side, coin, now, level, stop, targets


def _number(word: str) -> Decimal | None:
    match = _NUMBER.match(word)
    if match is None:
        return None
    try:
        value = Decimal(match.group(1))
    except InvalidOperation:
        return None
    if match.group(2):
        value *= 1000
    return value if value.is_finite() and value > 0 else None


def _coin(word: str, coins: frozenset[str]) -> str | None:
    """``btc``, ``BTCUSDT``, ``btc-usdt``, ``btc/usdt``, ``btc-perp`` -> ``BTC`` if listed."""

    base = word
    for suffix in _COIN_SUFFIXES:
        if base.endswith(suffix) and len(base) > len(suffix):
            base = base[: -len(suffix)]
            break
    if _COIN.match(base) is None or base in _KEYWORDS:
        return None
    upper = base.upper()
    return upper if upper in coins else None


def _conditions(text: str) -> tuple[Conditions, str]:
    raw = bool(_RAW.search(text))
    text = _RAW.sub(" ", text)
    volume = bool(_VOLUME.search(text))
    text = _VOLUME.sub(" ", text)
    spike = bool(_SPIKE.search(text))
    text = _SPIKE.sub(" ", text)
    timeframe: str | None = None
    direction: str | None = None
    close = _CLOSE.search(text)
    if close is not None:
        timeframe = close.group(1) or "1m"
        direction = close.group(2)
        text = _CLOSE.sub(" ", text, count=1)
    if timeframe is not None and timeframe not in CANDLE_TIMEFRAMES:
        timeframe = "invalid"
    return (
        Conditions(
            volume_slows=volume,
            no_spike=spike,
            close_timeframe=timeframe,
            close_direction=direction,
            raw=raw,
        ),
        text,
    )


def _risk(text: str) -> tuple[RiskSpec | NeedsInput, str]:
    match = _RISK.search(text)
    if match is None:
        return RiskSpec(), text
    rest = _RISK.sub(" ", text, count=1)
    r_value = match.group("r1") or match.group("r2")
    usd_value = match.group("u1") or match.group("u2") or match.group("u3")
    if r_value is not None:
        value = Decimal(r_value)
        if not 0 < value <= 1:
            return NeedsInput("risk", "Risk can be at most 1R (your normal risk)."), rest
        if value == 1:
            return RiskSpec(), rest
        return RiskSpec(kind=RiskKind.R_FRACTION, value=value), rest
    assert usd_value is not None
    value = Decimal(usd_value)
    if value <= 0:
        return NeedsInput("risk", "Risk in dollars must be above zero."), rest
    return RiskSpec(kind=RiskKind.USD, value=value), rest


def _expiry(text: str) -> tuple[ExpirySpec | NeedsInput, str]:
    match = _EXPIRY.search(text)
    if match is None:
        return ExpirySpec(), text
    rest = _EXPIRY.sub(" ", text, count=1)
    raw = match.group("value").replace(" ", "")
    if raw in {"eod", "today"}:
        return ExpirySpec(), rest
    duration = _DURATION.match(raw)
    if duration is None:
        return NeedsInput("expiry", "Expiry looks like 'exp 4h', 'exp 30m' or 'exp eod'."), rest
    amount = int(duration.group(1))
    unit = duration.group(2)[0]
    delta = {
        "m": timedelta(minutes=amount),
        "h": timedelta(hours=amount),
        "d": timedelta(days=amount),
    }[unit]
    if delta <= timedelta(0):
        return NeedsInput("expiry", "Expiry must be in the future."), rest
    return ExpirySpec(end_of_day=False, duration=delta), rest
