"""Inbound routing: bound chat only, agent and SFP spotter untouched, long-poll lane."""

from __future__ import annotations

import threading
from typing import Any, cast
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.telegram_activation.contracts import PollResult
from app.telegram_activation.intake import (
    HttpTelegramUpdateSource,
    ParsedTelegramUpdate,
    parse_telegram_update,
)
from app.telegram_activation.runtime import TelegramPaperRuntime
from app.telegram_paper_agent.errors import PaperTelegramTenantError
from app.telegram_security.clock import FrozenClock
from app.telegram_security.contracts import ChatType
from app.telegram_trade_instructions.inbound import TradeInstructionInbound
from app.telegram_trade_instructions.messages import cancel_callback_data
from tests.support.phase5_market import EVALUATED_AT
from tests.support.telegram_security import BOT, CHAT
from tests.test_telegram_paper_activation import _FakeSpotter, _spotter_update, _world


class _FakeInstructions:
    """Stands in for ``TradeInstructionInbound``; records what reached it."""

    def __init__(self, *, fail: bool = False) -> None:
        self.messages: list[str] = []
        self.callbacks: list[str] = []
        self.fail = fail

    claims_message = staticmethod(TradeInstructionInbound.claims_message)
    is_instruction_callback = staticmethod(TradeInstructionInbound.is_instruction_callback)

    def handle_message(
        self, *, update_id: int, message_id: str | None, text: str, sent_at_epoch: int | None
    ) -> bool:
        if self.fail:
            raise RuntimeError("database down")
        self.messages.append(text)
        return True

    def handle_callback(self, *, message_id: str | None, callback_query_id: str, data: str) -> None:
        self.callbacks.append(data)

    def sweep_expired(self) -> int:
        return 0


def _message(update_id: int, text: str, *, chat: str = CHAT) -> ParsedTelegramUpdate:
    return ParsedTelegramUpdate(
        update_id=update_id,
        body_size=64,
        kind="message",
        chat_type=ChatType.PRIVATE,
        chat_id=chat,
        telegram_user_id="tg-user-1",
        message_id=f"m-{update_id}",
        text=text,
    )


def _callback(update_id: int, data: str) -> ParsedTelegramUpdate:
    return ParsedTelegramUpdate(
        update_id=update_id,
        body_size=64,
        kind="callback_query",
        chat_type=ChatType.PRIVATE,
        chat_id=CHAT,
        telegram_user_id="tg-user-1",
        callback_query_id="cb",
        callback_data=data,
        reply_to_message_id="900",
    )


def test_instructions_bypass_the_agent_and_chat_still_reaches_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cancel = cancel_callback_data(uuid4())
    world = _world(
        updates=(
            _message(31, "long ETH now sl 3120"),
            _message(32, "should I long ETH?"),
            _message(33, "cancel all", chat="999"),
            _callback(34, cancel),
            _spotter_update(35),
            _message(36, "list"),
        )
    )
    instructions = _FakeInstructions()
    spotter = _FakeSpotter()
    world.controller._trade_instructions = instructions  # type: ignore[assignment]
    world.controller._sfp_spotter = spotter  # type: ignore[assignment]
    world.controller.arm()
    agent_calls: list[str] = []

    def _agent_message(**kwargs: object) -> None:
        agent_calls.append(str(kwargs.get("text")))
        raise PaperTelegramTenantError("not under test")

    monkeypatch.setattr(world.agent, "handle_inbound_message", _agent_message)
    result = world.controller.poll_once()
    assert instructions.messages == ["long ETH now sl 3120", "list"]
    assert instructions.callbacks == [cancel]
    assert len(spotter.callbacks) == 1
    assert agent_calls == ["should I long ETH?"]
    # Applied: two instructions, one Cancel press, one spotter press.
    assert (result.applied, result.rejected) == (4, 2)
    cursor = world.controller.cursor_store.get_cursor(bot_id=BOT)
    assert cursor is not None and cursor.last_update_id == 36


def test_handler_failure_rejects_the_update_and_moves_on(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(updates=(_message(41, "long ETH now sl 3120"),))
    world.controller._trade_instructions = _FakeInstructions(fail=True)  # type: ignore[assignment]
    world.controller.arm()
    result = world.controller.poll_once()
    assert (result.applied, result.rejected) == (0, 1)
    cursor = world.controller.cursor_store.get_cursor(bot_id=BOT)
    assert cursor is not None and cursor.last_update_id == 41


def test_feature_off_leaves_routing_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(updates=(_message(51, "long ETH now sl 3120"),))
    world.controller.arm()
    seen: list[str] = []

    def _agent_message(**kwargs: object) -> None:
        seen.append(str(kwargs.get("text")))
        raise PaperTelegramTenantError("not under test")

    monkeypatch.setattr(world.agent, "handle_inbound_message", _agent_message)
    world.controller.poll_once()
    assert seen == ["long ETH now sl 3120"]
    assert world.controller.trade_instructions_enabled is False
    assert world.controller.sweep_trade_instructions() == 0


def test_long_poll_holds_get_updates_and_keeps_message_date() -> None:
    calls: list[dict[str, Any]] = []

    def post(url: str, **kwargs: Any) -> object:
        calls.append(kwargs)

        class Response:
            status_code = 200

            def json(self) -> dict[str, object]:
                return {"ok": True, "result": []}

        return Response()

    source = HttpTelegramUpdateSource(
        token="test-token-not-real",
        timeout_seconds=5,
        network_permitted=True,
        http_post=post,
        long_poll_seconds=20,
    )
    assert source.fetch(offset=7, limit=20) == ()
    assert calls[0]["json"]["timeout"] == 20
    assert calls[0]["timeout"] == 25
    default = HttpTelegramUpdateSource(
        token="test-token-not-real", timeout_seconds=5, network_permitted=True, http_post=post
    )
    default.fetch(offset=None, limit=1)
    assert calls[1]["json"]["timeout"] == 0 and calls[1]["timeout"] == 5
    parsed = parse_telegram_update(
        {
            "update_id": 9,
            "message": {
                "message_id": 1,
                "date": 1765030000,
                "from": {"id": 7},
                "chat": {"id": 42, "type": "private"},
                "text": "list",
            },
        },
        body_size=10,
    )
    assert parsed.sent_at_epoch == 1765030000


class _LaneController:
    def __init__(self, runtime_stop: threading.Event) -> None:
        self.polls = 0
        self.delivers = 0
        self.sweeps = 0
        self._stop = runtime_stop

    def poll_once(self, *, limit: int = 20) -> PollResult:
        self.polls += 1
        if self.polls >= 2:
            self._stop.set()
        return PollResult(fetched=1, applied=1)

    def deliver(self, *, limit: int = 10) -> list[object]:
        self.delivers += 1
        return []

    def sweep_trade_instructions(self) -> int:
        self.sweeps += 1
        return 0


def _runtime(long_poll: int) -> TelegramPaperRuntime:
    settings = Settings(_env_file=None, environment="local", telegram_long_poll_seconds=long_poll)  # type: ignore[call-arg]
    return TelegramPaperRuntime(
        settings=settings,
        session_factory=cast(Any, object()),
        clock=FrozenClock(EVALUATED_AT),
        worker_id="w",
        posture="projection",
        controller=cast(Any, object()),
    )


def test_lane_polls_only_when_cleared_and_delivers_replies() -> None:
    runtime = _runtime(20)
    assert runtime.inbound_lane_enabled
    fake = _LaneController(runtime._stop)
    runtime._controller = cast(Any, fake)
    runtime._lane_ok.set()
    runtime._inbound_lane()
    assert fake.polls == 2 and fake.delivers == 2
    # The cycle delivers and sweeps but leaves polling to the lane.
    runtime._stop.clear()
    delivered, applied, rejected, _ = runtime._projection_pass()
    assert (delivered, applied, rejected) == (0, 0, 0)
    assert fake.polls == 2 and fake.sweeps == 1


def test_lane_is_off_by_default() -> None:
    runtime = _runtime(0)
    assert not runtime.inbound_lane_enabled
    fake = _LaneController(runtime._stop)
    runtime._controller = cast(Any, fake)
    runtime._projection_pass()
    assert fake.polls == 1
