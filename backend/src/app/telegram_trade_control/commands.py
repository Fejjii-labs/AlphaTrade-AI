"""The few exact trade-control commands read without a model (fast path).

Natural phrasing is the LLM-first brain's job (``claude/tg-conversation``): it returns
the same typed intents. Here only short, unambiguous commands are read, anchored at
both ends, so chat ("should I close ETH?", "closing thoughts on ETH") is never claimed:

    close ETH | close ETH now | close all | close all trades
    close half ETH | close 50% of ETH
    close ETH at 3250 | cancel close ETH
    move ETH stop to 3120 | ETH stop 3120 | move ETH stop to BE | ETH stop to break-even

A coin is a ticker in capitals (``ETH``), a pair (``ethusdt``), or a common lower-case
coin name (``eth``); everything else is a word ("close one", "move stop to be"). With no
coin ("close it", "move stop to be") the answer is a question, "Which coin?", never a
guess. The same capitals rule is the any-coin rule of the trade instructions.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, ValidationError

from app.telegram_trade_control.intents import (
    CloseAtLevelArgs,
    CloseTradeArgs,
    MoveStopArgs,
    WhichCoinArgs,
)

_COIN = r"(?P<coin>[a-z0-9]{2,12}(?:-?usdt|/usdt)?)"
_PRICE = r"(?P<price>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?k?)"
_NOW = r"(?:\s+(?:now|immediately|at\s+market|market))?"
_BE = r"(?P<be>be|b/e|break-?even|breakeven|entry)"
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("close_all", rf"^close\s+(?:all|everything)(?:\s+(?:trades|positions))?{_NOW}$"),
        (
            "close_part",
            rf"^close\s+(?P<part>half|\d{{1,2}}(?:\.\d+)?\s*%)\s+(?:of\s+)?(?:my\s+)?{_COIN}"
            rf"(?:\s+(?:trade|position))?{_NOW}$",
        ),
        ("cancel_close_at", rf"^cancel\s+close\s+(?:at\s+)?(?:on\s+)?{_COIN}$"),
        (
            "close_at",
            rf"^close\s+(?:my\s+)?{_COIN}(?:\s+(?:trade|position))?\s+(?:at|@)\s*{_PRICE}$",
        ),
        ("close", rf"^close\s+(?:my\s+)?{_COIN}(?:\s+(?:trade|position))?{_NOW}$"),
        (
            "stop",
            rf"^(?:move\s+)?(?:the\s+)?{_COIN}\s+(?:stop|sl)\s+(?:to\s+)?(?:{_BE}|{_PRICE})$",
        ),
        (
            "stop",
            rf"^move\s+(?:the\s+)?(?:stop|sl)\s+(?:on\s+)?{_COIN}\s+to\s+(?:{_BE}|{_PRICE})$",
        ),
        # No coin given: answered with a question (never a guess).
        (
            "need_coin_close",
            r"^close(?:\s+(?:it|that|this|one|half|now|the\s+(?:trade|position)"
            r"|my\s+(?:trade|position)|trade|position|\d{1,2}(?:\.\d+)?\s*%"
            r"|half\s+(?:of\s+)?(?:it|that|this|the\s+(?:trade|position))))?"
            r"(?:\s+(?:now|immediately|at\s+market|market))?$",
        ),
        ("need_coin_close_at", rf"^close\s+(?:it\s+|that\s+|this\s+)?(?:at|@)\s*{_PRICE}$"),
        (
            "need_coin_stop",
            rf"^(?:move|set|put|slide|bring)\s+(?:the\s+|my\s+)?(?:stop|sl)(?:\s+loss)?"
            rf"\s+(?:to|at)\s+(?:{_BE}|{_PRICE})$",
        ),
        (
            "need_coin_stop",
            rf"^(?:move|set|put|slide|bring)\s+(?:it|that|this)\s+(?:to|at)\s+(?:{_BE}|{_PRICE})$",
        ),
        (
            "need_coin_stop",
            rf"^(?:stop|sl)(?:\s+loss)?\s+(?:to\s+|at\s+)?(?:{_BE}|{_PRICE})$",
        ),
    )
)
# Words that look like a coin in these shapes but are not one, in any case ("close ONE").
_NOT_COINS = frozenset(
    {
        "it", "the", "my", "all", "out", "up", "this", "that", "trade", "stop", "move", "set",
        "put", "now", "half", "one", "long", "short", "position", "sl", "tp", "be", "to", "at",
        "on", "of", "and", "everything", "market", "immediately", "trades", "positions", "loss",
        "slide", "bring", "cancel", "close", "entry", "breakeven", "b/e", "break-even",
    }
)  # fmt: skip
# Lower-case words that count as a coin (the any-coin rule of the trade instructions,
# ``TELEGRAM_TRADE_LOWERCASE_COINS``): any other ticker needs capitals or a pair suffix.
LOWERCASE_COINS = frozenset(
    {
        "btc", "eth", "sol", "xrp", "bnb", "doge", "ada", "link", "avax", "dot", "ltc", "zec",
        "tao", "hype", "sui", "apt", "arb", "op", "pepe", "trx", "atom", "near", "uni", "aave",
        "inj", "ton", "shib", "bch", "etc", "fil", "wif", "bonk",
    }
)  # fmt: skip
_PRICE_WORD = re.compile(r"^\d+(?:\.\d+)?k$")  # 98k is a price
_PAIR = re.compile(r"^[a-z0-9]{2,12}(?:-?usdt|/usdt)$")


def _is_coin(token: str) -> bool:
    """Capitals (``ETH``), a pair (``ethusdt``), a digit-bearing ticker (``1000pepe``), or
    a common lower-case coin name; never an everyday word ("one", "now", "move")."""

    lower = token.lower()
    if lower in _NOT_COINS or not any(ch.isalpha() for ch in lower) or _PRICE_WORD.match(lower):
        return False
    if _PAIR.match(lower):
        return True
    return token == token.upper() or lower in LOWERCASE_COINS or any(ch.isdigit() for ch in lower)


def read_command(text: str) -> tuple[str, BaseModel] | None:
    """``(intent name, typed arguments)`` for an exact command, else None (not ours)."""

    cased = " ".join(text.strip().rstrip(".!").split())
    if not cased or "?" in cased:
        return None
    for name, pattern in _PATTERNS:
        match = pattern.match(cased)
        if match is None:
            continue
        # The coin keeps its case (capitals are evidence); every other word is lower case.
        groups = {
            key: (value if key == "coin" or value is None else value.lower())
            for key, value in match.groupdict().items()
        }
        coin = groups.get("coin")
        if coin is not None and not _is_coin(coin):
            continue  # a word, not a coin: another shape may read it (no coin given)
        try:
            return _build(name, groups)
        except (ValidationError, InvalidOperation, ValueError):
            return None
    return None


def _build(name: str, groups: dict[str, str | None]) -> tuple[str, BaseModel] | None:
    coin = groups.get("coin")
    if name == "close_all":
        return "close_trade", CloseTradeArgs(all_trades=True, fraction=Decimal(1))
    if name == "close":
        return "close_trade", CloseTradeArgs(coin=coin, fraction=Decimal(1))
    if name.startswith("need_coin_"):
        return "which_coin", WhichCoinArgs(action=name.removeprefix("need_coin_"))
    if name == "close_part":
        part = str(groups["part"]).replace(" ", "")
        fraction = Decimal("0.5") if part == "half" else Decimal(part.rstrip("%")) / 100
        if not 0 < fraction <= 1:
            return None
        return "close_trade", CloseTradeArgs(coin=coin, fraction=fraction)
    if name == "cancel_close_at":
        return "close_trade_at_level", CloseAtLevelArgs(coin=str(coin))
    if name == "close_at":
        return "close_trade_at_level", CloseAtLevelArgs(coin=str(coin), level=_price(groups))
    if name == "stop":
        if groups.get("be"):
            return "move_stop", MoveStopArgs(coin=str(coin), breakeven=True)
        return "move_stop", MoveStopArgs(coin=str(coin), stop=_price(groups))
    return None


def _price(groups: dict[str, str | None]) -> Decimal:
    raw = str(groups["price"]).replace(",", "")
    multiplier = Decimal(1000) if raw.endswith("k") else Decimal(1)
    value = Decimal(raw.rstrip("k")) * multiplier
    if not value.is_finite() or value <= 0:
        raise ValueError("price")
    return value
