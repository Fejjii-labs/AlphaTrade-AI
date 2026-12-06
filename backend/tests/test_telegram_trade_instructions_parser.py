"""Deterministic grammar for Telegram trade instructions (plan 2026-12-06)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from app.telegram_trade_instructions.contracts import (
    CancelCommand,
    EntryKind,
    ListCommand,
    NeedsInput,
    NotAnInstruction,
    RiskKind,
    Side,
    TradeInstruction,
)
from app.telegram_trade_instructions.parser import claims, parse

D = Decimal


def _trade(text: str) -> TradeInstruction:
    result = parse(text)
    assert isinstance(result, TradeInstruction), result
    return result


@pytest.mark.parametrize(
    ("text", "side", "coin", "kind", "level", "stop"),
    [
        ("long ETH now sl 3120", Side.LONG, "ETH", EntryKind.NOW, None, D("3120")),
        ("long ETH now, stop 3120, 1R risk", Side.LONG, "ETH", EntryKind.NOW, None, D("3120")),
        ("LONG eth NOW SL 3120", Side.LONG, "ETH", EntryKind.NOW, None, D("3120")),
        ("buy eth market stop 3120", Side.LONG, "ETH", EntryKind.NOW, None, D("3120")),
        ("short BTC 98500 sl 99200", Side.SHORT, "BTC", EntryKind.LEVEL, D("98500"), D("99200")),
        ("sell btc 98,500 sl 99,200", Side.SHORT, "BTC", EntryKind.LEVEL, D("98500"), D("99200")),
        ("short btc 98.5k sl 99.2k", Side.SHORT, "BTC", EntryKind.LEVEL, D("98500"), D("99200")),
        ("long ETH @3180 sl 3120", Side.LONG, "ETH", EntryKind.LEVEL, D("3180"), D("3120")),
        ("long ETH at 3180 sl 3120", Side.LONG, "ETH", EntryKind.LEVEL, D("3180"), D("3120")),
        (
            "when ETH hits 3180 long, stop 3120",
            Side.LONG,
            "ETH",
            EntryKind.LEVEL,
            D("3180"),
            D("3120"),
        ),
        (
            "when BTC reaches 98,500 short sl 99200",
            Side.SHORT,
            "BTC",
            EntryKind.LEVEL,
            D("98500"),
            D("99200"),
        ),
        (
            "buy eth-usdt @ 3,180.5 s/l 3120",
            Side.LONG,
            "ETH",
            EntryKind.LEVEL,
            D("3180.5"),
            D("3120"),
        ),
        (
            "sell btc/usdt 98500 stop 99200",
            Side.SHORT,
            "BTC",
            EntryKind.LEVEL,
            D("98500"),
            D("99200"),
        ),
        ("long sol=180 sl:172", Side.LONG, "SOL", EntryKind.LEVEL, D("180"), D("172")),
    ],
)
def test_trade_phrasings(
    text: str, side: Side, coin: str, kind: EntryKind, level: Decimal | None, stop: Decimal
) -> None:
    trade = _trade(text)
    assert (trade.side, trade.coin, trade.kind, trade.stop) == (side, coin, kind, stop)
    assert trade.level == level
    assert trade.instrument == f"{coin}-USDT"


def test_targets_risk_expiry_and_conditions() -> None:
    trade = _trade("long ETH @3180 sl 3120 tp 3260 3340 risk 0.5R exp 4h if vol slows")
    assert trade.targets == (D("3260"), D("3340"))
    assert (trade.risk.kind, trade.risk.value) == (RiskKind.R_FRACTION, D("0.5"))
    assert trade.expiry.end_of_day is False
    assert trade.expiry.duration == timedelta(hours=4)
    assert trade.conditions.volume_slows is True
    assert trade.conditions.no_spike is False


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("short btc 98500 sl 99200 risk $50", D("50")),
        ("short btc 98500 sl 99200 risk 50$", D("50")),
        ("short btc 98500 sl 99200 risk 50 usd", D("50")),
        ("short btc 98500 sl 99200 $40 risk", D("40")),
    ],
)
def test_dollar_risk(text: str, expected: Decimal) -> None:
    trade = _trade(text)
    assert trade.risk.kind is RiskKind.USD
    assert trade.risk.value == expected


def test_one_r_is_the_default_risk() -> None:
    assert _trade("long eth now sl 3120 risk 1R").risk.kind is RiskKind.DEFAULT


def test_conditional_short_from_the_owner_message() -> None:
    trade = _trade("when BTC reaches 98,500 short sl 99,200 if volume slows down / no huge pump")
    assert trade.conditions.volume_slows and trade.conditions.no_spike
    assert trade.level == D("98500")


def test_candle_close_condition() -> None:
    trade = _trade("long sol @180 sl 172 on 5m close above")
    assert trade.conditions.close_timeframe == "5m"
    assert trade.conditions.close_direction == "above"
    default_tf = _trade("short sol @180 sl 188 close below")
    assert default_tf.conditions.close_timeframe == "1m"


@pytest.mark.parametrize("text", ["exp eod", "exp today", ""])
def test_default_expiry_is_end_of_day(text: str) -> None:
    trade = _trade(f"long eth now sl 3120 {text}")
    assert trade.expiry.end_of_day is True


@pytest.mark.parametrize(
    ("text", "duration"),
    [
        ("exp 30m", timedelta(minutes=30)),
        ("expires in 2h", timedelta(hours=2)),
        ("for 1d", timedelta(days=1)),
    ],
)
def test_expiry_durations(text: str, duration: timedelta) -> None:
    assert _trade(f"long eth @3180 sl 3120 {text}").expiry.duration == duration


def test_commands() -> None:
    assert isinstance(parse("list"), ListCommand)
    assert isinstance(parse("/list"), ListCommand)
    assert parse("cancel eth") == CancelCommand(coin="ETH")
    assert parse("Cancel ALL") == CancelCommand(coin=None)


@pytest.mark.parametrize(
    ("text", "missing"),
    [
        ("long ETH 3180", "stop"),
        ("long ETH sl 3120", "entry"),
        ("long ETH now @3180 sl 3120", "entry"),
        ("long ETH now sl 3120 risk 2R", "risk"),
        ("long ETH now sl 3120 tp 1 2 3 4", "targets"),
        ("long ETH now sl 3120 sl 3100", "stop"),
        ("long ETH now sl 3120 if vol slows", "entry"),
        ("long ETH @3180 sl 3120 on 7m close above", "conditions"),
        ("when BTC reaches 98,500 short, so we don't catch a falling knife", "unreadable"),
        ("long ETH 3180 sl 3120 " + "x " * 150, "unreadable"),
        ("long ETH 3180 sl 3120 with pepe", "unreadable"),
    ],
)
def test_incomplete_or_unreadable_messages_arm_nothing(text: str, missing: str) -> None:
    result = parse(text)
    assert isinstance(result, NeedsInput), result
    assert result.missing == missing


@pytest.mark.parametrize(
    "text",
    [
        "should I long ETH?",
        "what do you think about BTC",
        "eth looks strong",
        "",
        "   ",
        "explain the last trade",
        # Review D1: questions and chat that start with a command or side word.
        "when is the next FOMC meeting?",
        "If BTC dumps should I close?",
        "Buy the dip?",
        "list my positions",
        "long story short, BTC broke 100k",
        "cancel that",
        "cancel",
        "cancel eth btc",
        "list everything",
        "long ETH now",
        "long now sl 3120",
        "long eth short @3180 sl 3120",
        "should I long ETH at 3180?",
        "long PEPE now sl 0.001",
    ],
)
def test_chat_is_not_claimed(text: str) -> None:
    assert claims(text) is False
    assert isinstance(parse(text), NotAnInstruction)


def test_zero_and_negative_prices_are_not_numbers() -> None:
    assert isinstance(parse("long eth now sl 0"), NotAnInstruction)
    result = parse("long eth now sl 0 tp 3200")
    assert isinstance(result, NeedsInput)


@pytest.mark.parametrize(
    "word", ["btc", "BTCUSDT", "btc-usdt", "btc/usdt", "btcusdt-perp", "btc-perp", "BTC.P"]
)
def test_coin_suffixes_normalize_to_the_base_coin(word: str) -> None:
    trade = _trade(f"long {word} now sl 90000")
    assert trade.coin == "BTC" and trade.instrument == "BTC-USDT"


def test_only_listed_coins_are_accepted() -> None:
    listed = frozenset({"DOGE"})
    assert isinstance(parse("long doge now sl 0.1", coins=listed), TradeInstruction)
    assert isinstance(parse("long btc now sl 90000", coins=listed), NotAnInstruction)
    assert parse("cancel doge", coins=listed) == CancelCommand(coin="DOGE")


def test_payload_is_json_safe() -> None:
    payload = _trade("long ETH @3180 sl 3120 tp 3260 exp 4h risk 0.5R").to_payload()
    assert payload["stop"] == "3120"
    assert payload["targets"] == ["3260"]
    assert payload["expiry"] == {"end_of_day": False, "seconds": 14400}
    assert payload["risk"] == {"kind": "r_fraction", "value": "0.5"}


def test_comma_lists_are_not_merged_into_one_number() -> None:
    """Review: ``tp 185,190,195`` is three targets, ``98,500`` one price."""

    three = _trade("long sol @182 sl 176 tp 185,190,195")
    assert three.targets == (D("185"), D("190"), D("195"))
    assert _trade("short btc 98,500 sl 99,200").level == D("98500")
    # Two groups are ambiguous; the cached price decides.
    near = parse("long sol @182 sl 176 tp 185,190", price_of=lambda coin: D("182"))
    assert isinstance(near, TradeInstruction) and near.targets == (D("185"), D("190"))
    far = parse("short btc 98,500 sl 99,200", price_of=lambda coin: D("98000"))
    assert isinstance(far, TradeInstruction) and far.stop == D("99200")
    unknown = parse("long sol @182 sl 176 tp 185,190")
    assert isinstance(unknown, TradeInstruction) and unknown.targets == (D("185190"),)
