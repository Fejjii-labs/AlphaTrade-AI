"""Structured Telegram trade instructions. Pure values; no IO.

The parser (deterministic grammar, or later the LLM fallback) produces these;
``validation`` is the only path from a parsed instruction to an armed one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from app.telegram_trade_instructions.market_conditions import MarketCondition


class Side(StrEnum):
    LONG = "long"
    SHORT = "short"


class EntryKind(StrEnum):
    """``now`` enters at market; ``level`` waits for the price to reach a level."""

    NOW = "now"
    LEVEL = "level"


class RiskKind(StrEnum):
    DEFAULT = "default"  # the configured risk per trade
    R_FRACTION = "r_fraction"  # a fraction of the configured risk (0 < x <= 1)
    USD = "usd"  # a dollar cap, never above the configured risk in dollars


CANDLE_TIMEFRAMES: tuple[str, ...] = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h")


@dataclass(frozen=True, slots=True)
class RiskSpec:
    kind: RiskKind = RiskKind.DEFAULT
    value: Decimal | None = None


@dataclass(frozen=True, slots=True)
class ExpirySpec:
    """``end_of_day`` (UTC) or a duration from the moment the instruction is armed."""

    end_of_day: bool = True
    duration: timedelta | None = None


@dataclass(frozen=True, slots=True)
class Conditions:
    """Extra conditions evaluated on our own candle feed (phase 2).

    ``volume_slows``: recent volume is below a fraction of the prior average.
    ``no_spike``: a counter-trend entry is blocked while the latest move is a pump
    (for a short) or a dump (for a long) larger than a multiple of ATR.
    ``close_timeframe``/``close_direction``: wait for a closed candle of that
    timeframe beyond the level.
    ``raw`` (``instant`` / ``limit`` in the message): rest the plain trigger order
    on BloFin with no guards, for the fastest fill.
    ``data``: exchange-data conditions (funding, open interest, long/short ratio,
    CVD; ``market_conditions``), checked at the same candle closes.
    """

    volume_slows: bool = False
    no_spike: bool = False
    close_timeframe: str | None = None
    close_direction: str | None = None  # "above" | "below"
    raw: bool = False
    data: tuple[MarketCondition, ...] = ()

    @property
    def candle_any(self) -> bool:
        return self.volume_slows or self.no_spike or self.close_timeframe is not None

    @property
    def any(self) -> bool:
        return self.candle_any or bool(self.data)


@dataclass(frozen=True, slots=True)
class TradeInstruction:
    side: Side
    coin: str  # upper-case base asset, e.g. "ETH"
    kind: EntryKind
    stop: Decimal
    level: Decimal | None = None
    targets: tuple[Decimal, ...] = ()
    risk: RiskSpec = field(default_factory=RiskSpec)
    expiry: ExpirySpec = field(default_factory=ExpirySpec)
    conditions: Conditions = field(default_factory=Conditions)

    @property
    def instrument(self) -> str:
        return f"{self.coin}-USDT"

    def to_payload(self) -> dict[str, object]:
        """JSON-safe form for the audit row (decimals as strings)."""

        duration = self.expiry.duration
        return {
            "side": self.side.value,
            "coin": self.coin,
            "kind": self.kind.value,
            "level": None if self.level is None else str(self.level),
            "stop": str(self.stop),
            "targets": [str(t) for t in self.targets],
            "risk": {
                "kind": self.risk.kind.value,
                "value": None if self.risk.value is None else str(self.risk.value),
            },
            "expiry": {
                "end_of_day": self.expiry.end_of_day,
                "seconds": None if duration is None else int(duration.total_seconds()),
            },
            "conditions": {
                "volume_slows": self.conditions.volume_slows,
                "no_spike": self.conditions.no_spike,
                "close_timeframe": self.conditions.close_timeframe,
                "close_direction": self.conditions.close_direction,
                "raw": self.conditions.raw,
                "data": [c.to_payload() for c in self.conditions.data],
            },
        }


@dataclass(frozen=True, slots=True)
class ListCommand:
    pass


@dataclass(frozen=True, slots=True)
class CancelCommand:
    """``coin`` None means every open one. ``scope``: ``all`` (trades and alerts),
    ``alerts`` (alerts only) or ``trades`` (trade instructions only)."""

    coin: str | None = None
    scope: Literal["all", "alerts", "trades"] = "all"


@dataclass(frozen=True, slots=True)
class NeedsInput:
    """An instruction-shaped message missing one piece. Nothing is armed."""

    missing: str  # "stop" | "coin" | "side" | "entry" | "unreadable" | ...
    detail: str = ""


@dataclass(frozen=True, slots=True)
class NotAnInstruction:
    """Ordinary chat; it goes to the agent as before."""


ParseOutcome = TradeInstruction | ListCommand | CancelCommand | NeedsInput | NotAnInstruction
