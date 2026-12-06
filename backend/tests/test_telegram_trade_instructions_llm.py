"""Phase 3: LLM fallback for instructions the grammar could not read (fake model)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, cast

from app.core.config import Settings
from app.core.prompt_registry import PromptRecord, load_prompt_record
from app.telegram_trade_instructions.contracts import NeedsInput, Side, TradeInstruction
from app.telegram_trade_instructions.inbound import TradeInstructionInbound
from app.telegram_trade_instructions.llm_fallback import (
    LlmInstructionReader,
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
    assert read.prompt.sha256 == prompt.sha256 and read.prompt.version == 1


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
