"""Exchange-data conditions for Telegram instructions (funding, OI, long/short, CVD). Pure.

A ``MarketCondition`` is a typed value (kind, coin, comparator, threshold,
window) that any intent can carry: a trade instruction (``Conditions.data``) or
an alert. It is built by the short grammar here (a few phrasings only), or by a
model answer validated field by field (``LlmMarketCondition`` /
``condition_from_llm``); free text is never spliced into one.

Evaluation reads one ``MarketSnapshot`` of one coin from ONE venue (Binance
USD-M, or Bybit after a failover; never mixed, AT-ADR-068/153). Missing, stale
or unsupported data never passes: the check says so in plain words with the
values it used. ``docs/telegram_market_conditions.md`` describes each condition,
its source, refresh rate and cost.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class MarketConditionKind(StrEnum):
    FUNDING = "funding"  # current funding rate, percent per settlement
    OPEN_INTEREST = "open_interest_change"  # % change of open interest over a window
    LONG_SHORT = "long_short_ratio"  # accounts long / accounts short
    CVD = "cvd"  # taker buy minus taker sell volume over closed candles
    LIQUIDATIONS = "liquidations"  # not supported: no public REST history


Comparator = Literal["below", "above", "rising", "falling"]
FLOW_TIMEFRAMES: tuple[str, ...] = ("1m", "5m", "15m", "1h")
FLOW_TIMEFRAME_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}
OI_STEP_MINUTES = 5  # open-interest history is read on a 5-minute grid
MAX_OI_WINDOW_MINUTES = 720
MAX_CONDITIONS = 4
DEFAULT_OI_WINDOW_MINUTES = 60
DEFAULT_CVD_CANDLES = 3
DEFAULT_CVD_TIMEFRAME = "5m"

# Freshness bounds at evaluation time (conservative; stale -> not met).
SNAPSHOT_MAX_AGE = timedelta(minutes=5)
FUNDING_MAX_AGE = timedelta(minutes=5)
HISTORY_MAX_AGE = timedelta(minutes=15)  # OI and long/short 5-minute points
FLOW_GRACE = timedelta(minutes=3)

LIQUIDATIONS_UNSUPPORTED = (
    "Liquidation conditions aren't supported: neither Binance nor Bybit publishes a "
    "liquidation history over public REST, and their live feeds drop events."
)
_COMPARATORS = {
    MarketConditionKind.FUNDING: {"below", "above"},
    MarketConditionKind.OPEN_INTEREST: {"rising", "falling"},
    MarketConditionKind.LONG_SHORT: {"below", "above"},
    MarketConditionKind.CVD: {"rising", "falling"},
}


@dataclass(frozen=True, slots=True)
class MarketCondition:
    """One exchange-data condition.

    ``threshold``: funding in percent (``-0.01`` = -0.01%); the minimum absolute
    OI change in percent (None = any change in that direction); the long/short
    ratio. ``coin`` None means the coin of the intent carrying it.
    """

    kind: MarketConditionKind
    comparator: str
    threshold: Decimal | None = None
    window_minutes: int | None = None  # open interest
    candles: int | None = None  # CVD
    timeframe: str | None = None  # CVD candle timeframe
    coin: str | None = None

    def to_payload(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "comparator": self.comparator,
            "threshold": None if self.threshold is None else str(self.threshold),
            "window_minutes": self.window_minutes,
            "candles": self.candles,
            "timeframe": self.timeframe,
            "coin": self.coin,
        }


def build_condition(
    kind: MarketConditionKind,
    comparator: str,
    *,
    threshold: Decimal | None = None,
    window_minutes: int | None = None,
    candles: int | None = None,
    timeframe: str | None = None,
    coin: str | None = None,
) -> MarketCondition | str:
    """A validated condition with defaults filled, or the reason in plain words."""

    if kind is MarketConditionKind.LIQUIDATIONS:
        return LIQUIDATIONS_UNSUPPORTED
    if comparator not in _COMPARATORS[kind]:
        return f"{_NAMES[kind]} takes {' or '.join(sorted(_COMPARATORS[kind]))}."
    if threshold is not None and not threshold.is_finite():
        return "That number isn't readable."
    if kind is MarketConditionKind.FUNDING:
        if threshold is None or abs(threshold) > 1:
            return "Funding thresholds are percent per settlement, between -1% and 1%."
        window_minutes = candles = timeframe = None
    elif kind is MarketConditionKind.OPEN_INTEREST:
        window_minutes = DEFAULT_OI_WINDOW_MINUTES if window_minutes is None else window_minutes
        if (
            window_minutes < OI_STEP_MINUTES
            or window_minutes > MAX_OI_WINDOW_MINUTES
            or window_minutes % OI_STEP_MINUTES
        ):
            return "Open interest windows run from 5m to 12h in 5-minute steps."
        if threshold is not None and not 0 < threshold <= 100:
            return "An open interest change is a percent above 0 and at most 100."
        candles = timeframe = None
    elif kind is MarketConditionKind.LONG_SHORT:
        if threshold is None or not 0 < threshold <= 20:
            return "A long/short ratio threshold is above 0 and at most 20."
        window_minutes = candles = timeframe = None
    else:
        candles = DEFAULT_CVD_CANDLES if candles is None else candles
        timeframe = timeframe or DEFAULT_CVD_TIMEFRAME
        if not 1 <= candles <= 50 or timeframe not in FLOW_TIMEFRAMES:
            return "CVD looks at 1 to 50 closed candles of 1m, 5m, 15m or 1h."
        threshold = window_minutes = None
    return MarketCondition(
        kind=kind,
        comparator=comparator,
        threshold=threshold,
        window_minutes=window_minutes,
        candles=candles,
        timeframe=timeframe,
        coin=None if coin is None else coin.upper(),
    )


def conditions_from_payload(items: object) -> tuple[MarketCondition, ...]:
    """Inverse of ``to_payload`` for a stored row. Raises ValueError on anything odd."""

    if items is None:
        return ()
    if not isinstance(items, list) or len(items) > MAX_CONDITIONS:
        raise ValueError("market conditions payload")
    out: list[MarketCondition] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("market condition payload")
        threshold = item.get("threshold")
        built = build_condition(
            MarketConditionKind(item["kind"]),
            str(item["comparator"]),
            threshold=None if threshold is None else Decimal(str(threshold)),
            window_minutes=_opt_int(item.get("window_minutes")),
            candles=_opt_int(item.get("candles")),
            timeframe=item.get("timeframe"),
            coin=item.get("coin"),
        )
        if isinstance(built, str):
            raise ValueError(built)
        out.append(built)
    return tuple(out)


def _opt_int(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("integer field")
    return value


# ------------------------------------------------------------------ words

_NAMES = {
    MarketConditionKind.FUNDING: "funding",
    MarketConditionKind.OPEN_INTEREST: "open interest",
    MarketConditionKind.LONG_SHORT: "long/short ratio",
    MarketConditionKind.CVD: "CVD",
    MarketConditionKind.LIQUIDATIONS: "liquidations",
}


def describe(condition: MarketCondition) -> str:
    """Plain words for the armed reply and the app card."""

    kind, comp, value = condition.kind, condition.comparator, condition.threshold
    if kind is MarketConditionKind.FUNDING:
        assert value is not None
        if value == 0:
            return "funding is negative" if comp == "below" else "funding is positive"
        return f"funding {comp} {_pct(value)}"
    if kind is MarketConditionKind.OPEN_INTEREST:
        window = _window(condition.window_minutes or DEFAULT_OI_WINDOW_MINUTES)
        if value is None:
            return f"open interest {comp} over the last {window}"
        verb = "up" if comp == "rising" else "down"
        return f"open interest {verb} at least {_pct(value)} over the last {window}"
    if kind is MarketConditionKind.LONG_SHORT:
        return f"long/short ratio {comp} {_plain(value)}"
    pressure = "buy pressure" if comp == "rising" else "sell pressure"
    return (
        f"{pressure} (CVD {comp}) over the last {condition.candles} {condition.timeframe} candles"
    )


def describe_all(conditions: Sequence[MarketCondition]) -> list[str]:
    return [describe(condition) for condition in conditions]


def describe_payload(items: object) -> list[str]:
    try:
        return describe_all(conditions_from_payload(items))
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return []


def _window(minutes: int) -> str:
    return f"{minutes // 60}h" if minutes % 60 == 0 else f"{minutes}m"


def _plain(value: Decimal | None) -> str:
    return "?" if value is None else format(value.normalize(), "f")


def _pct(value: Decimal) -> str:
    return f"{_plain(value)}%"


# ------------------------------------------------------------------ grammar (minimal)

# Phrases that would otherwise read as a side or a list ("long/short ratio",
# "long liquidations", "buy pressure"). Applied by the parser before side detection.
_PROTECT = (
    (
        re.compile(r"(?<!\w)(?:long\s*/\s*short|long[\s-]+short|l\s*/\s*s|ls)\s+ratio(?!\w)"),
        "lsratio",
    ),
    (
        re.compile(
            r"(?<!\w)(?:(?:large|big|huge)\s+)?(long|short)s?\s+"
            r"(?:liquidations?|liqs?|(?:getting\s+|being\s+)?liquidated|rekt)(?!\w)"
        ),
        r"\1liqs",
    ),
    (re.compile(r"(?<!\w)buy\s*(?:/|-|\s)\s*sell\s+pressure(?!\w)"), "bspressure"),
    (re.compile(r"(?<!\w)buy(?:ing)?\s+pressure(?!\w)"), "buypressure"),
    (re.compile(r"(?<!\w)sell(?:ing)?\s+pressure(?!\w)"), "sellpressure"),
)


def protect_phrases(text: str) -> str:
    """Lower-case text with data phrases folded into single tokens."""

    for pattern, replacement in _PROTECT:
        text = pattern.sub(replacement, text)
    return text


_LEAD = r"(?<![\w.-])(?:(?:only\s+)?(?:if|when|while|and|with)\s+)?(?:the\s+)?"
_IS = r"(?:\s+(?:is|are|stays?|remains?|turns?|goes))?"
_NUM = r"(?P<value>[-+]?\d+(?:\.\d+)?)\s*%?(?![\w.])"
_BELOW = r"below|under|less\s+than|<"
_ABOVE = r"above|over|more\s+than|greater\s+than|>"
_UP = r"rising|rises|up|increasing|growing|climbing"
_DOWN = r"falling|falls|down|dropping|decreasing|declining"
_WINDOW = (
    r"(?:\s+(?:over|in|across|within)?\s*(?:the\s+)?(?:last|past)?\s*"
    r"(?:(?P<wn>\d{1,3})\s*(?P<wu>m|mins?|minutes?|h|hrs?|hours?)|(?P<wh>hour)))?(?![\w.])"
)
_CANDLES = (
    r"(?:\s+(?:over|in|across|for)?\s*(?:the\s+)?(?:last|past)?\s*(?P<n>\d{1,2})\s*"
    r"(?P<tf>1m|5m|15m|1h)?\s*(?:candles?|bars?))?(?![\w.])"
)

_FUNDING_SIGN = re.compile(
    _LEAD + r"(?:funding(?:\s+rate)?" + _IS + r"\s+(?P<a>negative|positive)|"
    r"(?P<b>negative|positive)\s+funding(?:\s+rate)?)(?!\w)"
)
_FUNDING_CMP = re.compile(
    _LEAD
    + r"funding(?:\s+rate)?"
    + _IS
    + rf"\s+(?:(?P<below>{_BELOW})|(?P<above>{_ABOVE}))\s*"
    + _NUM
)
_OI = re.compile(
    _LEAD + r"(?:oi|open\s+interest)" + _IS + rf"\s+(?:(?P<up>{_UP})|(?P<down>{_DOWN}))"
    r"(?:\s+(?:by\s+)?(?:at\s+least\s+)?(?P<pct>\d+(?:\.\d+)?)\s*%)?" + _WINDOW
)
_LS = re.compile(
    _LEAD + r"lsratio" + _IS + rf"\s+(?:(?P<below>{_BELOW})|(?P<above>{_ABOVE}))\s*"
    r"(?P<value>\d+(?:\.\d+)?)(?![\w.])"
)
_CVD = re.compile(
    _LEAD
    + r"(?P<word>cvd|bspressure|buypressure|sellpressure)"
    + _IS
    + rf"(?:\s+(?:(?P<up>{_UP}|positive|building)|(?P<down>{_DOWN}|negative|fading)))?"
    + _CANDLES
)
_LIQUIDATIONS = re.compile(r"(?<!\w)(?:longliqs|shortliqs|liquidations?|liqs?|liquidated)(?!\w)")
DATA_WORDS = re.compile(
    r"(?<!\w)(?:funding|oi|open\s+interest|lsratio|cvd|bspressure|buypressure|sellpressure|"
    r"longliqs|shortliqs|liquidations?)(?!\w)"
)


def extract(text: str) -> tuple[tuple[MarketCondition, ...], str] | str:
    """Data conditions found in normalized text, and the text without them.

    Returns the reason in plain words when a data phrase is there but unusable.
    """

    if _LIQUIDATIONS.search(text):
        return LIQUIDATIONS_UNSUPPORTED
    found: list[MarketCondition | str] = []

    def take(pattern: re.Pattern[str], build: Any) -> None:
        nonlocal text
        for match in list(pattern.finditer(text)):
            found.append(build(match))
        text = pattern.sub(" ", text)

    take(_FUNDING_SIGN, _funding_sign)
    take(_FUNDING_CMP, _funding_cmp)
    take(_OI, _open_interest)
    take(_LS, _long_short)
    take(_CVD, _cvd)
    errors = [item for item in found if isinstance(item, str)]
    if errors:
        return errors[0]
    conditions = tuple(item for item in found if isinstance(item, MarketCondition))
    if DATA_WORDS.search(text):
        return (
            "I couldn't read that exchange-data condition. Try 'if funding is negative', "
            "'if OI rising 2% over 1h', 'if long/short ratio below 1.2' or 'if CVD rising "
            "over 3 candles'."
        )
    kinds = [c.kind for c in conditions]
    if len(set(kinds)) != len(kinds):
        return "Give each exchange-data condition once."
    if len(conditions) > MAX_CONDITIONS:
        return f"At most {MAX_CONDITIONS} exchange-data conditions."
    return conditions, text


def _decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def _funding_sign(match: re.Match[str]) -> MarketCondition | str:
    word = match.group("a") or match.group("b")
    comparator = "below" if word == "negative" else "above"
    return build_condition(MarketConditionKind.FUNDING, comparator, threshold=Decimal(0))


def _funding_cmp(match: re.Match[str]) -> MarketCondition | str:
    comparator = "below" if match.group("below") else "above"
    return build_condition(
        MarketConditionKind.FUNDING, comparator, threshold=_decimal(match.group("value"))
    )


def _open_interest(match: re.Match[str]) -> MarketCondition | str:
    minutes: int | None = None
    if match.group("wh"):
        minutes = 60
    elif match.group("wn"):
        amount = int(match.group("wn"))
        minutes = amount * 60 if match.group("wu").startswith("h") else amount
    pct = match.group("pct")
    return build_condition(
        MarketConditionKind.OPEN_INTEREST,
        "rising" if match.group("up") else "falling",
        threshold=None if pct is None else _decimal(pct),
        window_minutes=minutes,
    )


def _long_short(match: re.Match[str]) -> MarketCondition | str:
    return build_condition(
        MarketConditionKind.LONG_SHORT,
        "below" if match.group("below") else "above",
        threshold=_decimal(match.group("value")),
    )


def _cvd(match: re.Match[str]) -> MarketCondition | str:
    word = match.group("word")
    up, down = bool(match.group("up")), bool(match.group("down"))
    if word in {"cvd", "bspressure"}:
        if not (up or down):
            return "Say whether CVD should be rising or falling."
        rising = up
    else:  # "buy pressure" means net buying unless it is said to be falling
        rising = (word == "buypressure") != down
    n = match.group("n")
    return build_condition(
        MarketConditionKind.CVD,
        "rising" if rising else "falling",
        candles=None if n is None else int(n),
        timeframe=match.group("tf"),
    )


# ------------------------------------------------------------------ typed model input


class LlmMarketCondition(BaseModel):
    """Strict schema a model fills for one data condition (trade or alert intents)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["funding", "open_interest_change", "long_short_ratio", "cvd", "liquidations"]
    comparator: Literal["below", "above", "rising", "falling"]
    threshold: str | None = Field(max_length=12)
    window_minutes: int | None = Field(ge=5, le=720)
    candles: int | None = Field(ge=1, le=50)
    timeframe: Literal["1m", "5m", "15m", "1h"] | None


_SIGNED = re.compile(r"^-?\d{1,6}(?:\.\d{1,8})?$")


def condition_from_llm(
    item: LlmMarketCondition, *, message: str, numbers: set[Decimal]
) -> MarketCondition | str:
    """Check every field against the owner's own message before building one.

    ``message`` is the normalized, protected text (``parser.normalized_text``);
    ``numbers`` every number written in it. The metric must be named in the
    message, every number must be one the owner wrote (a negative one with its
    minus sign), and a zero funding threshold needs "negative"/"positive"/"0".
    """

    kind = MarketConditionKind(item.kind)
    if kind is MarketConditionKind.LIQUIDATIONS:
        return LIQUIDATIONS_UNSUPPORTED
    if not _NAMED[kind].search(message):
        return "That exchange-data condition is not in your message."
    threshold: Decimal | None = None
    if item.threshold is not None:
        raw = item.threshold.strip()
        if not _SIGNED.match(raw):
            return "I couldn't match the numbers to your message."
        threshold = Decimal(raw)
        magnitude = abs(threshold).normalize()
        zero_word = re.search(r"(?<!\w)(?:negative|positive|zero)(?!\w)", message)
        if threshold == 0:
            if not (zero_word or Decimal(0) in numbers):
                return "I couldn't match the numbers to your message."
        elif magnitude not in numbers or (
            threshold < 0 and not re.search(rf"-\s*{re.escape(str(magnitude))}", message)
        ):
            return "I couldn't match the numbers to your message."
    for count in (item.candles, item.window_minutes):
        if count is not None and not _written(count, numbers):
            return "I couldn't match the numbers to your message."
    if not _direction_matches(kind, item.comparator, message):
        return "I couldn't match the direction (above/below, rising/falling) to your message."
    return build_condition(
        kind,
        item.comparator,
        threshold=threshold,
        window_minutes=item.window_minutes,
        candles=item.candles,
        timeframe=item.timeframe,
    )


_CLAUSE_SPLIT = re.compile(r"[,;.&]|(?<!\w)(?:and|but|if|when|while|then|only|with)(?!\w)")
_UP = (
    r"above|over|higher|greater|more|positive|bullish|up|rising|rises?|increas\w*|grow\w*"
    r"|buy|buying|buypressure"
)
_DOWN = (
    r"below|under|lower|less|negative|bearish|down|falling|falls?|drop\w*|declin\w*|decreas\w*"
    r"|shrink\w*|sell|selling|sellpressure"
)
_UP_RE = re.compile(rf"(?<!\w)(?:{_UP})(?!\w)|>")
_DOWN_RE = re.compile(rf"(?<!\w)(?:{_DOWN})(?!\w)|<")
# "over the last 1h" is a window, not a direction, for the change/flow metrics.
_WINDOW_OVER = re.compile(r"(?<!\w)over\s+(?:the\s+)?(?:last|past|next)(?!\w)")


def _direction_matches(kind: MarketConditionKind, comparator: str, message: str) -> bool:
    """The owner's words about THIS metric must not say the opposite direction.

    Looks only at the clause that names the metric (split at "and", "if", commas...),
    so "buy ETH only if funding is negative" does not read "buy" as a direction.
    A clause with no direction word at all (the number carries it) is not refused.
    """

    clauses = [c for c in _CLAUSE_SPLIT.split(message) if _NAMED[kind].search(c)]
    text = " ".join(clauses) if clauses else message
    if kind is not MarketConditionKind.FUNDING and kind is not MarketConditionKind.LONG_SHORT:
        text = _WINDOW_OVER.sub(" ", text)
    up = bool(_UP_RE.search(text))
    down = bool(_DOWN_RE.search(text))
    wants_up = comparator in {"above", "rising"}
    return (up if wants_up else down) or not (up or down)


def _written(count: int, numbers: set[Decimal]) -> bool:
    """A window in minutes may be written in hours (``1h`` for 60)."""

    if Decimal(count) in numbers:
        return True
    return count % 60 == 0 and Decimal(count // 60) in numbers


_NAMED = {
    MarketConditionKind.FUNDING: re.compile(r"(?<!\w)funding(?!\w)"),
    MarketConditionKind.OPEN_INTEREST: re.compile(r"(?<!\w)(?:oi|open\s+interest)(?!\w)"),
    MarketConditionKind.LONG_SHORT: re.compile(r"(?<!\w)lsratio(?!\w)"),
    MarketConditionKind.CVD: re.compile(
        r"(?<!\w)(?:cvd|bspressure|buypressure|sellpressure|net\s+(?:buying|selling))(?!\w)"
    ),
}


# ------------------------------------------------------------------ evaluation


@dataclass(frozen=True, slots=True)
class Point:
    at: datetime
    value: Decimal


@dataclass(frozen=True, slots=True)
class FlowCandle:
    """One closed candle's volume and the part bought by takers (base units)."""

    open_time: datetime
    close_time: datetime
    volume: Decimal
    taker_buy: Decimal


@dataclass(frozen=True, slots=True)
class MarketSnapshot:
    """One coin's exchange data from ONE venue, with when each piece was observed."""

    coin: str
    venue: str  # "binance" | "bybit"
    fetched_at: datetime
    funding: Point | None = None  # percent per settlement
    open_interest: tuple[Point, ...] = ()  # 5-minute grid, oldest first
    long_short: Point | None = None
    flows: Mapping[str, tuple[FlowCandle, ...]] = field(default_factory=dict)
    # Why a metric is missing from this venue's answer (kind value -> plain words).
    unavailable: Mapping[str, str] = field(default_factory=dict)


VENUE_NAMES = {"binance": "Binance USD-M", "bybit": "Bybit (failover)"}


@dataclass(frozen=True, slots=True)
class ConditionResult:
    condition: MarketCondition
    passed: bool | None  # None: no fresh data
    words: str


@dataclass(frozen=True, slots=True)
class DataCheck:
    met: bool
    reason: str  # data_met | data_not_met | data_unavailable
    results: tuple[ConditionResult, ...]
    source: str = ""

    def text(self) -> str:
        lines = [f"{_mark(r.passed)} {r.words}" for r in self.results]
        if self.source:
            lines.append(f"Data: {self.source}")
        return "\n".join(lines)


def _mark(passed: bool | None) -> str:
    return "✓" if passed else ("✗" if passed is False else "?")


def check(
    conditions: Sequence[MarketCondition],
    snapshot: MarketSnapshot | None,
    *,
    now: datetime,
    unavailable_reason: str = "no exchange data yet",
) -> DataCheck:
    """All conditions on one snapshot. Any missing or stale input -> not met."""

    if snapshot is not None and now - snapshot.fetched_at > SNAPSHOT_MAX_AGE:
        unavailable_reason = "exchange data is stale (last read over 5 minutes ago)"
        snapshot = None
    results = tuple(
        ConditionResult(c, None, f"{describe(c)}: {unavailable_reason}")
        if snapshot is None
        else _check_one(c, snapshot, now)
        for c in conditions
    )
    if any(r.passed is None for r in results):
        reason = "data_unavailable"
    elif all(r.passed for r in results):
        reason = "data_met"
    else:
        reason = "data_not_met"
    source = ""
    if snapshot is not None:
        age = max(0, int((now - snapshot.fetched_at).total_seconds()))
        source = f"{VENUE_NAMES.get(snapshot.venue, snapshot.venue)}, read {age} s ago"
    return DataCheck(met=reason == "data_met", reason=reason, results=results, source=source)


def _check_one(c: MarketCondition, snap: MarketSnapshot, now: datetime) -> ConditionResult:
    missing = snap.unavailable.get(c.kind.value)
    if missing:
        return ConditionResult(c, None, f"{describe(c)}: {missing}")
    if c.kind is MarketConditionKind.FUNDING:
        return _funding(c, snap.funding, now)
    if c.kind is MarketConditionKind.OPEN_INTEREST:
        return _oi(c, snap.open_interest, now)
    if c.kind is MarketConditionKind.LONG_SHORT:
        return _ls(c, snap.long_short, now)
    flows = snap.flows.get(c.timeframe or DEFAULT_CVD_TIMEFRAME, ())
    return _flow(c, flows, snap.coin, now, snap.fetched_at)


def _stale(c: MarketCondition, what: str) -> ConditionResult:
    return ConditionResult(c, None, f"{describe(c)}: {what}")


def _funding(c: MarketCondition, point: Point | None, now: datetime) -> ConditionResult:
    if point is None or now - point.at > FUNDING_MAX_AGE:
        return _stale(c, "no fresh funding rate")
    assert c.threshold is not None
    rate = point.value
    passed = rate < c.threshold if c.comparator == "below" else rate > c.threshold
    shown = f"{rate.quantize(Decimal('0.0001')):+}%"
    return ConditionResult(c, passed, f"funding {shown} (needed {_needed(c)})")


def _needed(c: MarketCondition) -> str:
    if c.kind is MarketConditionKind.FUNDING:
        assert c.threshold is not None
        return f"{c.comparator} {_pct(c.threshold)}"
    return f"{c.comparator} {_plain(c.threshold)}"


def open_interest_change(
    points: Sequence[Point], window_minutes: int
) -> tuple[Decimal, Point, Point] | None:
    """Percent change from the point ``window`` before the latest one, on the grid."""

    if not points:
        return None
    latest = points[-1]
    target = latest.at - timedelta(minutes=window_minutes)
    base = next((p for p in points if p.at == target), None)
    if base is None or base.value <= 0:
        return None
    return (latest.value - base.value) / base.value * 100, base, latest


def _oi(c: MarketCondition, points: Sequence[Point], now: datetime) -> ConditionResult:
    window = c.window_minutes or DEFAULT_OI_WINDOW_MINUTES
    if not points or now - points[-1].at > HISTORY_MAX_AGE:
        return _stale(c, "no fresh open interest")
    change = open_interest_change(points, window)
    if change is None:
        return _stale(c, f"not enough open interest history for {_window(window)}")
    pct, _, _ = change
    floor = c.threshold if c.threshold is not None else Decimal(0)
    if c.comparator == "rising":
        passed = pct >= floor if c.threshold is not None else pct > 0
    else:
        passed = pct <= -floor if c.threshold is not None else pct < 0
    shown = f"{pct.quantize(Decimal('0.01')):+}%"
    return ConditionResult(
        c, passed, f"open interest {shown} over {_window(window)} (needed {_oi_needed(c)})"
    )


def _oi_needed(c: MarketCondition) -> str:
    if c.threshold is None:
        return c.comparator
    sign = "+" if c.comparator == "rising" else "-"
    return f"{sign}{_pct(c.threshold)} or more"


def _ls(c: MarketCondition, point: Point | None, now: datetime) -> ConditionResult:
    if point is None or now - point.at > HISTORY_MAX_AGE:
        return _stale(c, "no fresh long/short ratio")
    assert c.threshold is not None
    ratio = point.value
    passed = ratio < c.threshold if c.comparator == "below" else ratio > c.threshold
    shown = ratio.quantize(Decimal("0.01"))
    return ConditionResult(c, passed, f"long/short ratio {shown} (needed {_needed(c)})")


def cvd_delta(candles: Sequence[FlowCandle]) -> Decimal:
    """Taker buy minus taker sell volume: sum of (2 x taker buy - volume)."""

    return sum((2 * k.taker_buy - k.volume for k in candles), Decimal(0))


def _flow(
    c: MarketCondition,
    candles: Sequence[FlowCandle],
    coin: str,
    now: datetime,
    fetched_at: datetime,
) -> ConditionResult:
    timeframe = c.timeframe or DEFAULT_CVD_TIMEFRAME
    n = c.candles or DEFAULT_CVD_CANDLES
    # Closed AT FETCH TIME: a candle still forming when the rows were read holds a
    # partial volume forever in the cache, even once its close time has passed.
    closed = [k for k in candles if k.close_time <= fetched_at]
    step = timedelta(minutes=FLOW_TIMEFRAME_MINUTES[timeframe])
    if not closed or now - closed[-1].close_time > step + FLOW_GRACE:
        return _stale(c, "no fresh candles")
    if len(closed) < n:
        return _stale(c, f"only {len(closed)} closed {timeframe} candles")
    window = closed[-n:]
    delta = cvd_delta(window)
    passed = delta > 0 if c.comparator == "rising" else delta < 0
    bought = window_share(window)
    share = "" if bought <= 0 else f", takers bought {bought * 100:.0f}%"
    shown = f"{delta.quantize(Decimal('0.001')).normalize():+f}"
    return ConditionResult(
        c,
        passed,
        f"CVD {shown} {coin} over the last {n} {timeframe} candles{share} (needed {c.comparator})",
    )


def window_share(candles: Sequence[FlowCandle]) -> Decimal:
    total = sum((k.volume for k in candles), Decimal(0))
    bought = sum((k.taker_buy for k in candles), Decimal(0))
    return Decimal(0) if total <= 0 else bought / total


@dataclass(frozen=True, slots=True)
class Needs:
    """What one coin's snapshot must hold for every tracked condition."""

    funding: bool = False
    oi_points: int = 0
    long_short: bool = False
    flows: tuple[tuple[str, int], ...] = ()  # (timeframe, candles)

    @property
    def empty(self) -> bool:
        return not (self.funding or self.oi_points or self.long_short or self.flows)


def needs_for(conditions: Sequence[MarketCondition]) -> Needs:
    funding = long_short = False
    oi_points = 0
    flows: dict[str, int] = {}
    for c in conditions:
        if c.kind is MarketConditionKind.FUNDING:
            funding = True
        elif c.kind is MarketConditionKind.OPEN_INTEREST:
            window = c.window_minutes or DEFAULT_OI_WINDOW_MINUTES
            oi_points = max(oi_points, window // OI_STEP_MINUTES + 1)
        elif c.kind is MarketConditionKind.LONG_SHORT:
            long_short = True
        elif c.kind is MarketConditionKind.CVD:
            tf = c.timeframe or DEFAULT_CVD_TIMEFRAME
            flows[tf] = max(flows.get(tf, 0), c.candles or DEFAULT_CVD_CANDLES)
    return Needs(funding, oi_points, long_short, tuple(sorted(flows.items())))


def merge_needs(items: Sequence[Needs]) -> Needs:
    flows: dict[str, int] = {}
    for item in items:
        for tf, n in item.flows:
            flows[tf] = max(flows.get(tf, 0), n)
    return Needs(
        funding=any(i.funding for i in items),
        oi_points=max((i.oi_points for i in items), default=0),
        long_short=any(i.long_short for i in items),
        flows=tuple(sorted(flows.items())),
    )


def covers(snapshot: MarketSnapshot, needs: Needs) -> bool:
    """The snapshot answered (with data or a reason) everything ``needs`` asks."""

    def answered(kind: MarketConditionKind, present: bool) -> bool:
        return present or kind.value in snapshot.unavailable

    if needs.funding and not answered(MarketConditionKind.FUNDING, snapshot.funding is not None):
        return False
    if needs.oi_points and not answered(
        MarketConditionKind.OPEN_INTEREST, len(snapshot.open_interest) >= needs.oi_points
    ):
        return False
    if needs.long_short and not answered(
        MarketConditionKind.LONG_SHORT, snapshot.long_short is not None
    ):
        return False
    for tf, n in needs.flows:
        if not answered(MarketConditionKind.CVD, len(snapshot.flows.get(tf, ())) >= n):
            return False
    return True
