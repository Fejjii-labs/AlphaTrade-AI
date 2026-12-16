"""Per-coin strategy control from Telegram: typed intents and exact-command parsing.

Two intents, each a typed-argument function a conversation registry can expose as a
tool (``TOOLS``): ``strategy_control(coin, strategy, action)`` and
``strategy_status(coin)``. ``parse`` reads only exact command shapes ("turn off
Nested on HYPE", "only D-line on BTC", "pause the bot on ZEC", "resume ZEC",
"which strategies run on ETH?", "strategy status"); anything else returns None and
goes to the chat agent. Pure: no database, no network.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

Family = Literal["d_line", "nested", "sfp"]
Action = Literal["on", "off", "only", "pause", "resume"]
FAMILIES: tuple[Family, ...] = ("d_line", "nested", "sfp")
FAMILY_LABEL: dict[str, str] = {"d_line": "D-line", "nested": "Nested", "sfp": "SFP"}
ACTIONS: tuple[Action, ...] = ("on", "off", "only", "pause", "resume")
MAX_COINS = 4


@dataclass(frozen=True, slots=True)
class StrategyChange:
    action: Action
    coins: tuple[str, ...]
    families: tuple[Family, ...] = ()


@dataclass(frozen=True, slots=True)
class StrategyStatus:
    coins: tuple[str, ...] = ()  # empty: every watched coin


@dataclass(frozen=True, slots=True)
class StrategyRefusal:
    """A strategy-control message that cannot be applied, answered without a change."""

    reason: Literal["unknown_strategy", "env_setting", "risk_setting", "direction", "needs_coin"]
    detail: str = ""


StrategyIntent = StrategyChange | StrategyStatus | StrategyRefusal

# Typed tool definitions for a conversation registry (name, description, arg schema).
TOOLS: tuple[dict[str, object], ...] = (
    {
        "name": "strategy_control",
        "description": (
            "Switch the bot's strategies on or off for one coin, applied at once (the "
            "owner's message is the confirmation). on/off/only need a strategy; "
            "pause turns every strategy off for the coin; resume restores them."
        ),
        "args": {
            "coin": {"type": "string", "description": "Base coin, e.g. HYPE"},
            "strategy": {"type": "string", "enum": ["d_line", "nested", "sfp"], "optional": True},
            "action": {"type": "string", "enum": list(ACTIONS)},
        },
    },
    {
        "name": "strategy_status",
        "description": "Which strategies the bot trades per coin (one, or every watched coin).",
        "args": {"coin": {"type": "string", "optional": True}},
    },
)

_COIN = re.compile(r"^[a-z][a-z0-9]{1,9}$")
_TIMEFRAME = re.compile(r"^\d{1,2}(?:m|h|d|w|min|mins)$")
_ALIASES = (
    (re.compile(r"\bd[\s_-]?lines?\b"), "dline"),
    (re.compile(r"\bswing[\s-]failures?(?:\s+patterns?)?\b"), "sfp"),
    (re.compile(r"\bnested[\s-]continuations?\b"), "nested"),
    (re.compile(r"\bkill[\s-]?switch(?:es)?\b"), "killswitch"),
    (re.compile(r"\bdaily\s+(?:loss|budget|limit)\b"), "dailybudget"),
    (re.compile(r"\bper[\s-]trade\b"), "pertrade"),
    (re.compile(r"\bmax\s+trades\b"), "maxtrades"),
    (re.compile(r"\b([a-z][a-z0-9]{1,9})(?:[-/]?usdt|-perp)\b"), r"\1"),
)
_FAMILY_WORDS: dict[str, Family] = {
    "dline": "d_line",
    "nested": "nested",
    "sfp": "sfp",
    "sfps": "sfp",
}
_RISK_WORDS = frozenset(
    {"risk", "killswitch", "dailybudget", "budget", "leverage", "pertrade", "maxtrades"}
)
_DIRECTION_WORDS = frozenset({"long", "longs", "short", "shorts"})
_TIMEFRAME_WORDS = frozenset({"timeframe", "timeframes", "tf", "tfs"})
_FILLER = frozenset(
    {
        "the", "bot", "bots", "trading", "trade", "trades", "strategy", "strategies", "a",
        "and", "&", "all", "everything", "coin", "coins", "my", "now", "it", "of", "with",
        "new", "entries", "please", "pls", "plus",
    }
)  # fmt: skip
_PREPOSITIONS = ("on", "for", "in")
_NOT_STRATEGIES = frozenset({"alerts", "alert", "notifications", "notification", "telegram"})
_STATUS_WORDS = frozenset(
    {
        "which", "what", "whats", "what's", "show", "status", "strategy", "strategies",
        "run", "runs", "running", "is", "are", "active", "enabled", "on", "for", "in",
        "the", "bot", "trading", "trades", "does", "do", "currently", "me", "my", "per",
        "coin", "list",
    }
)  # fmt: skip
_OFF_VERBS = frozenset({"disable", "remove", "drop", "deactivate"})
_ON_VERBS = frozenset({"enable", "use", "start", "add", "activate"})
_CHANGE_VERBS = frozenset(
    {"set", "change", "raise", "lower", "increase", "decrease", "reduce", "reset", "turn",
     "switch", "make", "put", "disable", "enable", "stop", "pause"}
)  # fmt: skip


def _words(text: str) -> list[str]:
    lowered = text.strip().lower().replace("\u2019", "'")
    for pattern, replacement in _ALIASES:
        lowered = pattern.sub(replacement, lowered)
    lowered = re.sub(r"[?!.,:;()\"]", " ", lowered)
    words = lowered.split()
    if words and words[0].startswith("/"):
        words[0] = words[0][1:]
    return [word for word in words if word]


def _coin(word: str) -> str | None:
    return word.upper() if _COIN.match(word) else None


_STARTS = frozenset(
    {"pause", "halt", "stop", "resume", "unpause", "turn", "switch", "only", "just", "which",
     "what", "whats", "what's", "show", "list", "strategy", "strategies", "please", "pls"}
) | _OFF_VERBS | _ON_VERBS | _CHANGE_VERBS  # fmt: skip


def might_claim(text: str) -> bool:
    """Cheap pre-check before the coin lookup: the first word can start a command."""

    words = _words(text)
    return bool(words) and words[0] in _STARTS


def parse(text: str, known_coins: Iterable[str] = ()) -> StrategyIntent | None:
    """The intent of an exact strategy-control command, or None (the chat answers it).

    ``known_coins``: base coins the owner watches, has strategies on, or that BloFin
    lists for the bot; a status question and an unknown-strategy refusal may only name
    these. A change takes the coin after ``on``/``for``.
    """

    words = _words(text)
    while words and words[0] in {"please", "pls"}:
        words = words[1:]
    if not words:
        return None
    known = {coin.upper() for coin in known_coins}
    question = text.strip().endswith("?")
    status = _status(words, known)
    if status is not None or question:
        return status
    if words[0] in _CHANGE_VERBS and any(word in _RISK_WORDS for word in words):
        return StrategyRefusal("risk_setting")
    if words[0] in _CHANGE_VERBS | _ON_VERBS | _OFF_VERBS | {"only", "just"} and (
        any(word in _TIMEFRAME_WORDS for word in words)
        or (
            any(_TIMEFRAME.match(word) for word in words)
            and any(word in _FAMILY_WORDS for word in words)
        )
    ):
        return StrategyRefusal("env_setting")
    head = _action(words)
    if head is None:
        return None
    action, rest = head
    if "only" in rest or "just" in rest:
        action = "only" if action in {"on", "only"} else action
        rest = [word for word in rest if word not in {"only", "just"}]
    families = tuple(dict.fromkeys(_FAMILY_WORDS[w] for w in rest if w in _FAMILY_WORDS))
    if any(_TIMEFRAME.match(word) or word in _TIMEFRAME_WORDS for word in rest):
        return StrategyRefusal("env_setting")
    if families and any(word in _DIRECTION_WORDS for word in rest):
        return StrategyRefusal("direction")
    cut = max((i for i, word in enumerate(rest) if word in _PREPOSITIONS), default=-1)
    before, after = (rest[:cut], rest[cut + 1 :]) if cut >= 0 else ([], rest)
    slot = [w for w in before if w not in _FILLER and w not in _FAMILY_WORDS]
    tail = [w for w in after if w not in _FILLER and w not in _FAMILY_WORDS]
    if slot and not families:
        # Claim an unknown strategy name only next to a coin we know ("turn off Fibonacci
        # on HYPE"); "turn on the light in the kitchen" is chat.
        if len(slot) == 1 and _coin(slot[0]) and slot[0] not in _NOT_STRATEGIES:
            named = [_coin(w) for w in tail]
            if named and all(coin in known for coin in named):
                return StrategyRefusal("unknown_strategy", slot[0])
        return None
    if slot:
        return None  # a family plus words we do not read: leave it to the chat
    coins = tuple(dict.fromkeys(coin for coin in (_coin(w) for w in tail) if coin))
    if len(coins) != len(tail) or len(coins) > MAX_COINS:
        return None
    if not coins:
        # Only a named strategy makes this ours ("turn off nested"); "switch on the
        # lights" names neither a strategy nor a coin and goes to the chat.
        return StrategyRefusal("needs_coin") if families else None
    if cut < 0 and not families and not set(coins) <= known:
        return None  # "turn off the lights": no coin we know, no strategy named
    if action in {"pause", "resume"} and families:
        action = "off" if action == "pause" else "on"
    if action in {"on", "off", "only"} and not families:
        if action == "only":
            return None
        action = "pause" if action == "off" else "resume"
    return StrategyChange(action=action, coins=coins, families=families)


def _status(words: list[str], known: set[str]) -> StrategyStatus | None:
    asks = words[0] in {"which", "what", "whats", "what's", "show", "list"} or "status" in words
    named = any(word in {"strategy", "strategies"} for word in words) or (
        words[0] in {"which", "what", "whats", "what's"}
        and any(word in {"run", "runs", "running"} for word in words)
    )
    if not (asks and named):
        return None
    others = [word for word in words if word not in _STATUS_WORDS]
    coins = [coin for coin in (_coin(word) for word in others) if coin in known]
    if len(coins) != len(others) or len(coins) > MAX_COINS:
        return None
    return StrategyStatus(coins=tuple(dict.fromkeys(coins)))


def _action(words: list[str]) -> tuple[Action, list[str]] | None:
    first, rest = words[0], words[1:]
    if first in {"pause", "halt"}:
        return "pause", rest
    if first == "stop":
        if rest and rest[0] in _FAMILY_WORDS:
            return "off", rest
        return ("pause", rest) if rest and rest[0] in {"trading", "the", "bot", "all"} else None
    if first in {"resume", "unpause"}:
        return "resume", rest
    if first in {"turn", "switch"}:
        index = next((i for i, word in enumerate(rest) if word in {"on", "off"}), None)
        if index is None:
            return None
        action: Action = "off" if rest[index] == "off" else "on"
        return action, rest[:index] + rest[index + 1 :]
    if first in _OFF_VERBS:
        return "off", rest
    if first in _ON_VERBS:
        return "on", rest
    if first in {"only", "just"}:
        return "only", [word for word in rest if word != "use"]
    return None


def change_from_args(args: Mapping[str, object]) -> StrategyChange | StrategyRefusal | None:
    """A ``strategy_control`` tool call's typed args as an intent; None if malformed."""

    coin = _coin(str(args.get("coin") or "").strip().lower())
    action = str(args.get("action") or "").strip().lower()
    raw = args.get("strategy")
    strategy = None if raw in (None, "") else str(raw).strip().lower().replace("-", "_")
    if action not in ACTIONS:
        return None
    if coin is None:
        return StrategyRefusal("needs_coin")
    if strategy is not None and strategy not in FAMILIES:
        return StrategyRefusal("unknown_strategy", strategy)
    families: tuple[Family, ...] = () if strategy is None else (strategy,)
    if action in {"on", "off", "only"} and not families:
        return None
    return StrategyChange(action=action, coins=(coin,), families=families)


def status_from_args(args: Mapping[str, object]) -> StrategyStatus:
    coin = _coin(str(args.get("coin") or "").strip().lower())
    return StrategyStatus(coins=() if coin is None else (coin,))
