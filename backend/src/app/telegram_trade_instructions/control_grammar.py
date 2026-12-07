"""Exact owner control commands from the bound chat (no LLM): watchlist and status.

Only clear command forms are read here; anything else goes on to the trade
grammar and then to the agent chat. A watchlist change must start with its verb
and is never a question ("should I watch SOL?" is chat). Examples::

    watch SOL and LINK instead of TAO and HYPE
    replace HYPE with SOL          swap TAO for SOL
    add SOL                        start watching SOL, LINK
    stop watching TAO              remove TAO from the watchlist
    what are you watching?         watchlist
    what's open?                   open positions
    P&L today?                     pnl
    status

Each result is a typed intent; ``control.py`` maps it onto the same operations an
LLM brain calls as tools (``watchlist_replace(coins_out, coins_in)`` and so on).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

MAX_COMMAND_LENGTH = 160
MAX_COINS_PER_SIDE = 5

StatusKind = Literal["open", "pnl", "status", "watching"]


@dataclass(frozen=True, slots=True)
class WatchlistChange:
    """Coins to stop watching and coins to start watching (base coins, upper case)."""

    coins_out: tuple[str, ...]
    coins_in: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StatusQuery:
    kind: StatusKind


@dataclass(frozen=True, slots=True)
class BadCommand:
    """A command form with something wrong in it (said back to the owner)."""

    reason: str


ControlIntent = WatchlistChange | StatusQuery | BadCommand

# Lower-case tokens read as coins without being typed in capitals. Anything typed in
# capitals (LINK, PEPE) is read as a coin too; the venue check decides if it exists.
KNOWN_COINS = frozenset(
    {
        "btc", "eth", "sol", "xrp", "bnb", "doge", "ada", "link", "avax", "dot", "ltc",
        "bch", "trx", "near", "apt", "arb", "op", "sui", "ton", "tao", "hype", "zec",
        "pepe", "wif", "inj", "sei", "tia", "ena", "aave", "uni", "atom", "fil", "etc",
        "ondo", "jup", "wld", "xlm", "hbar", "kas", "render", "fet", "ldo", "crv", "pendle",
    }
)  # fmt: skip
# Capitalised words that are not coins.
_NOT_COINS = frozenset(
    {"i", "ok", "okay", "tp", "sl", "pnl", "usd", "usdt", "the", "a", "and", "or", "it", "all"}
)
_TARGET_LABEL = re.compile(r"^(?:tp|sl|r)\d+$")  # TP1, SL2, R3: trade levels, never coins
_SUFFIXES = ("usdt-perp", "usdtperp", "-usdt", "/usdt", "usdt", "-perp", "perp", ".p")
_COIN_SHAPE = re.compile(r"^[a-z0-9]{2,12}$")
_SEPARATORS = re.compile(r"\s*(?:,|&|\+|\band\b)\s*")
_POLITE_HEAD = re.compile(r"^(?:please|pls|plz|ok|okay|now)\s+")
_POLITE_TAIL = re.compile(r"\s+(?:please|pls|plz|thanks|thank you|thx|now|too|as well|for now)$")
_LIST_TAIL = re.compile(
    r"\s+(?:to|on|from|off|in)\s+(?:the|my|your)?\s*(?:watch\s*list|watchlist|list|watcher)$"
)

_COINS = r"(?P<{name}>[$\w./&+,\s-]+?)"
_CHANGE_FORMS: tuple[tuple[re.Pattern[str], str], ...] = (
    # (pattern, "in_out" when the first group is new coins, "out_in" when it is old ones)
    (re.compile(rf"^(?:watch|track|follow)\s+{_COINS.format(name='a')}\s+instead\s+of\s+"
                rf"{_COINS.format(name='b')}$"), "in_out"),
    (re.compile(rf"^(?:replace|swap|switch|change)\s+{_COINS.format(name='a')}\s+"
                rf"(?:with|for|by|to|into)\s+{_COINS.format(name='b')}$"), "out_in"),
)  # fmt: skip
_ADD = re.compile(rf"^(?:add|also\s+watch|start\s+watching|watch)\s+{_COINS.format(name='a')}$")
_REMOVE = re.compile(
    rf"^(?:stop\s+watching|remove|drop|unwatch|don'?t\s+watch|do\s+not\s+watch)\s+"
    rf"{_COINS.format(name='a')}$"
)

_STATUS_FORMS: tuple[tuple[re.Pattern[str], StatusKind], ...] = (
    (re.compile(r"^(?:what|which)(?: coins?)? (?:are|r) (?:you|u) watching$"), "watching"),
    (re.compile(r"^(?:show )?(?:me )?(?:the |my |your )?watch ?list$"), "watching"),
    (re.compile(r"^(?:what'?s|what is|whats) (?:on )?(?:the |my |your )watch ?list$"),
     "watching"),
    (re.compile(r"^(?:what'?s|what is|whats) open$"), "open"),
    (re.compile(r"^(?:show )?(?:me )?(?:my |the )?(?:open )?(?:positions|trades)$"), "open"),
    (re.compile(r"^(?:any|what) open (?:positions|trades)$"), "open"),
    (re.compile(r"^what (?:positions|trades) are open$"), "open"),
    (re.compile(r"^(?:my |today'?s |todays |daily )?(?:p&l|pnl|p/l|p and l)(?: today)?$"), "pnl"),
    (re.compile(r"^(?:what'?s|what is|whats) (?:my |the |today'?s )?(?:p&l|pnl|p/l)"
                r"(?: today)?$"), "pnl"),
    (re.compile(r"^how much (?:did|have) (?:i|we) (?:make|made|lose|lost) today$"), "pnl"),
    (re.compile(r"^(?:bot )?status(?: report| update)?$"), "status"),
    (re.compile(r"^(?:what'?s|what is|whats) (?:the |your )?status$"), "status"),
)  # fmt: skip


def _normalize(text: str) -> tuple[str, bool]:
    """Lower-cased command text without polite words or end punctuation; and whether
    it was asked as a question."""

    value = text.replace("\u2019", "'").replace("\u2018", "'").strip()
    question = value.endswith("?")
    value = value.rstrip("?!. ").lstrip("/").strip()
    value = re.sub(r"\s+", " ", value.lower())
    value = _POLITE_HEAD.sub("", value)
    value = _POLITE_TAIL.sub("", value)
    return value, question


def coin_token(raw: str, original: str | None = None) -> str | None:
    """The base coin a token names (``SOL``, ``$sol``, ``SOLUSDT``, ``sol-perp``), or None.

    A lower-case word counts only when it is a well-known coin or carries a USDT/perp
    suffix; a word typed in capitals counts unless it is a common non-coin word.
    """

    token = raw.strip().lower().lstrip("$")
    suffixed = False
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and len(token) > len(suffix) + 1:
            token = token[: -len(suffix)]
            suffixed = True
            break
    if not _COIN_SHAPE.match(token) or token in _NOT_COINS or _TARGET_LABEL.match(token):
        return None
    typed = (original or raw).strip().lstrip("$")
    capitals = typed[:1].isalpha() and typed.upper() == typed
    if token in KNOWN_COINS or suffixed or capitals:
        return token.upper()
    return None


KnownCoin = Callable[[str], bool]


def _explicit_coin(raw: str) -> bool:
    """A token that names a coin without needing a catalog: well known, ``$sol`` or suffixed."""

    token = raw.strip().lower()
    if token.startswith("$") or token in KNOWN_COINS:
        return True
    return any(token.endswith(suffix) and len(token) > len(suffix) + 1 for suffix in _SUFFIXES)


def _coin_list(
    fragment: str, original_text: str, known: KnownCoin | None = None
) -> tuple[str, ...] | None:
    """Coins in ``SOL and LINK`` / ``SOL, LINK & ARB``; None when any part is not a coin.

    With ``known``, a word that is only coin-shaped (typed in capitals, such as ``TP2``)
    must also be a coin the caller knows (a catalog or the current watchlist).
    """

    fragment = _LIST_TAIL.sub("", fragment.strip())
    parts = [part for part in _SEPARATORS.split(fragment) if part.strip()]
    if not parts or len(parts) > MAX_COINS_PER_SIDE * 2:
        return None
    originals = {
        word.lower().strip(",&+.?!"): word.strip(",&+.?!") for word in original_text.split()
    }
    coins: list[str] = []
    for part in parts:
        words = part.split()
        if len(words) != 1:
            return None
        coin = coin_token(words[0], originals.get(words[0]))
        if coin is None:
            return None
        if known is not None and not _explicit_coin(words[0]) and not known(coin):
            return None
        coins.append(coin)
    return tuple(coins)


def parse_control(text: str, known: KnownCoin | None = None) -> ControlIntent | None:
    """A control intent for an exact command form, else None (not ours).

    ``known`` (optional) says whether a coin-shaped word is really a coin; it is asked
    only for words not recognised by themselves, so a plain ``add SOL`` never needs it."""

    if not text or len(text) > MAX_COMMAND_LENGTH:
        return None
    value, question = _normalize(text)
    for pattern, kind in _STATUS_FORMS:
        if pattern.match(value):
            return StatusQuery(kind)
    if question:
        return None  # "should I watch SOL?" or "add SOL?" is a question for the chat
    change = _change(value, text, known)
    if change is None:
        return None
    return _checked(change)


def _change(value: str, original: str, known: KnownCoin | None) -> WatchlistChange | None:
    for pattern, order in _CHANGE_FORMS:
        found = pattern.match(value)
        if found is None:
            continue
        first, second = (
            _coin_list(found["a"], original, known),
            _coin_list(found["b"], original, known),
        )
        if first is None or second is None:
            return None
        if order == "in_out":
            return WatchlistChange(coins_out=second, coins_in=first)
        return WatchlistChange(coins_out=first, coins_in=second)
    found = _REMOVE.match(value)
    if found is not None:
        coins = _coin_list(found["a"], original, known)
        return None if coins is None else WatchlistChange(coins_out=coins, coins_in=())
    found = _ADD.match(value)
    if found is not None:
        coins = _coin_list(found["a"], original, known)
        return None if coins is None else WatchlistChange(coins_out=(), coins_in=coins)
    return None


def _checked(change: WatchlistChange) -> WatchlistChange | BadCommand:
    for coins in (change.coins_out, change.coins_in):
        if len(coins) > MAX_COINS_PER_SIDE:
            return BadCommand(f"name at most {MAX_COINS_PER_SIDE} coins at a time.")
        repeated = sorted({coin for coin in coins if coins.count(coin) > 1})
        if repeated:
            return BadCommand(f"{', '.join(repeated)} is named twice.")
    both = sorted(set(change.coins_out) & set(change.coins_in))
    if both:
        return BadCommand(f"{', '.join(both)} is both added and removed.")
    return change
