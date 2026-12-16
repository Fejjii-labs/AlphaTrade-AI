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
from app.telegram_paper_agent.errors import PaperTelegramDisabledError, PaperTelegramTenantError
from app.telegram_security.clock import FrozenClock
from app.telegram_security.contracts import BindingState, ChatType
from app.telegram_trade_instructions.inbound import TradeInstructionInbound
from app.telegram_trade_instructions.messages import cancel_callback_data
from app.telegram_trade_instructions.parser import claims
from tests.support.phase5_market import EVALUATED_AT
from tests.support.telegram_security import BOT, CHAT
from tests.test_telegram_paper_activation import _FakeSpotter, _spotter_update, _world


class _FakeInstructions:
    """Stands in for ``TradeInstructionInbound``; records what reached it."""

    def __init__(self, *, fail: bool = False) -> None:
        self.messages: list[str] = []
        self.callbacks: list[str] = []
        self.fail = fail

    is_instruction_callback = staticmethod(TradeInstructionInbound.is_instruction_callback)

    @staticmethod
    def claims_message(text: str) -> bool:
        return claims(text)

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


def _message(
    update_id: int, text: str, *, chat: str = CHAT, user: str = "tg-user-1"
) -> ParsedTelegramUpdate:
    return ParsedTelegramUpdate(
        update_id=update_id,
        body_size=64,
        kind="message",
        chat_type=ChatType.PRIVATE,
        chat_id=chat,
        telegram_user_id=user,
        message_id=f"m-{update_id}",
        text=text,
        # Sent "now" by the world's frozen clock: order messages must carry a fresh date.
        sent_at_epoch=int(EVALUATED_AT.timestamp()),
    )


def _callback(update_id: int, data: str, *, user: str = "tg-user-1") -> ParsedTelegramUpdate:
    return ParsedTelegramUpdate(
        update_id=update_id,
        body_size=64,
        kind="callback_query",
        chat_type=ChatType.PRIVATE,
        chat_id=CHAT,
        telegram_user_id=user,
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


def test_revoked_or_foreign_sender_never_reaches_the_handler() -> None:
    """Review D3: a fresh binding lookup per update, not the recipient loaded at startup."""

    cancel = cancel_callback_data(uuid4())
    world = _world(
        updates=(
            _message(61, "long ETH now sl 3120 tp 3300", user="someone-else"),
            _callback(62, cancel, user="someone-else"),
        )
    )
    instructions = _FakeInstructions()
    world.controller._trade_instructions = instructions  # type: ignore[assignment]
    world.controller.arm()
    result = world.controller.poll_once()
    assert (result.applied, result.rejected) == (0, 2)
    assert instructions.messages == [] and instructions.callbacks == []
    binding = world.protocol.store.get_active_binding_for_chat(bot_id=BOT, chat_id=CHAT)
    assert binding is not None
    world.protocol.store.save_binding(
        binding.model_copy(update={"state": BindingState.REVOKED, "revoked_at": world.clock.now()})
    )
    world.source._updates = (_message(63, "long ETH now sl 3120 tp 3300"),)  # type: ignore[union-attr]
    result = world.controller.poll_once()
    assert (result.applied, result.rejected) == (0, 1)
    assert instructions.messages == []


def test_disabled_agent_keeps_the_instruction_for_retry() -> None:
    world = _world(updates=(_message(71, "long ETH now sl 3120 tp 3300"),))
    world.controller._trade_instructions = _FakeInstructions()  # type: ignore[assignment]
    world.controller.arm()
    world.agent._enabled = False
    with pytest.raises(PaperTelegramDisabledError):
        world.controller.poll_once()
    assert world.controller.cursor_store.get_cursor(bot_id=BOT) is None


def test_gate_defers_a_batch_without_applying_or_advancing() -> None:
    world = _world(updates=(_message(81, "long ETH now sl 3120 tp 3300"),))
    instructions = _FakeInstructions()
    world.controller._trade_instructions = instructions  # type: ignore[assignment]
    world.controller.arm()
    result = world.controller.poll_once(gate=lambda: False)
    assert (result.fetched, result.deferred, result.applied) == (1, 1, 0)
    assert instructions.messages == []
    assert world.controller.cursor_store.get_cursor(bot_id=BOT) is None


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

    gates = 0

    def poll_once(self, *, limit: int = 20, gate: Any = None) -> PollResult:
        self.polls += 1
        if gate is not None and gate():
            self.gates += 1
        if self.polls >= 2:
            self._stop.set()
        return PollResult(fetched=1, applied=1)

    def deliver(self, *, limit: int = 10) -> list[object]:
        self.delivers += 1
        return []

    def sweep_trade_instructions(self) -> int:
        self.sweeps += 1
        return 0


def _runtime(long_poll: int, *, enabled: bool = True) -> TelegramPaperRuntime:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        environment="local",
        telegram_long_poll_seconds=long_poll,
        telegram_trade_instructions_enabled=enabled,
    )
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
    runtime._lane_gate = lambda: True  # type: ignore[method-assign]
    runtime._lane_ok.set()
    runtime._inbound_lane()
    assert fake.polls == 2 and fake.delivers == 2
    assert fake.gates == 2
    # The cycle delivers and sweeps, reports the lane's counts once, never polls.
    runtime._stop.clear()
    delivered, applied, rejected, _ = runtime._projection_pass()
    assert (delivered, applied, rejected) == (0, 2, 0)
    assert runtime._projection_pass()[1] == 0
    assert fake.polls == 2 and fake.sweeps == 2


def test_lane_gate_closes_on_kill_switch_or_lost_lease(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.telegram_activation.runtime as runtime_module

    runtime = _runtime(20)
    runtime._lane_ok.set()
    monkeypatch.setattr(runtime_module, "try_acquire_runtime_lease", lambda *a, **k: True)
    monkeypatch.setattr(runtime, "_kill_switch_active", lambda: False)
    assert runtime._lane_gate() and runtime._lane_ok.is_set()
    monkeypatch.setattr(runtime, "_kill_switch_active", lambda: True)
    assert not runtime._lane_gate() and not runtime._lane_ok.is_set()
    runtime._lane_ok.set()
    monkeypatch.setattr(runtime, "_kill_switch_active", lambda: False)
    monkeypatch.setattr(runtime_module, "try_acquire_runtime_lease", lambda *a, **k: False)
    assert not runtime._lane_gate() and not runtime._lane_ok.is_set()


def test_lane_needs_the_instructions_flag() -> None:
    assert not _runtime(20, enabled=False).inbound_lane_enabled


def test_lane_is_off_by_default() -> None:
    runtime = _runtime(0)
    assert not runtime.inbound_lane_enabled
    fake = _LaneController(runtime._stop)
    runtime._controller = cast(Any, fake)
    runtime._projection_pass()
    assert fake.polls == 1


class _LifecycleController(_LaneController):
    def __init__(self, runtime_stop: threading.Event) -> None:
        super().__init__(runtime_stop)
        self.active: list[bool] = []

    def set_trade_instructions_active(self, active: bool) -> None:
        self.active.append(active)


def test_instruction_feed_runs_only_on_the_lease_holder_without_kill_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Final review D2: start on the lease, stop on lease loss, kill switch and shutdown."""

    import app.telegram_activation.runtime as runtime_module

    runtime = _runtime(0)
    fake = _LifecycleController(runtime._stop)
    runtime._controller = cast(Any, fake)
    monkeypatch.setattr(runtime, "_publish", lambda cycle: None)
    monkeypatch.setattr(runtime, "_projection_pass", lambda: (0, 0, 0, ""))
    held = {"value": True}
    killed = {"value": False}
    monkeypatch.setattr(runtime_module, "try_acquire_runtime_lease", lambda *a, **k: held["value"])
    monkeypatch.setattr(runtime, "_kill_switch_active", lambda: killed["value"])
    runtime.run_cycle()
    held["value"] = False
    runtime.run_cycle()  # another replica took the lease
    held["value"] = True
    killed["value"] = True
    runtime.run_cycle()
    killed["value"] = False
    runtime.run_cycle()
    runtime.stop()  # signal-safe: only sets the event, takes no lock
    assert fake.active == [True, False, False, True]
    # run_forever stops the feed and watches when its loop ends.
    runtime._stop.clear()
    monkeypatch.setattr(runtime, "run_cycle", lambda: runtime._stop.set())
    runtime.run_forever()
    assert fake.active == [True, False, False, True, False]
    # The lane's per-batch gate stops it too when the lease is lost mid-cycle.
    fake.active.clear()
    held["value"] = False
    assert not runtime._lane_gate()
    assert fake.active == [False]


class _TriggerController(_LifecycleController):
    def __init__(self, runtime_stop: threading.Event) -> None:
        super().__init__(runtime_stop)
        self.cancelled: list[str] = []

    def cancel_trade_instruction_triggers(self, reason: str) -> int:
        self.cancelled.append(reason)
        return 1


def test_kill_switch_cancels_blofin_triggers_on_the_lease_holder_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Option 2: a level resting on BloFin would still fill under the kill switch."""

    import app.telegram_activation.runtime as runtime_module

    runtime = _runtime(0)
    fake = _TriggerController(runtime._stop)
    runtime._controller = cast(Any, fake)
    monkeypatch.setattr(runtime, "_publish", lambda cycle: None)
    monkeypatch.setattr(runtime, "_projection_pass", lambda: (0, 0, 0, ""))
    held = {"value": True}
    killed = {"value": False}
    monkeypatch.setattr(runtime_module, "try_acquire_runtime_lease", lambda *a, **k: held["value"])
    monkeypatch.setattr(runtime, "_kill_switch_active", lambda: killed["value"])
    runtime.run_cycle()
    assert fake.cancelled == []
    killed["value"] = True
    runtime.run_cycle()
    assert fake.cancelled == ["kill_switch"]
    held["value"] = False  # another replica holds the lease: it cancels, not this one
    runtime.run_cycle()
    assert fake.cancelled == ["kill_switch"]


def test_a_watcher_session_projection_never_starts_the_feed() -> None:
    """The executor is built wherever a projection is; only activate() starts its feed."""

    from app.telegram_trade_instructions import composition
    from app.telegram_trade_instructions.feed import BloFinCandleFeed

    started: list[str] = []
    stopped: list[str] = []
    original_start, original_stop = BloFinCandleFeed.start, BloFinCandleFeed.stop
    BloFinCandleFeed.start = lambda self: started.append("feed")  # type: ignore[method-assign]
    BloFinCandleFeed.stop = lambda self: stopped.append("feed")  # type: ignore[method-assign]
    try:
        settings = Settings(  # type: ignore[call-arg]
            _env_file=None, environment="local", telegram_trade_instructions_enabled=True
        )
        executor: Any = composition.build_governed_executor(settings, cast(Any, None))
        assert started == [] and not executor.active
        executor.activate()
        executor.activate()
        assert started == ["feed"] and executor.active
        executor.deactivate()
        executor.deactivate()
        assert stopped == ["feed"] and not executor.active
    finally:
        BloFinCandleFeed.start, BloFinCandleFeed.stop = original_start, original_stop  # type: ignore[method-assign]


def test_activate_and_deactivate_are_serialized_across_threads() -> None:
    from concurrent.futures import ThreadPoolExecutor

    from app.telegram_trade_instructions import composition
    from app.telegram_trade_instructions.feed import BloFinCandleFeed

    events: list[str] = []
    original_start, original_stop = BloFinCandleFeed.start, BloFinCandleFeed.stop
    BloFinCandleFeed.start = lambda self: events.append("start")  # type: ignore[method-assign]
    BloFinCandleFeed.stop = lambda self: events.append("stop")  # type: ignore[method-assign]
    try:
        settings = Settings(  # type: ignore[call-arg]
            _env_file=None, environment="local", telegram_trade_instructions_enabled=True
        )
        executor: Any = composition.build_governed_executor(settings, cast(Any, None))

        def churn(index: int) -> None:
            for _ in range(200):
                (executor.activate if index % 2 else executor.deactivate)()

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(churn, range(4)))
    finally:
        BloFinCandleFeed.start, BloFinCandleFeed.stop = original_start, original_stop  # type: ignore[method-assign]
    # Strictly alternating: never two starts (or two stops) in a row.
    from itertools import pairwise

    assert all(a != b for a, b in pairwise(events))
    assert events[0] == "start"
