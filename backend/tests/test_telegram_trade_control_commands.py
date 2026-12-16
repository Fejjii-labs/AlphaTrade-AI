"""Exact trade-control commands (fast path); everything else is left for the agent."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.telegram_trade_control.commands import read_command
from app.telegram_trade_control.intents import (
    CloseAtLevelArgs,
    CloseTradeArgs,
    MoveStopArgs,
    WhichCoinArgs,
)

D = Decimal
A, M = CloseAtLevelArgs, MoveStopArgs


def C(coin: str | None = None, fraction: Decimal = D(1), **kw: object) -> CloseTradeArgs:  # noqa: N802
    return CloseTradeArgs(coin=coin, fraction=fraction, **kw)  # type: ignore[arg-type]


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
        ("close all", "close_trade", C(all_trades=True)),
        ("close all trades now", "close_trade", C(all_trades=True)),
        ("close everything", "close_trade", C(all_trades=True)),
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
        "close that trade now",  # which trade: the brain asks
        "close foo",
        "close 98k",
        "at 3120",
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


@pytest.mark.parametrize(
    ("text", "action"),
    [
        ("move stop to be", "stop"),
        ("move sl to be", "stop"),
        ("move stop to 3120", "stop"),
        ("move the stop to break-even", "stop"),
        ("set stop to 3,120", "stop"),
        ("put the stop at 3120", "stop"),
        ("move it to be", "stop"),
        ("stop to be", "stop"),
        ("close it", "close"),
        ("close that", "close"),
        ("close this", "close"),
        ("close now", "close"),
        ("close one", "close"),
        ("close ONE", "close"),
        ("close half", "close"),
        ("close 50%", "close"),
        ("close the trade", "close"),
        ("close position now", "close"),
        ("close at 3250", "close_at"),
    ],
)
def test_a_word_is_never_read_as_a_coin(text: str, action: str) -> None:
    """ "move stop to be" is not MOVE; "close one/now/half" are not ONE/NOW/HALF: no coin
    was given, so the answer is a question, never a guess."""

    assert read_command(text) == ("which_coin", WhichCoinArgs(action=action))


@pytest.mark.parametrize(
    ("text", "coin"),
    [
        ("close eth", "ETH"),  # a common lower-case coin name
        ("close ETH", "ETH"),
        ("close ethusdt", "ETH"),
        ("close WIF", "WIF"),  # capitals
        ("close wif", "WIF"),
        ("close dogsusdt", "DOGS"),  # pair suffix
        ("close 1000pepe", "1000PEPE"),
        ("close NOT", "NOT"),
        ("move NOW stop to 5", None),  # NOW is a word even in capitals
    ],
)
def test_coin_rule_capitals_pair_or_common_lower_case_name(text: str, coin: str | None) -> None:
    read = read_command(text)
    if coin is None:
        assert read is None or read[0] == "which_coin"
        return
    assert read is not None and read[0] == "close_trade"
    assert read[1].coin == coin


def test_lower_case_unknown_tickers_need_capitals() -> None:
    assert read_command("close doge") is not None  # a common name
    assert read_command("close hook") is None  # an everyday word, not on the list
    assert read_command("close HOOK") is not None


def test_a_missing_coin_never_means_all() -> None:
    """Only the exact "close all" sets ``all_trades``; the typed intent refuses anything else."""

    assert read_command("close all") == ("close_trade", C(all_trades=True))
    for text in ("close", "close it", "close now", "close half"):
        read = read_command(text)
        assert read is not None and read[0] == "which_coin"
    with pytest.raises(ValueError):
        CloseTradeArgs(fraction=D(1))  # no coin, not all_trades
    with pytest.raises(ValueError):
        CloseTradeArgs.model_validate({"coin": None, "fraction": "1"})
    with pytest.raises(ValueError):
        CloseTradeArgs(coin="ETH")  # type: ignore[call-arg]  # the fraction must be stated
    with pytest.raises(ValueError):
        CloseTradeArgs(coin="ETH", all_trades=True, fraction=D(1))
    with pytest.raises(ValueError):
        CloseTradeArgs(all_trades=True, fraction=D("0.5"))
    assert CloseTradeArgs(all_trades=True, fraction=D(1)).coin is None
    # The LLM tool schema has no default for the fraction and says coin/all_trades.
    schema = CloseTradeArgs.model_json_schema()
    assert (
        "fraction" in schema["required"] and schema["properties"]["all_trades"]["default"] is False
    )


@pytest.mark.parametrize(
    "text",
    [
        "close half and move the stop to break-even",
        "close half of ETH and move the stop to break-even",
        "take a third off ETH and put the stop at 3150",
        "close 30% of SOL then move SOL stop to 140",
    ],
)
def test_a_message_with_two_orders_is_left_to_the_brain(text: str) -> None:
    """Several orders in one message are the conversation layer's job (ordered steps, each
    checked); the exact-command reader must not claim part of them."""

    assert read_command(text) is None
