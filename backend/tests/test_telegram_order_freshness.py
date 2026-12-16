"""Audit TG4-01/TG4-04: stale, forwarded, edited and kill-switch-queued Telegram orders.

An order message (open, close, partial close, move stop, cancel) runs only when it is
fresh (Telegram ``message.date`` within ``TELEGRAM_ORDER_MAX_AGE_SECONDS`` of server
UTC now), typed by the owner (not forwarded, not edited) and sent after the latest kill
switch release. Anything else is refused with a plain reply, a structured log line and
no execution. The sender checks (binding, allowlist) still run first.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from structlog.testing import capture_logs

from app.core.config import Settings
from app.telegram_activation.intake import HttpTelegramUpdateSource, parse_telegram_update
from app.telegram_activation.order_gate import (
    KillSwitchReleases,
    OrderCheck,
    check_order_message,
)
from app.telegram_activation.runtime import TelegramPaperRuntime
from app.telegram_paper_agent.errors import PaperTelegramTenantError
from app.telegram_security.clock import FrozenClock
from app.telegram_trade_control.commands import read_command
from tests.support.phase5_market import EVALUATED_AT
from tests.support.telegram_security import BOT
from tests.test_telegram_conversation import decision, make_chat, price_stop, trade
from tests.test_telegram_paper_activation import _world
from tests.test_telegram_trade_instructions_inbound import NOW, FakeExecutor
from tests.test_telegram_trade_instructions_inbound import _world as _inbound_world
from tests.test_telegram_trade_instructions_routing import _FakeInstructions, _message

NOW_EPOCH = int(EVALUATED_AT.timestamp())
MAX_AGE = 120


# ---------------------------------------------------------------- the pure check


def _check(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "sent_at_epoch": NOW_EPOCH,
        "forwarded": False,
        "edited": False,
        "now": EVALUATED_AT,
        "max_age_seconds": MAX_AGE,
        "released_at": None,
    }
    values.update(overrides)
    return check_order_message(**values)


def test_setting_defaults_to_two_minutes() -> None:
    assert Settings(_env_file=None).telegram_order_max_age_seconds == 120  # type: ignore[call-arg]


def test_fresh_order_passes_and_the_boundary_is_inclusive() -> None:
    assert _check() is None
    assert _check(sent_at_epoch=NOW_EPOCH - MAX_AGE) is None  # exactly the limit: allowed
    refused = _check(sent_at_epoch=NOW_EPOCH - MAX_AGE - 1)
    assert refused is not None and refused.reason == "order_stale"
    assert refused.age_seconds == MAX_AGE + 1
    assert "nothing was done" in refused.text.lower()


def test_stale_missing_forwarded_and_edited_are_refused() -> None:
    assert _check(sent_at_epoch=NOW_EPOCH - 3600).reason == "order_stale"
    assert _check(sent_at_epoch=None).reason == "order_date_missing"
    assert _check(forwarded=True).reason == "order_forwarded"
    assert _check(edited=True).reason == "order_edited"
    assert "forwarded" in _check(forwarded=True).text
    assert "edited" in _check(edited=True).text


def test_order_sent_before_the_latest_release_is_refused() -> None:
    released = EVALUATED_AT - timedelta(seconds=10)
    before = _check(sent_at_epoch=NOW_EPOCH - 30, released_at=released)
    assert before is not None and before.reason == "order_before_kill_switch_release"
    assert "kill switch" in before.text
    assert _check(sent_at_epoch=NOW_EPOCH - 5, released_at=released) is None
    unverified = _check(release_unverified=True)
    assert unverified is not None and unverified.reason == "kill_switch_release_unverified"


def test_releases_keep_the_latest_of_the_database_and_what_was_observed() -> None:
    db_time = EVALUATED_AT - timedelta(minutes=5)
    releases = KillSwitchReleases(lambda: db_time)
    assert releases.latest() == db_time
    releases.note_release(EVALUATED_AT)
    assert releases.latest() == EVALUATED_AT
    assert KillSwitchReleases().latest() is None


# ---------------------------------------------------------------- the update parser


def _raw_message(**extra: Any) -> dict[str, Any]:
    message = {
        "message_id": 7,
        "date": NOW_EPOCH,
        "chat": {"id": 42, "type": "private"},
        "from": {"id": 42},
        "text": "long ETH now sl 3120",
    }
    message.update(extra)
    return {"update_id": 5, "message": message}


@pytest.mark.parametrize(
    "field",
    [
        {"forward_origin": {"type": "user", "date": 1}},
        {"forward_date": 1},
        {"forward_from": {"id": 9}},
        {"forward_from_chat": {"id": -9, "type": "channel"}},
        {"forward_sender_name": "someone"},
    ],
)
def test_parser_marks_forwarded_messages(field: dict[str, Any]) -> None:
    parsed = parse_telegram_update(_raw_message(**field), body_size=200)
    assert parsed.kind == "message" and parsed.forwarded is True and parsed.edited is False


def test_parser_marks_edits_and_rejects_edited_message_updates() -> None:
    parsed = parse_telegram_update(_raw_message(edit_date=NOW_EPOCH), body_size=200)
    assert parsed.kind == "message" and parsed.edited is True
    plain = parse_telegram_update(_raw_message(), body_size=200)
    assert (plain.forwarded, plain.edited, plain.sent_at_epoch) == (False, False, NOW_EPOCH)
    raw = _raw_message()
    edited = parse_telegram_update(
        {"update_id": 6, "edited_message": raw["message"]}, body_size=200
    )
    assert edited.kind == "rejected" and edited.rejection == "edited_message"


def test_polling_never_subscribes_to_edited_messages() -> None:
    bodies: list[dict[str, Any]] = []

    class _Response:
        status_code = 200

        @staticmethod
        def json() -> dict[str, Any]:
            return {"ok": True, "result": []}

    def _post(url: str, **kwargs: Any) -> _Response:
        bodies.append(kwargs["json"])
        return _Response()

    source = HttpTelegramUpdateSource(
        token="123456:simulated-token-value",
        timeout_seconds=5,
        network_permitted=True,
        http_post=_post,
    )
    source.fetch(offset=None, limit=5)
    assert bodies[0]["allowed_updates"] == ["message", "callback_query"]


# ---------------------------------------------------------------- the controller


class _FakeTradeControl:
    def __init__(self) -> None:
        self.messages: list[str] = []

    @staticmethod
    def claims_message(text: str) -> bool:
        return read_command(text) is not None

    @staticmethod
    def is_callback(data: str | None) -> bool:
        return False

    def handle_message(self, *, text: str, **_kw: object) -> bool:
        self.messages.append(text)
        return True

    def handle_callback(self, **_kw: object) -> None:
        raise AssertionError("no callbacks")


def _controller(monkeypatch: pytest.MonkeyPatch, *updates: Any) -> Any:
    world = _world(updates=updates)
    control, instructions = _FakeTradeControl(), _FakeInstructions()
    world.controller._command_handlers = (control,)
    world.controller._trade_instructions = instructions  # type: ignore[assignment]
    replies: list[str] = []
    world.controller._order_reply = replies.append
    world.controller.arm()
    agent: list[str] = []

    def _agent_message(**kwargs: object) -> None:
        agent.append(str(kwargs.get("text")))
        raise PaperTelegramTenantError("not under test")

    monkeypatch.setattr(world.agent, "handle_inbound_message", _agent_message)
    return world, control, instructions, replies, agent


def _aged(update_id: int, text: str, age: int | None, **kw: Any) -> Any:
    sent = None if age is None else NOW_EPOCH - age
    return _message(update_id, text).model_copy(update={"sent_at_epoch": sent, **kw})


def test_stale_orders_are_refused_with_a_reply_and_not_executed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, control, instructions, replies, _ = _controller(
        monkeypatch,
        _aged(11, "close ETH now", MAX_AGE + 1),
        _aged(12, "long ETH now sl 3120", 3600),
        _aged(13, "move ETH stop to BE", None),
    )
    with capture_logs() as logs:
        result = world.controller.poll_once()
    assert control.messages == [] and instructions.messages == []
    assert (result.applied, result.rejected) == (0, 3)
    assert len(replies) == 3 and all("nothing was done" in r.lower() for r in replies)
    refused = [row for row in logs if row["event"] == "telegram_order_refused"]
    assert [row["reason"] for row in refused] == [
        "order_stale",
        "order_stale",
        "order_date_missing",
    ]
    assert refused[0]["age_seconds"] == MAX_AGE + 1 and refused[0]["update_id"] == 11
    cursor = world.controller.cursor_store.get_cursor(bot_id=BOT)
    assert cursor is not None and cursor.last_update_id == 13  # not retried later


def test_fresh_and_boundary_orders_still_run(monkeypatch: pytest.MonkeyPatch) -> None:
    world, control, instructions, replies, _ = _controller(
        monkeypatch,
        _aged(21, "close ETH now", 0),
        _aged(22, "long ETH now sl 3120", MAX_AGE),
    )
    result = world.controller.poll_once()
    assert control.messages == ["close ETH now"]
    assert instructions.messages == ["long ETH now sl 3120"]
    assert (result.applied, result.rejected) == (2, 0) and replies == []


def test_forwarded_and_edited_orders_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    world, control, instructions, replies, agent = _controller(
        monkeypatch,
        _aged(31, "close ETH now", 0, forwarded=True),
        _aged(32, "long ETH now sl 3120", 0, edited=True),
        _aged(33, "should I long ETH?", 0, forwarded=True),
    )
    world.controller.poll_once()
    assert control.messages == [] and instructions.messages == []
    assert len(replies) == 2
    assert "forwarded" in replies[0] and "edited" in replies[1]
    assert agent == ["should I long ETH?"]  # chat is not an order: still answered


def test_order_queued_during_the_kill_switch_is_not_executed_after_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bot stops polling while the kill switch is on, so Telegram queues the owner's
    messages; after release they arrive within the age limit and must not run."""

    released = EVALUATED_AT - timedelta(seconds=20)
    world, control, instructions, replies, _ = _controller(
        monkeypatch,
        _aged(41, "close ETH now", 60),  # sent while the switch was on
        _aged(42, "long ETH now sl 3120", 30),  # also before the release
        _aged(43, "long ETH now sl 3120", 5),  # after the release: a new order
    )
    world.controller.note_kill_switch_released(released)
    result = world.controller.poll_once()
    assert control.messages == []
    assert instructions.messages == ["long ETH now sl 3120"]
    assert (result.applied, result.rejected) == (1, 2)
    assert all("kill switch" in reply for reply in replies) and len(replies) == 2


def test_unreadable_release_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    world, control, _, replies, _ = _controller(monkeypatch, _aged(51, "close ETH now", 0))

    def _boom() -> None:
        raise RuntimeError("database down")

    world.controller._order_releases = KillSwitchReleases(_boom)
    world.controller.poll_once()
    assert control.messages == [] and len(replies) == 1


def test_a_foreign_sender_is_still_refused_by_the_allowlist_without_a_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    foreign = _aged(61, "close all", 0).model_copy(update={"telegram_user_id": "someone-else"})
    stale_foreign = _aged(62, "close all", 999).model_copy(
        update={"telegram_user_id": "someone-else"}
    )
    other_chat = _aged(63, "close all", 0).model_copy(update={"chat_id": "999"})
    world, control, _, replies, _ = _controller(monkeypatch, foreign, stale_foreign, other_chat)
    result = world.controller.poll_once()
    assert control.messages == [] and replies == []
    assert (result.applied, result.rejected) == (0, 3)


def test_runtime_notes_the_release_when_the_kill_switch_turns_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.telegram_activation.runtime as runtime_module

    class _Controller:
        def __init__(self) -> None:
            self.released: list[Any] = []

        def note_kill_switch_released(self, at: Any) -> None:
            self.released.append(at)

        def set_trade_instructions_active(self, active: bool) -> None: ...

    controller = _Controller()
    runtime = TelegramPaperRuntime(
        settings=Settings(_env_file=None, environment="local"),  # type: ignore[call-arg]
        session_factory=Any,  # type: ignore[arg-type]
        clock=FrozenClock(EVALUATED_AT),
        worker_id="w",
        posture="projection",
        controller=controller,  # type: ignore[arg-type]
    )
    monkeypatch.setattr(runtime_module, "try_acquire_runtime_lease", lambda *a, **k: True)
    states = iter([False, True, True, False, False])
    monkeypatch.setattr(runtime, "_kill_switch_active", lambda: next(states))
    for _ in range(5):
        runtime._lane_gate()
    assert controller.released == [EVALUATED_AT]  # once, on the on -> off edge


# ---------------------------------------------------------------- the conversation


def test_conversation_refuses_order_intents_but_still_answers_questions() -> None:
    chat = make_chat(executor=None)
    check = OrderCheck(refusal=_check(forwarded=True))
    chat.update_id = 1
    chat.inbound.handle_message(
        update_id=1, message_id="m1", text="long ETH now sl 1467", order_check=check
    )
    assert chat.rows == [] and "forwarded" in chat.replier.sent[-1][0]
    chat.model.queue(trade(stop=price_stop("1467")))
    chat.inbound.handle_message(
        update_id=2, message_id="m2", text="go long ETH now, stop at 1467", order_check=check
    )
    assert chat.rows == [] and "forwarded" in chat.replier.sent[-1][0]
    chat.model.queue(decision(action="answer", intent=None, reply="ETH is quiet today."))
    chat.inbound.handle_message(
        update_id=3, message_id="m3", text="how is ETH doing", order_check=check
    )
    assert chat.replier.sent[-1][0] == "ETH is quiet today."


def test_pending_question_from_before_the_release_cannot_be_confirmed() -> None:
    ask = decision(
        action="ask",
        intent="trade",
        args={"side": "long", "coin": "ETH", "entry": "now"},
        reply="Where should the stop go?",
    )
    seen: list[Any] = []
    for check in (OrderCheck(), OrderCheck(released_at=NOW + timedelta(minutes=1))):
        chat = make_chat()
        chat.say("long ETH", ask)
        assert chat.pending is not None
        chat.clock.now = NOW + timedelta(minutes=2)
        chat.model.queue(trade(stop=price_stop("1467")))
        chat.inbound.handle_message(update_id=9, message_id="m9", text="1467", order_check=check)
        seen.append(chat.model.calls[-1][1]["pending_question"])
    # Without a release the answer continues the question; after a release it does not.
    assert seen[0] is not None and seen[1] is None


# ---------------------------------------------------------------- armed level orders


def test_armed_level_order_from_before_the_release_never_triggers() -> None:
    world = _inbound_world(FakeExecutor())
    world.inbound.handle_message(update_id=1, message_id="m", text="short ETH @3180 sl 3220")
    (row,) = world.store.rows.values()
    row.fields["venue_algo_id"] = None
    assert row.state == "armed"
    release = NOW + timedelta(minutes=5)
    world.inbound._released_at = lambda: release
    world.clock.now = release + timedelta(seconds=30)
    assert world.inbound.try_trigger(row.id) is False
    assert world.inbound.ensure_watching() == 0
    assert (row.state, row.fields["reason"]) == ("cancelled", "kill_switch_released")
    assert "kill switch" in world.replier.sent[-1][0]
