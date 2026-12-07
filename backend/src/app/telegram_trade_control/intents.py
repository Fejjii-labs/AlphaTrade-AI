"""Typed trade-control intents: what the owner can ask about an open trade.

Each intent is a name, a strict argument model, a one-line description and a handler
taking the parsed arguments (no free text). The exact-command grammar (``commands``)
and the LLM-first Telegram brain both produce these; the handler checks everything
again (owner, demo scope, the trade, the price), so a model's arguments are never
trusted on their own.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, field_validator

if TYPE_CHECKING:
    from app.telegram_trade_control.service import ControlReply, TradeControlService

_COIN_PATTERN = r"^[A-Z0-9]{2,12}$"


def _coin(value: object) -> object:
    if isinstance(value, str):
        token = value.strip().upper()
        for suffix in ("-USDT-SWAP", "-USDT", "/USDT", "USDT", "-PERP", "PERP"):
            if token.endswith(suffix) and len(token) > len(suffix):
                return token[: -len(suffix)]
        return token
    return value


class CloseTradeArgs(BaseModel):
    """Close an open bot trade now. ``coin`` None closes every open bot trade."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    coin: str | None = Field(default=None, pattern=_COIN_PATTERN)
    # Share of the position to close: 1 = all. Anything below 1 is refused for now
    # (a ladder's targets are sized for the whole position; plan A3).
    fraction: Decimal = Field(default=Decimal("1"), gt=0, le=1)

    _norm = field_validator("coin", mode="before")(_coin)


class CloseAtLevelArgs(BaseModel):
    """Close an open bot trade when the price reaches ``level`` (None cancels it)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    coin: str = Field(pattern=_COIN_PATTERN)
    level: Decimal | None = Field(default=None, gt=0)

    _norm = field_validator("coin", mode="before")(_coin)


class MoveStopArgs(BaseModel):
    """Move an open bot trade's stop to ``stop``, or to break-even. Tightens only."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    coin: str = Field(pattern=_COIN_PATTERN)
    stop: Decimal | None = Field(default=None, gt=0)
    breakeven: bool = False

    _norm = field_validator("coin", mode="before")(_coin)


Handler = Callable[["TradeControlService", BaseModel, str | None], "ControlReply"]


@dataclass(frozen=True, slots=True)
class IntentSpec:
    name: str
    args: type[BaseModel]
    description: str
    handler: Handler


def _close(service: TradeControlService, args: BaseModel, source_key: str | None) -> ControlReply:
    assert isinstance(args, CloseTradeArgs)
    return service.close_trade(args, source_key=source_key)


def _close_at(
    service: TradeControlService, args: BaseModel, source_key: str | None
) -> ControlReply:
    assert isinstance(args, CloseAtLevelArgs)
    return service.close_at_level(args, source_key=source_key)


def _move_stop(
    service: TradeControlService, args: BaseModel, source_key: str | None
) -> ControlReply:
    assert isinstance(args, MoveStopArgs)
    return service.move_stop(args, source_key=source_key)


TRADE_CONTROL_INTENTS: tuple[IntentSpec, ...] = (
    IntentSpec(
        "close_trade",
        CloseTradeArgs,
        "Close an open bot trade on a coin now (or every open bot trade when no coin); "
        "fraction 1 = the whole position.",
        _close,
    ),
    IntentSpec(
        "close_trade_at_level",
        CloseAtLevelArgs,
        "Close an open bot trade on a coin when the price reaches a level "
        "(no level cancels the pending close-at-level).",
        _close_at,
    ),
    IntentSpec(
        "move_stop",
        MoveStopArgs,
        "Move an open bot trade's stop to a price or to break-even; only ever tightens.",
        _move_stop,
    ),
)
INTENTS_BY_NAME = {spec.name: spec for spec in TRADE_CONTROL_INTENTS}
