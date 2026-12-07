"""Exact trade-control commands (fast path); everything else is left for the agent."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.telegram_trade_control.commands import read_command
from app.telegram_trade_control.intents import CloseAtLevelArgs, CloseTradeArgs, MoveStopArgs

D = Decimal
C, A, M = CloseTradeArgs, CloseAtLevelArgs, MoveStopArgs


@pytest.mark.parametrize(
    ("text", "intent", "args"),
    [
        ("close ETH", "close_trade", C(coin="ETH")),
        ("close ETH now", "close_trade", C(coin="ETH")),
        ("Close eth now.", "close_trade", C(coin="ETH")),
        ("close my ETH trade now", "close_trade", C(coin="ETH")),
        ("close ETH immediately", "close_trade", C(coin="ETH")),
        ("close ETHUSDT at market", "close_trade", C(coin="ETH")),
        ("close 1000pepe", "close_trade", C(coin="1000PEPE")),
        ("close all", "close_trade", C()),
        ("close all trades now", "close_trade", C()),
        ("close everything", "close_trade", C()),
        ("close half ETH", "close_trade", C(coin="ETH", fraction=D("0.5"))),
        ("close half of my ETH position", "close_trade", C(coin="ETH", fraction=D("0.5"))),
        ("close 50% of ETH", "close_trade", C(coin="ETH", fraction=D("0.5"))),
        ("close 25 % sol", "close_trade", C(coin="SOL", fraction=D("0.25"))),
        ("close ETH at 3,250", "close_trade_at_level", A(coin="ETH", level=D("3250"))),
        ("close ETH @3250.5", "close_trade_at_level", A(coin="ETH", level=D("3250.5"))),
        ("close BTC at 98.5k", "close_trade_at_level", A(coin="BTC", level=D("98500"))),
        ("close my SOL trade at 182", "close_trade_at_level", A(coin="SOL", level=D("182"))),
        ("cancel close ETH", "close_trade_at_level", A(coin="ETH")),
        ("move ETH stop to 3120", "move_stop", M(coin="ETH", stop=D("3120"))),
        ("ETH stop 3120", "move_stop", M(coin="ETH", stop=D("3120"))),
        ("eth sl to 3,120.5", "move_stop", M(coin="ETH", stop=D("3120.5"))),
        ("move the stop on ETH to 3120", "move_stop", M(coin="ETH", stop=D("3120"))),
        ("move ETH stop to break-even", "move_stop", M(coin="ETH", breakeven=True)),
        ("move ETH stop to BE", "move_stop", M(coin="ETH", breakeven=True)),
        ("ETH stop to breakeven", "move_stop", M(coin="ETH", breakeven=True)),
        ("move stop on SOL to entry", "move_stop", M(coin="SOL", breakeven=True)),
    ],
)  # fmt: skip
def test_exact_commands(text: str, intent: str, args: object) -> None:
    assert read_command(text) == (intent, args)


@pytest.mark.parametrize(
    "text",
    [
        "close ETH?",
        "should I close ETH?",
        "should I close ETH",
        "closing thoughts on ETH",
        "close it",
        "close the trade",
        "close that trade now",  # which trade: the brain asks
        "I closed ETH yesterday",
        "close ETH at 3250 and open SOL",
        "close ETH at",
        "close ETH at -5",
        "close 0% ETH",
        "close 150% ETH",
        "move ETH stop",
        "move the stop up",
        "long ETH now sl 3120",
        "ETH stop looks too tight",
        "what's my ETH stop",
        "",
    ],
)
def test_chat_and_ambiguous_messages_are_not_claimed(text: str) -> None:
    assert read_command(text) is None
