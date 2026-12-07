"""Router hook: registered command handlers run before trade instructions, same checks."""

from __future__ import annotations

import pytest

from app.telegram_paper_agent.errors import PaperTelegramDisabledError, PaperTelegramTenantError
from app.telegram_trade_control.commands import read_command
from tests.support.telegram_security import BOT
from tests.test_telegram_paper_activation import _world
from tests.test_telegram_trade_instructions_routing import _FakeInstructions, _message


class _FakeControl:
    def __init__(self, *, fail: bool = False) -> None:
        self.messages: list[tuple[int, str]] = []
        self.fail = fail

    @staticmethod
    def claims_message(text: str) -> bool:
        return read_command(text) is not None

    @staticmethod
    def is_callback(data: str | None) -> bool:
        return False

    def handle_message(
        self, *, update_id: int, message_id: str | None, text: str, sent_at_epoch: int | None
    ) -> bool:
        if self.fail:
            raise RuntimeError("database down")
        self.messages.append((update_id, text))
        return True

    def handle_callback(self, **_kw: object) -> None:
        raise AssertionError("no callbacks")


def _setup(monkeypatch: pytest.MonkeyPatch, *updates: object, fail: bool = False):  # type: ignore[no-untyped-def]
    world = _world(updates=updates)
    control, instructions = _FakeControl(fail=fail), _FakeInstructions()
    world.controller._command_handlers = (control,)
    world.controller._trade_instructions = instructions  # type: ignore[assignment]
    world.controller.arm()
    agent: list[str] = []

    def _agent_message(**kwargs: object) -> None:
        agent.append(str(kwargs.get("text")))
        raise PaperTelegramTenantError("not under test")

    monkeypatch.setattr(world.agent, "handle_inbound_message", _agent_message)
    return world, control, instructions, agent


def test_commands_go_first_trades_next_chat_last(monkeypatch: pytest.MonkeyPatch) -> None:
    world, control, instructions, agent = _setup(
        monkeypatch,
        _message(11, "close ETH now"),
        _message(12, "long ETH now sl 3120"),
        _message(13, "should I close ETH?"),
        _message(14, "move ETH stop to BE"),
        _message(15, "close ETH now", chat="999"),
    )
    result = world.controller.poll_once()
    assert control.messages == [(11, "close ETH now"), (14, "move ETH stop to BE")]
    assert instructions.messages == ["long ETH now sl 3120"]
    assert agent == ["should I close ETH?"]
    assert (result.applied, result.rejected) == (3, 2)
    cursor = world.controller.cursor_store.get_cursor(bot_id=BOT)
    assert cursor is not None and cursor.last_update_id == 15


def test_a_foreign_sender_never_reaches_a_command(monkeypatch: pytest.MonkeyPatch) -> None:
    world, control, _, _ = _setup(monkeypatch, _message(21, "close all", user="someone-else"))
    result = world.controller.poll_once()
    assert control.messages == [] and (result.applied, result.rejected) == (0, 1)


def test_a_replayed_update_is_not_handled_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    world, control, _, _ = _setup(monkeypatch)
    update = _message(31, "close ETH")
    assert world.controller._apply_update(update) == "applied"
    assert world.controller._apply_update(update) == "replayed"  # the replay receipt
    assert control.messages == [(31, "close ETH")]


def test_a_failing_command_is_rejected_and_the_cursor_moves_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, _, _, _ = _setup(monkeypatch, _message(41, "close ETH"), fail=True)
    result = world.controller.poll_once()
    assert (result.applied, result.rejected) == (0, 1)
    cursor = world.controller.cursor_store.get_cursor(bot_id=BOT)
    assert cursor is not None and cursor.last_update_id == 41


def test_a_disabled_agent_keeps_the_command_for_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    world, control, _, _ = _setup(monkeypatch, _message(51, "close ETH"))
    world.agent._enabled = False
    with pytest.raises(PaperTelegramDisabledError):
        world.controller.poll_once()
    assert control.messages == []
