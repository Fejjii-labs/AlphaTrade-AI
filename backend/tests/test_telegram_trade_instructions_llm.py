"""Phase 3: LLM fallback for instructions the grammar could not read (fake model)."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

import pytest

from app.core.config import Settings
from app.core.prompt_registry import PromptRecord, load_prompt_record
from app.telegram_trade_instructions.contracts import (
    NeedsInput,
    NotAnInstruction,
    RiskKind,
    Side,
    TradeInstruction,
)
from app.telegram_trade_instructions.inbound import TradeInstructionInbound
from app.telegram_trade_instructions.llm_fallback import (
    LlmInstructionReader,
    imperative,
    message_numbers,
)
from app.telegram_trade_instructions.parser import DEFAULT_COINS, parse
from app.telegram_trade_instructions.store import InstructionStore
from tests.test_telegram_trade_instructions_inbound import (
    RECIPIENT,
    Clock,
    FakeExecutor,
    FakeReplier,
    FakeStore,
    _settings,
)

OWNER_MESSAGE = (
    "when BTC reaches 98,500 short, but only if volume slows down / no huge pump, "
    "so we don't catch a falling knife or short into a big pump, stop 99,200"
)


def _answer(**fields: object) -> str:
    base: dict[str, object] = {
        "kind": "trade",
        "missing": None,
        "side": "short",
        "coin": "BTC",
        "entry": "level",
        "level": "98500",
        "stop": "99200",
        "targets": [],
        "risk_r": None,
        "risk_usd": None,
        "expiry_minutes": None,
        "volume_slows": True,
        "no_spike": True,
        "close_timeframe": None,
        "close_direction": None,
        "instant": False,
    }
    base.update(fields)
    return json.dumps(base)


def _reader(answer: str | None, seen: list[tuple[str, PromptRecord]] | None = None):
    def complete(message: str, prompt: PromptRecord, correlation: str) -> str | None:
        if seen is not None:
            seen.append((message, prompt))
        assert correlation.startswith("telegram-instruction:")
        return answer

    return LlmInstructionReader(cast(Settings, None), complete=complete)


def test_owner_message_fails_the_grammar_and_the_model_fills_it() -> None:
    assert isinstance(parse(OWNER_MESSAGE), NeedsInput)
    seen: list[tuple[str, PromptRecord]] = []
    read = _reader(_answer(), seen).read(OWNER_MESSAGE, coins=DEFAULT_COINS)
    trade = read.outcome
    assert isinstance(trade, TradeInstruction)
    assert (trade.side, trade.coin, trade.level, trade.stop) == (
        Side.SHORT,
        "BTC",
        Decimal("98500"),
        Decimal("99200"),
    )
    assert trade.conditions.volume_slows and trade.conditions.no_spike
    prompt = load_prompt_record("telegram_trade_instruction")
    assert seen == [(OWNER_MESSAGE, prompt)]
    assert read.prompt.sha256 == prompt.sha256 and read.prompt.version == 2


def test_a_price_not_in_the_message_is_never_traded() -> None:
    read = _reader(_answer(stop="99300")).read(OWNER_MESSAGE, coins=DEFAULT_COINS)
    assert isinstance(read.outcome, NeedsInput)
    read = _reader(_answer(targets=["97000"])).read(OWNER_MESSAGE, coins=DEFAULT_COINS)
    assert isinstance(read.outcome, NeedsInput)


def test_missing_stop_unavailable_model_and_bad_json_arm_nothing() -> None:
    missing = _reader(_answer(kind="missing", missing="stop", stop=None))
    outcome = missing.read("short BTC at 98500 when it slows", coins=DEFAULT_COINS).outcome
    assert isinstance(outcome, NeedsInput) and outcome.missing == "stop"
    for answer in (None, "", "not json", json.dumps({"kind": "trade"})):
        read = _reader(answer).read(OWNER_MESSAGE, coins=DEFAULT_COINS)
        assert isinstance(read.outcome, NeedsInput)


def test_unlisted_coin_from_the_model_is_refused_by_the_grammar() -> None:
    read = _reader(_answer(coin="PEPE")).read(OWNER_MESSAGE, coins=DEFAULT_COINS)
    assert not isinstance(read.outcome, TradeInstruction)


def test_message_numbers() -> None:
    assert message_numbers("BTC 98,500 or 98.5k, stop 99200") == {
        Decimal("98500"),
        Decimal("99200"),
    }


def test_inbound_records_parser_and_prompt_provenance() -> None:
    store, replier = FakeStore(), FakeReplier()
    inbound = TradeInstructionInbound(
        settings=_settings(),
        store=cast(InstructionStore, store),
        replier=replier,
        recipient=RECIPIENT,
        executor=cast(Any, FakeExecutor(price="98000")),
        clock=Clock(),
        llm=_reader(_answer()),
    )
    assert inbound.handle_message(update_id=1, message_id="m", text=OWNER_MESSAGE)
    (row,) = store.rows.values()
    assert row.state == "armed"
    prompt = load_prompt_record("telegram_trade_instruction")
    assert row.fields["prompt_id"] == prompt.id
    assert row.fields["prompt_sha256"] == prompt.sha256
    assert "llm" in row.latency
    assert replier.sent[-1][0].startswith("✅ Armed: BTC short")


# --------------------------------------------------------------- second review (#649)


def _read(**fields: object) -> object:
    return _reader(_answer(**fields)).read(OWNER_MESSAGE, coins=DEFAULT_COINS).outcome


@pytest.mark.parametrize(
    "fields",
    [
        {"coin": "BTC sl 1 tp 2"},  # free text in a field is never spliced into grammar
        {"coin": "ETH"},  # listed, but not the coin the owner wrote
        {"coin": "PEPE"},
        {"side": "long"},  # the message says short
        {"stop": "99200 tp 1"},
        {"stop": "9.92e4"},
        {"stop": "-99200"},
        {"level": "98500; long eth now"},
        {"targets": ["97000 sl 1"]},
        {"risk_usd": "50"},  # not written by the owner
        {"risk_usd": "1e9"},
        {"risk_r": "0.5", "risk_usd": "50"},
        {"entry": "now", "level": None},  # no "now" word in the message
        {"close_timeframe": "15m", "close_direction": None},
    ],
)
def test_every_model_field_is_checked_on_its_own(fields: dict[str, object]) -> None:
    assert isinstance(_read(**fields), NeedsInput)


def test_checked_fields_build_the_instruction_directly() -> None:
    message = "short btc when it reaches 98,500 risk 0.5R, stop 99,200, tp 97,000 in 4h"
    answer = _answer(
        coin="btc",
        level="98,500",
        stop="99,200",
        targets=["97000"],
        risk_r="0.5",
        expiry_minutes=240,
        volume_slows=False,
        no_spike=False,
    )
    trade = _reader(answer).read(message, coins=DEFAULT_COINS).outcome
    assert isinstance(trade, TradeInstruction)
    assert (trade.coin, trade.level, trade.stop, trade.targets) == (
        "BTC",
        Decimal("98500"),
        Decimal("99200"),
        (Decimal("97000"),),
    )
    assert (trade.risk.kind, trade.risk.value) == (RiskKind.R_FRACTION, Decimal("0.5"))
    assert trade.expiry.duration == timedelta(hours=4) and not trade.expiry.end_of_day
    assert isinstance(
        _reader(_answer(risk_r="2")).read(message, coins=DEFAULT_COINS).outcome, NeedsInput
    )


@pytest.mark.parametrize(
    "text",
    [
        "should I short BTC when it reaches 98,500 if volume slows, stop 99,200",
        "what do you think, short btc at 98,500 once volume dies down, stop 99,200",
        "thinking of a btc short around 98,500 when volume fades with a stop at 99,200",
        "short btc when it reaches 98,500 if the volume fades, stop 99,200 - worth it",
    ],
)
def test_questions_and_thoughts_go_to_chat_not_to_the_model(text: str) -> None:
    assert isinstance(parse(text), (NeedsInput, NotAnInstruction))
    seen: list[tuple[str, PromptRecord]] = []
    store = FakeStore()
    inbound = TradeInstructionInbound(
        settings=_settings(),
        store=cast(InstructionStore, store),
        replier=FakeReplier(),
        recipient=RECIPIENT,
        executor=cast(Any, FakeExecutor(price="98000")),
        clock=Clock(),
        llm=_reader(_answer(), seen),
    )
    assert inbound.handle_message(update_id=1, message_id="m", text=text) is False
    assert seen == [] and store.rows == {}


def test_an_order_reads_as_imperative() -> None:
    assert imperative(OWNER_MESSAGE, DEFAULT_COINS)
    assert not imperative("short btc 98,500 stop 99,200?", DEFAULT_COINS)
    assert not imperative("btc looks heavy near 98,500", DEFAULT_COINS)  # no side
