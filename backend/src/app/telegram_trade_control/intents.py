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

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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
    """Close an open bot trade now: one coin, or every open bot trade only when the owner
    said so (``all_trades``). A missing coin never means "all"."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    coin: str | None = Field(default=None, pattern=_COIN_PATTERN)
    # True only for "close all": then no coin and the whole of each position.
    all_trades: bool = False
    # Share of the open position to close: 1 = all, below 1 = that share, rounded down to the
    # lot (the ladder step resizes the take-profits). Always stated (no default, so a model's
    # tool call must say it).
    fraction: Decimal = Field(gt=0, le=1)

    _norm = field_validator("coin", mode="before")(_coin)

    @model_validator(mode="after")
    def _one_target(self) -> CloseTradeArgs:
        if self.all_trades and (self.coin is not None or self.fraction != 1):
            raise ValueError("all_trades closes every trade whole: no coin, fraction 1")
        if not self.all_trades and self.coin is None:
            raise ValueError("a coin is required unless all_trades is true")
        return self


class WhichCoinArgs(BaseModel):
    """The owner gave an action with no coin ("close it", "move stop to be"): asks which."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: str = Field(default="close", pattern=r"^(close|close_at|stop)$")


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
        "Close an open bot trade on a coin now; set all_trades true (and no coin) only when the "
        "owner said to close all of them. A coin is required otherwise. fraction is required: "
        "1 = the whole position, below 1 = that share of it (half = 0.5).",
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


def _which_coin(
    service: TradeControlService, args: BaseModel, source_key: str | None
) -> ControlReply:
    assert isinstance(args, WhichCoinArgs)
    return service.which_coin(args)


# Not offered to a model: the exact-command reader's answer when no coin was given.
INTENTS_BY_NAME = {spec.name: spec for spec in TRADE_CONTROL_INTENTS} | {
    "which_coin": IntentSpec(
        "which_coin", WhichCoinArgs, "Ask which coin the owner means; changes nothing.", _which_coin
    )
}
