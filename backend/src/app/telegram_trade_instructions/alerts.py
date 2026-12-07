"""Telegram market alerts: the ``create_alert`` intent. Pure values; no IO.

Owner request (Sofien, 7 Dec 2026): be told "when volume increases on a particular
coin, when we hit support, resistance, all these things", in plain English, with
no trade. An alert only sends a Telegram message; it never reaches an order path.

The intent is a typed function (``AlertArgs``, ``ALERT_INTENT``) so an LLM intent
registry can call it as a tool with the same arguments. The deterministic grammar
here reads only the exact command shapes below; anything else is left to chat::

    tell me when SOL hits 145              alert me if BTC drops below 98k
    notify me when volume spikes on HYPE   tell me when HYPE volume dries up
    alert me when BTC reaches support      ... reaches support/resistance on the 4h
    when ETH hits 3180 and volume slows, tell me
    ... every time ...  ... for a week ...  ... for 6h ...
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.candidate_alerts.content import ALERT_TIMEZONE
from app.telegram_trade_instructions.parser import _normalize, _number

KIND_ALERT = "alert"  # the instruction row's ``kind``
CALLBACK_PREFIX = "ta1:"
_CANCEL = "c"


class AlertKind(StrEnum):
    PRICE_CROSS = "price_cross"
    VOLUME_SPIKE = "volume_spike"
    VOLUME_DRY = "volume_dry"
    LEVEL_TOUCH = "level_touch"


VOLUME_TIMEFRAMES = ("1m", "5m")
LEVEL_TIMEFRAMES = ("1h", "2h", "4h")
VOLUME_CONDITIONS = ("slows", "spikes")


@dataclass(frozen=True, slots=True)
class AlertArgs:
    """The typed arguments of ``create_alert``.

    ``direction``: price alerts ``above`` / ``below`` (None: whichever side the
    price is not on now); level alerts ``support`` / ``resistance`` / ``either``.
    ``timeframe``: the volume candle (1m, 5m) or the level chart (1h, 2h, 4h).
    ``volume_condition`` (price and level alerts): also wait for volume to slow
    (the trade conditions' ``volume_slows``) or spike. ``expiry_hours`` None means
    the end of the UTC day. ``repeat``: every time, at most once per cooldown.
    """

    coin: str
    kind: AlertKind
    price: Decimal | None = None
    direction: str | None = None
    timeframe: str | None = None
    proximity_percent: Decimal | None = None
    volume_condition: str | None = None
    repeat: bool = False
    cooldown_minutes: int | None = None
    expiry_hours: Decimal | None = None

    @property
    def instrument(self) -> str:
        return f"{self.coin}-USDT"

    def to_payload(self) -> dict[str, Any]:
        return {
            "alert": {
                "coin": self.coin,
                "kind": self.kind.value,
                "price": None if self.price is None else str(self.price),
                "direction": self.direction,
                "timeframe": self.timeframe,
                "proximity_percent": None
                if self.proximity_percent is None
                else str(self.proximity_percent),
                "volume_condition": self.volume_condition,
                "repeat": self.repeat,
                "cooldown_minutes": self.cooldown_minutes,
                "expiry_hours": None if self.expiry_hours is None else str(self.expiry_hours),
            }
        }


def args_from_payload(payload: Mapping[str, Any] | None) -> AlertArgs:
    """The inverse of ``AlertArgs.to_payload`` (a stored row); raises ``ValueError``."""

    data = (payload or {}).get("alert")
    if not isinstance(data, Mapping):
        raise ValueError("no alert payload")
    try:
        return AlertArgs(
            coin=str(data["coin"]),
            kind=AlertKind(str(data["kind"])),
            price=_decimal(data.get("price")),
            direction=data.get("direction"),
            timeframe=data.get("timeframe"),
            proximity_percent=_decimal(data.get("proximity_percent")),
            volume_condition=data.get("volume_condition"),
            repeat=bool(data.get("repeat", False)),
            cooldown_minutes=None
            if data.get("cooldown_minutes") is None
            else int(data["cooldown_minutes"]),
            expiry_hours=_decimal(data.get("expiry_hours")),
        )
    except (KeyError, TypeError, InvalidOperation) as exc:
        raise ValueError(type(exc).__name__) from exc


@dataclass(frozen=True, slots=True)
class AlertNeedsInput:
    """An alert-shaped message missing one piece. Nothing is set."""

    missing: str
    detail: str = ""


# The tool registration for an LLM intent registry: name, description, arguments.
ALERT_INTENT: dict[str, Any] = {
    "name": "create_alert",
    "description": (
        "Watch a BloFin USDT perpetual and send the owner one Telegram message when it "
        "happens. Never trades. price_cross: price reaches `price` (direction above/below, "
        "or omit for whichever side it is not on now). volume_spike / volume_dry: a closed "
        "candle's volume is above 3x / below 0.5x its 20-candle average. level_touch: price "
        "comes within proximity_percent of the nearest support or resistance level."
    ),
    "parameters": {
        "type": "object",
        "additionalProperties": False,
        "required": ["coin", "kind"],
        "properties": {
            "coin": {"type": "string", "description": "Base coin, e.g. SOL."},
            "kind": {"type": "string", "enum": [k.value for k in AlertKind]},
            "price": {"type": ["number", "null"]},
            "direction": {
                "type": ["string", "null"],
                "enum": ["above", "below", "support", "resistance", "either", None],
            },
            "timeframe": {
                "type": ["string", "null"],
                "enum": [*VOLUME_TIMEFRAMES, *LEVEL_TIMEFRAMES, None],
            },
            "proximity_percent": {"type": ["number", "null"]},
            "volume_condition": {"type": ["string", "null"], "enum": ["slows", "spikes", None]},
            "repeat": {"type": "boolean"},
            "cooldown_minutes": {"type": ["integer", "null"]},
            "expiry_hours": {"type": ["number", "null"], "description": "Omit: end of UTC day."},
        },
    },
}


def args_from_tool(raw: Mapping[str, Any]) -> AlertArgs | AlertNeedsInput:
    """``create_alert`` tool arguments (an LLM's JSON) to checked ``AlertArgs``."""

    try:
        kind = AlertKind(str(raw.get("kind")))
    except ValueError:
        return AlertNeedsInput("kind", "Say a price, volume spike/dry-up, or support/resistance.")
    coin = _base_coin(str(raw.get("coin") or "").lower())
    if coin is None:
        return AlertNeedsInput("coin", "Which coin?")
    try:
        args = AlertArgs(
            coin=coin,
            kind=kind,
            price=_decimal(raw.get("price")),
            direction=raw.get("direction") or None,
            timeframe=raw.get("timeframe") or None,
            proximity_percent=_decimal(raw.get("proximity_percent")),
            volume_condition=raw.get("volume_condition") or None,
            repeat=bool(raw.get("repeat", False)),
            cooldown_minutes=None
            if raw.get("cooldown_minutes") is None
            else int(raw["cooldown_minutes"]),
            expiry_hours=_decimal(raw.get("expiry_hours")),
        )
    except (TypeError, ValueError, InvalidOperation):
        return AlertNeedsInput("unreadable", "I couldn't read that alert.")
    return check(args)


def check(args: AlertArgs) -> AlertArgs | AlertNeedsInput:
    """Shape rules shared by the grammar and the tool path (no market data)."""

    kind = args.kind
    if kind is AlertKind.PRICE_CROSS:
        if args.price is None or args.price <= 0:
            return AlertNeedsInput("price", "Which price? For example: tell me when SOL hits 145.")
        if args.direction not in {None, "above", "below"}:
            return AlertNeedsInput("direction", "A price alert is above or below.")
        if args.timeframe is not None:
            return AlertNeedsInput("timeframe", "A price alert watches every tick; no timeframe.")
    elif args.price is not None:
        return AlertNeedsInput("price", "Give a price, or volume, or support/resistance; not both.")
    if kind in {AlertKind.VOLUME_SPIKE, AlertKind.VOLUME_DRY}:
        if args.timeframe not in {None, *VOLUME_TIMEFRAMES}:
            return AlertNeedsInput("timeframe", "Volume alerts use 1m or 5m candles.")
        if args.volume_condition is not None or args.direction is not None:
            return AlertNeedsInput("conditions", "A volume alert takes no other condition.")
    if kind is AlertKind.LEVEL_TOUCH:
        if args.direction not in {None, "support", "resistance", "either"}:
            return AlertNeedsInput("direction", "Say support, resistance, or both.")
        if args.timeframe not in {None, *LEVEL_TIMEFRAMES}:
            return AlertNeedsInput("timeframe", "Levels come from the 1h, 2h or 4h chart.")
        if args.proximity_percent is not None and not 0 < args.proximity_percent <= 2:
            return AlertNeedsInput("proximity", "'within' must be between 0 and 2%.")
    if args.volume_condition not in {None, *VOLUME_CONDITIONS}:
        return AlertNeedsInput("conditions", "Volume can slow or spike.")
    if args.cooldown_minutes is not None and not 1 <= args.cooldown_minutes <= 1440:
        return AlertNeedsInput("cooldown", "The cooldown is between 1 minute and 24 hours.")
    if args.expiry_hours is not None and args.expiry_hours <= 0:
        return AlertNeedsInput("expiry", "Expiry must be in the future.")
    if kind is AlertKind.LEVEL_TOUCH and args.direction is None:
        args = replace(args, direction="either")
    return args


# ---------------------------------------------------------------- grammar (exact shapes)

_ASK = re.compile(
    r"^(?:please\s+)?(?:(?:tell|alert|notify|ping|message|warn)\s+me|let\s+me\s+know)\b"
    r"|\b(?:(?:tell|alert|notify|ping|message|warn)\s+me|let\s+me\s+know)(?:\s+please)?$"
)
_LEAD = re.compile(r"^(?:when|if|once|as\s+soon\s+as|whenever)\s+")
_REPEAT = re.compile(r"\b(?:every\s+time|each\s+time|whenever|repeatedly|on\s+repeat)\b")
_EXPIRY = re.compile(
    r"\b(?:for|exp|expires?\s+in|valid\s+for)\s+(?:the\s+)?(?:next\s+)?"
    r"(?P<n>a|an|one|\d{1,3})\s*(?P<unit>m|mins?|minutes?|h|hrs?|hours?|d|days?|w|weeks?)\b"
    r"|\b(?:for\s+)?(?:today|eod)\b"
)
_TIMEFRAME = re.compile(
    r"\b(?:on\s+)?(?:the\s+)?(?P<tf>\d{1,2}[mh])(?:\s+(?:chart|candles?|timeframe|tf))?\b"
)
_WITHIN = re.compile(r"\bwithin\s+(?P<p>\d+(?:\.\d+)?)\s*%")
_COIN_WORD = r"(?P<coin>[a-z][a-z0-9]{1,9}(?:-?usdt(?:-?perp)?|-perp)?)"
_VOLUME_UP = r"spikes?|spiking|increases|increasing|jumps|surges|picks\s+up|rises|explodes"
_VOLUME_DOWN = r"dries\s+up|drying\s+up|slows(?:\s+down)?|slowing|drops|fades|dies\s+down"
_VOL = r"(?:the\s+)?(?:vol|volume)"
_UP_VERBS = (
    r"goes\s+above|breaks\s+above|rises\s+(?:above|to)|climbs\s+(?:above|to)|"
    r"pumps\s+(?:above|to)|crosses\s+above|above|over"
)
_DOWN_VERBS = (
    r"goes\s+below|breaks\s+below|drops\s+(?:below|to|under)|falls\s+(?:below|to|under)|"
    r"dips\s+(?:below|to|under)|dumps\s+(?:below|to)|crosses\s+below|below|under"
)
_ANY_VERBS = r"hits|reaches|touches|crosses|gets\s+to|trades\s+at|is\s+at"
_COMBO = rf"(?:\s+and\s+{_VOL}\s+(?P<vc>{_VOLUME_UP}|{_VOLUME_DOWN}))?"
_PRICE = re.compile(
    rf"^{_COIN_WORD}\s+(?:(?P<up>{_UP_VERBS})|(?P<down>{_DOWN_VERBS})|(?:{_ANY_VERBS}))\s+"
    rf"(?P<price>\$?\d+(?:\.\d+)?k?){_COMBO}$"
)
_VOLUME = re.compile(
    rf"^(?:{_VOL}\s+(?:(?P<up>{_VOLUME_UP})|(?P<down>{_VOLUME_DOWN}))\s+(?:on|for|in)\s+"
    rf"{_COIN_WORD}|(?P<coin2>[a-z][a-z0-9]{{1,9}})\s+{_VOL}\s+(?:(?P<up2>{_VOLUME_UP})|"
    rf"(?P<down2>{_VOLUME_DOWN})))$"
)
_LEVEL = re.compile(
    rf"^{_COIN_WORD}\s+(?:hits|reaches|touches|tests|gets\s+to|is\s+at|comes\s+to|"
    r"is\s+near|nears)\s+(?:a\s+|the\s+)?(?:nearest\s+|key\s+)?"
    r"(?P<level>support\s+or\s+resistance|support\s+resistance|support|resistance|"
    rf"s\s+r|sr|levels?)(?:\s+levels?)?{_COMBO}$"
)
_NOT_COINS = frozenset(
    {"it", "price", "the", "vol", "volume", "we", "this", "that", "coin", "market", "to", "me"}
)
_SIDE_WORDS = frozenset({"long", "short", "buy", "sell"})


def claims(text: str) -> bool:
    """True only for an exact alert command (see the module docstring)."""

    return parse_alert_command(text) is not None


def parse_alert_command(text: str) -> AlertArgs | AlertNeedsInput | None:
    """The alert in an exact command shape, ``AlertNeedsInput`` for a shape with a bad
    piece, or None (not an alert command; it goes to chat)."""

    stripped = text.strip()
    if not stripped or stripped.endswith("?") or len(stripped) > 200:
        return None
    lowered = _normalize(stripped).rstrip(".!")
    ask = _ASK.search(lowered)
    if ask is None or _SIDE_WORDS & set(lowered.split()):
        return None
    body = (lowered[: ask.start()] + " " + lowered[ask.end() :]).strip()
    repeat = bool(_REPEAT.search(body))
    body = _REPEAT.sub(" ", body)
    expiry_hours: Decimal | None = None
    expiry = _EXPIRY.search(body)
    if expiry is not None:
        if expiry.group("n") is not None:
            expiry_hours = _hours(expiry.group("n"), expiry.group("unit"))
        body = _EXPIRY.sub(" ", body, count=1)
    proximity: Decimal | None = None
    within = _WITHIN.search(body)
    if within is not None:
        proximity = Decimal(within.group("p"))
        body = _WITHIN.sub(" ", body, count=1)
    timeframe: str | None = None
    found = _TIMEFRAME.search(body)
    if found is not None:
        timeframe = found.group("tf")
        body = _TIMEFRAME.sub(" ", body, count=1)
    body = " ".join(body.split())
    body = _LEAD.sub("", body).strip()
    body = re.sub(r"\s+(?:then|please|pls)$", "", body)
    args = _match(body)
    if args is None:
        return None
    if isinstance(args, AlertNeedsInput):
        return args
    return check(
        replace(
            args,
            repeat=repeat,
            expiry_hours=expiry_hours,
            timeframe=timeframe,
            proximity_percent=proximity,
        )
    )


def _match(body: str) -> AlertArgs | AlertNeedsInput | None:
    price = _PRICE.match(body)
    if price is not None:
        coin = _base_coin(price.group("coin"))
        value = _number(price.group("price"))
        if coin is None or value is None:
            return None
        direction = "above" if price.group("up") else "below" if price.group("down") else None
        return AlertArgs(
            coin=coin,
            kind=AlertKind.PRICE_CROSS,
            price=value,
            direction=direction,
            volume_condition=_volume_condition(price.group("vc")),
        )
    volume = _VOLUME.match(body)
    if volume is not None:
        coin = _base_coin(volume.group("coin") or volume.group("coin2"))
        if coin is None:
            return None
        up = volume.group("up") or volume.group("up2")
        return AlertArgs(coin=coin, kind=AlertKind.VOLUME_SPIKE if up else AlertKind.VOLUME_DRY)
    level = _LEVEL.match(body)
    if level is not None:
        coin = _base_coin(level.group("coin"))
        if coin is None:
            return None
        word = level.group("level")
        direction = word if word in {"support", "resistance"} else "either"
        return AlertArgs(
            coin=coin,
            kind=AlertKind.LEVEL_TOUCH,
            direction=direction,
            volume_condition=_volume_condition(level.group("vc")),
        )
    return None


def _volume_condition(word: str | None) -> str | None:
    if word is None:
        return None
    return "spikes" if re.fullmatch(_VOLUME_UP, word) else "slows"


def _base_coin(word: str | None) -> str | None:
    if not word:
        return None
    base = re.sub(r"(?:-?usdt(?:-?perp)?|-perp)$", "", word.lower())
    if not re.fullmatch(r"[a-z][a-z0-9]{1,9}", base) or base in _NOT_COINS:
        return None
    return base.upper()


def _hours(n: str, unit: str) -> Decimal:
    amount = Decimal(1) if n in {"a", "an", "one"} else Decimal(n)
    per = {"m": Decimal(1) / 60, "h": Decimal(1), "d": Decimal(24), "w": Decimal(168)}
    return amount * per[unit[0]]


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("not finite")
    return number


# ---------------------------------------------------------------- callbacks


def cancel_callback_data(alert_id: UUID) -> str:
    return f"{CALLBACK_PREFIX}{_CANCEL}:{alert_id.hex}"


def parse_cancel_callback(data: str | None) -> UUID | None:
    if not data or not data.startswith(CALLBACK_PREFIX):
        return None
    parts = data[len(CALLBACK_PREFIX) :].split(":")
    if len(parts) != 2 or parts[0] != _CANCEL:
        return None
    try:
        return UUID(hex=parts[1])
    except ValueError:
        return None


def cancel_keyboard(alert_id: UUID) -> dict[str, object]:
    button = {"text": "Cancel", "callback_data": cancel_callback_data(alert_id)}
    return {"inline_keyboard": [[button]]}


# ---------------------------------------------------------------- texts (no ids)

HELP = (
    "Alerts: 'tell me when SOL hits 145', 'alert me if BTC drops below 98k', "
    "'notify me when volume spikes on HYPE', 'alert me when BTC reaches support', "
    "add 'every time' or 'for a week'."
)


def usd(value: Decimal) -> str:
    """$145, $98,000, $0.4521: the price as BloFin quotes it, grouped."""

    return "$" + format(value.normalize(), ",f")


def clock(at: datetime) -> str:
    return at.astimezone(ALERT_TIMEZONE).strftime("%a %H:%M %Z")


def watch_words(args: AlertArgs, *, volume_timeframe: str, level_timeframe: str) -> str:
    """'SOL rises to $145', 'HYPE volume spike (5m)', 'BTC near support (1h)'."""

    coin = args.coin
    if args.kind is AlertKind.PRICE_CROSS:
        assert args.price is not None
        verb = {"above": "rises to", "below": "drops to"}.get(args.direction or "", "hits")
        text = f"{coin} {verb} {usd(args.price)}"
    elif args.kind is AlertKind.VOLUME_SPIKE:
        text = f"{coin} volume spike ({args.timeframe or volume_timeframe})"
    elif args.kind is AlertKind.VOLUME_DRY:
        text = f"{coin} volume dries up ({args.timeframe or volume_timeframe})"
    else:
        which = {"support": "support", "resistance": "resistance"}.get(
            args.direction or "", "support or resistance"
        )
        text = f"{coin} near {which} ({args.timeframe or level_timeframe})"
    if args.volume_condition == "slows":
        text += " and volume slows"
    elif args.volume_condition == "spikes":
        text += " and volume spikes"
    return text
