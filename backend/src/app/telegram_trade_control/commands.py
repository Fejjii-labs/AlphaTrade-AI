"""The few exact trade-control commands read without a model (fast path).

Natural phrasing is the LLM-first brain's job (``claude/tg-conversation``): it returns
the same typed intents. Here only short, unambiguous commands are read, anchored at
both ends, so chat ("should I close ETH?", "closing thoughts on ETH") is never claimed:

    close ETH | close ETH now | close all | close all trades
    close half ETH | close 50% of ETH
    close ETH at 3250 | cancel close ETH
    move ETH stop to 3120 | ETH stop 3120 | move ETH stop to BE | ETH stop to break-even
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, ValidationError

from app.telegram_trade_control.intents import CloseAtLevelArgs, CloseTradeArgs, MoveStopArgs

_COIN = r"(?P<coin>[a-z0-9]{2,12}(?:-?usdt|/usdt)?)"
_PRICE = r"(?P<price>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?k?)"
_NOW = r"(?:\s+(?:now|immediately|at\s+market|market))?"
_BE = r"(?P<be>be|b/e|break-?even|breakeven|entry)"
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern))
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
    )
)
# Words that look like a coin in these shapes but are not one.
_NOT_COINS = frozenset({"it", "the", "my", "all", "out", "up", "this", "that", "trade", "stop"})


def read_command(text: str) -> tuple[str, BaseModel] | None:
    """``(intent name, typed arguments)`` for an exact command, else None (not ours)."""

    normalized = " ".join(text.strip().lower().rstrip(".!").split())
    if not normalized or "?" in normalized:
        return None
    for name, pattern in _PATTERNS:
        match = pattern.match(normalized)
        if match is None:
            continue
        groups = match.groupdict()
        coin = groups.get("coin")
        if coin is not None and coin in _NOT_COINS:
            return None
        try:
            return _build(name, groups)
        except (ValidationError, InvalidOperation, ValueError):
            return None
    return None


def _build(name: str, groups: dict[str, str | None]) -> tuple[str, BaseModel] | None:
    coin = groups.get("coin")
    if name == "close_all":
        return "close_trade", CloseTradeArgs()
    if name == "close":
        return "close_trade", CloseTradeArgs(coin=coin)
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
