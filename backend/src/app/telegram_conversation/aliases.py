"""Coin aliases and plain words the owner may use ("ethereum", "right now").

The owner's own text is the only source of a coin, a side or a price: the brain's
answer is checked against it (``intents``), never the other way round.
"""

from __future__ import annotations

import re

# Spoken name -> base coin. Only coins on ``TELEGRAM_TRADE_COINS`` ever count.
COIN_ALIASES: dict[str, str] = {
    "bitcoin": "BTC",
    "btc": "BTC",
    "xbt": "BTC",
    "ethereum": "ETH",
    "ether": "ETH",
    "eth": "ETH",
    "solana": "SOL",
    "sol": "SOL",
    "zcash": "ZEC",
    "zec": "ZEC",
    "bittensor": "TAO",
    "tao": "TAO",
    "hyperliquid": "HYPE",
    "hype": "HYPE",
}

_ALIAS_WORD = re.compile(
    r"(?<![\w-])(" + "|".join(sorted(COIN_ALIASES, key=len, reverse=True)) + r")(?![\w-])",
    re.IGNORECASE,
)
# "now" in the owner's words: a market entry.
NOW_WORDS = re.compile(
    r"(?<!\w)(?:now|market|mkt|immediately|asap|right\s+away|straight\s+away|at\s+once)(?!\w)",
    re.IGNORECASE,
)
# Wording that names every open instruction ("cancel all", "cancel everything").
ALL_WORDS = re.compile(r"(?<!\w)(?:all|everything|every\s+one|them\s+all)(?!\w)", re.IGNORECASE)


def canonicalize(text: str, coins: frozenset[str]) -> str:
    """The text with spoken coin names written as tickers ("ethereum" -> "ETH")."""

    def swap(match: re.Match[str]) -> str:
        ticker = COIN_ALIASES[match.group(1).lower()]
        return ticker if ticker in coins else match.group(0)

    return _ALIAS_WORD.sub(swap, text)


def coins_named(text: str, coins: frozenset[str]) -> set[str]:
    """The listed coins the text names, by ticker or by spoken name."""

    found = {COIN_ALIASES[m.group(1).lower()] for m in _ALIAS_WORD.finditer(text)}
    return {coin for coin in found if coin in coins}
