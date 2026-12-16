"""Conversational Telegram with the sibling features: who gets which message.

With ``TELEGRAM_CONVERSATION_ENABLED`` the brain takes every owner message, so each
feature's exact-command fast path must still win before it (alerts in the router,
watchlist/status and strategy commands in the controller), and free-form wording of the
same things must reach the brain and the feature's registered intent. Every intent exists
only when its own flag is on, and every handler checks its fields against the owner's words.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, cast

import pytest

from app.telegram_conversation.brain import ConversationBrain, render_prompt
from app.telegram_conversation.intents import default_registry
from app.telegram_conversation.registry import ConversationFeatures
from app.telegram_conversation.router import UNCLEAR, ConversationRouter
from app.telegram_conversation.services import ConversationServices
from app.telegram_conversation.snapshot import SnapshotBuilder
from app.telegram_conversation.state import InMemoryConversationStore
from app.telegram_trade_instructions.alert_hook import AlertHook
from app.telegram_trade_instructions.alerts import (
    AlertArgs,
    AlertKind,
    AlertNeedsInput,
    parse_alert_command,
    watch_words,
)
from app.telegram_trade_instructions.control import ControlReply
from app.telegram_trade_instructions.control_grammar import parse_control
from app.telegram_trade_instructions.inbound import TradeInstructionInbound
from app.telegram_trade_instructions.market_conditions import MarketConditionKind
from app.telegram_trade_instructions.strategy_intent import StrategyChange, StrategyStatus
from app.telegram_trade_instructions.strategy_intent import parse as parse_strategy
from tests.test_telegram_conversation import (
    Chat,
    ConversationExecutor,
    FakeModel,
    decision,
)
from tests.test_telegram_trade_instructions_inbound import (
    RECIPIENT,
    Clock,
    FakeReplier,
    FakeStore,
    _settings,
)

COINS = frozenset({"BTC", "ETH", "SOL", "ZEC", "TAO", "HYPE"})
ALL_FLAGS: dict[str, object] = {
    "telegram_market_alerts_enabled": True,
    "telegram_watchlist_commands_enabled": True,
    "telegram_status_commands_enabled": True,
    "telegram_strategy_control_enabled": True,
    "telegram_market_conditions_enabled": True,
    "telegram_trade_control_enabled": True,
}
UNDO = {"inline_keyboard": [[{"text": "Undo", "callback_data": "x1:u"}]]}
CANCEL = {"inline_keyboard": [[{"text": "Cancel", "callback_data": "ta1:c"}]]}


# ---------------------------------------------------------------- fakes


class FakeAlerts:
    """Stands in for ``AlertHook`` (its own exact reader, no feed or database)."""

    handles = staticmethod(AlertHook.handles)

    def __init__(self) -> None:
        self.answered: list[Any] = []
        self.cancelled: list[str | None] = []

    def claims(self, text: str) -> bool:
        return self.read(text) is not None

    def read(self, text: str) -> Any:
        return parse_alert_command(text)

    def answer(self, instruction_id: Any, outcome: Any) -> tuple[str, dict[str, object] | None]:
        self.answered.append(outcome)
        if isinstance(outcome, AlertNeedsInput):
            return f"Not set: {outcome.detail}", None
        words = watch_words(outcome, volume_timeframe="5m", level_timeframe="1h")
        return f"🔔 Alert set: {words}", CANCEL

    def list_lines(self) -> list[str]:
        return []

    def cancel(self, coin: str | None) -> str:
        self.cancelled.append(coin)
        return "Cancelled the open alerts."


class FakeControl:
    """Stands in for ``TelegramControlCommands`` (``call_tool`` is the brain's entry)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def call_tool(self, name: str, arguments: dict[str, object]) -> ControlReply:
        self.calls.append((name, arguments))
        if name == "status":
            return ControlReply("Open: nothing")
        return ControlReply("✅ Watchlist updated\nTap Undo to put it back.", UNDO)


class FakeStrategy:
    """Stands in for ``StrategyControlInbound``: sends its reply with an Undo button."""

    def __init__(self, replier: FakeReplier) -> None:
        self._replier = replier
        self.runs: list[Any] = []

    def run_intent(self, intent: Any, *, message: str, update_id: int) -> str:
        self.runs.append(intent)
        status = isinstance(intent, StrategyStatus)
        text = "Strategies the bot trades per coin:" if status else "✅ Strategies changed"
        self._replier.send(text=text, keyboard=None if status else UNDO)
        return text


@dataclass
class Room:
    chat: Chat
    alerts: FakeAlerts | None
    control: FakeControl
    strategy: FakeStrategy

    def say(self, text: str, *answers: str | None) -> str:
        return self.chat.say(text, *answers)

    @property
    def keyboard(self) -> dict[str, object] | None:
        return self.chat.replier.sent[-1][1]


def room(
    *answers: str | None, executor: ConversationExecutor | None = None, **flags: object
) -> Room:
    store, replier, clock = FakeStore(), FakeReplier(), Clock()
    executor = executor or ConversationExecutor()
    settings = _settings(telegram_conversation_enabled=True, **flags)
    alerts = FakeAlerts() if settings.telegram_market_alerts_enabled else None
    inbound = TradeInstructionInbound(
        settings=settings,
        store=cast(Any, store),
        replier=replier,
        recipient=RECIPIENT,
        executor=executor,
        clock=clock,
        alerts=cast(Any, alerts),
    )
    control, strategy = FakeControl(), FakeStrategy(replier)
    inbound.attach_control(control=control, strategy=strategy)
    model = FakeModel(*answers)
    registry = default_registry(ConversationFeatures.from_settings(settings))
    state = InMemoryConversationStore()
    router = ConversationRouter(
        inbound=inbound,
        brain=ConversationBrain(registry, complete=model),
        registry=registry,
        store=state,
        snapshots=SnapshotBuilder(
            services=ConversationServices(inbound),
            clock=clock,
            hold_reason=executor.trading_hold_reason,
        ),
        clock=clock,
    )
    inbound.attach_conversation(router)
    return Room(
        Chat(inbound, store, replier, executor, model, clock, state), alerts, control, strategy
    )


def alert(**fields: Any) -> str:
    args: dict[str, Any] = {"coin": "SOL", "kind": "price_cross"}
    args.update(fields)
    return decision(intent="create_alert", args=args)


def tool(intent: str, **fields: Any) -> str:
    return decision(intent=intent, args=fields)


# ---------------------------------------------------------------- registration per flag


def test_each_intent_is_registered_only_when_its_flag_is_on() -> None:
    base = ("trade", "list", "abandon", "cancel")
    assert default_registry().names() == base
    assert default_registry(ConversationFeatures()).names() == base
    expected = {
        "alerts": ("create_alert",),
        "watchlist": ("watchlist_replace", "watchlist_add", "watchlist_remove", "status"),
        "status": ("status",),
        "strategy": ("strategy_control", "strategy_status"),
        "market_conditions": (),
        "trade_control": ("close_trade", "close_trade_at_level", "move_stop"),
    }
    for flag, names in expected.items():
        assert default_registry(ConversationFeatures(**{flag: True})).names() == base + names
    everything = default_registry(ConversationFeatures.all_on()).names()
    assert set(everything) == set(base) | {n for names in expected.values() for n in names}


def test_flags_map_onto_the_features_hooks_own_settings() -> None:
    assert ConversationFeatures.from_settings(_settings()) == ConversationFeatures()
    assert (
        ConversationFeatures.from_settings(_settings(**ALL_FLAGS)) == ConversationFeatures.all_on()
    )


def test_the_prompt_lists_only_the_registered_intents() -> None:
    off = render_prompt(default_registry()).text
    on = render_prompt(default_registry(ConversationFeatures.all_on())).text
    for name in ("create_alert", "watchlist_replace", "status", "strategy_control"):
        assert f"- {name}:" not in off
        assert f"- {name}:" in on
    assert 'data_conditions":[' not in off and 'data_conditions":[' in on
    assert "- close_trade:" not in off and "- close_trade:" in on
    assert "- move_stop:" not in off and "- move_stop:" in on


def test_the_market_condition_hint_needs_its_own_flag() -> None:
    hint = default_registry(ConversationFeatures(alerts=True)).get("trade")
    assert hint is not None and "data_conditions" not in hint.args_hint


def test_a_flag_off_intent_named_by_the_model_does_nothing() -> None:
    r = room(telegram_market_alerts_enabled=False)
    reply = r.say("pop me a message once solana touches 145", alert(price="145"))
    assert reply == UNCLEAR
    assert r.chat.replier.sent[-1][1] is None and r.control.calls == []
    r = room()  # every sibling flag off
    reply = r.say("put LINK on my radar", tool("watchlist_add", coins=["LINK"]))
    assert reply == UNCLEAR and r.control.calls == []
    reply = r.say(
        "disable the nested setup on HYPE", tool("strategy_control", coin="HYPE", action="off")
    )
    assert reply == UNCLEAR and r.strategy.runs == []


# ---------------------------------------------------------------- exact commands skip the brain


@pytest.mark.parametrize(
    "text",
    [
        "tell me when SOL hits 145",
        "alert me if BTC drops below 98k",
        "notify me when volume spikes on HYPE",
        "alert me when BTC reaches support",
        "when ETH hits 3180 and volume slows, tell me",
    ],
)
def test_exact_alert_commands_reach_the_alert_hook_without_the_brain(text: str) -> None:
    r = room(**ALL_FLAGS)
    reply = r.say(text)
    assert reply.startswith("🔔 Alert set")
    assert r.keyboard == CANCEL
    assert r.chat.model.calls == []
    assert isinstance(r.alerts, FakeAlerts) and isinstance(r.alerts.answered[0], AlertArgs)


def test_an_alert_shape_with_a_bad_piece_is_answered_by_the_hook_not_the_brain() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say("tell me when SOL hits 145 on 5m")
    assert reply.startswith("Not set:")
    assert r.chat.model.calls == []


def test_list_and_every_cancel_variant_skip_the_brain() -> None:
    r = room(**ALL_FLAGS)
    assert r.say("list")
    assert r.say("cancel alerts") == "Cancelled the open alerts."
    assert r.say("cancel all")
    assert r.say("cancel trades")
    assert r.say("cancel ETH")
    assert r.chat.model.calls == []
    assert isinstance(r.alerts, FakeAlerts)
    # "cancel trades" leaves alerts alone; the others ask the alert hook too.
    assert r.alerts.cancelled == [None, None, "ETH"]


def test_an_exact_order_still_skips_the_brain() -> None:
    r = room(**ALL_FLAGS)
    assert r.say("long ETH now sl 1467").startswith("✅")
    assert r.chat.model.calls == []


def test_alert_commands_go_to_the_brain_when_the_alert_flag_is_off() -> None:
    r = room(telegram_market_alerts_enabled=False)
    reply = r.say(
        "tell me when SOL hits 145", decision(action="chat", intent=None, reply="Not now.")
    )
    assert reply == "Not now."
    assert len(r.chat.model.calls) == 1


def test_trade_grammar_stays_off_when_only_alerts_are_on() -> None:
    r = room(telegram_trade_instructions_enabled=False, telegram_market_alerts_enabled=True)
    reply = r.say(
        "long ETH now sl 1467", decision(action="chat", intent=None, reply="Orders are off.")
    )
    assert reply == "Orders are off."
    assert r.chat.executor.armed == []


# ---------------------------------------------------------------- alerts: free-form wording


FREE_ALERT = "pop me a message once solana touches 145"


def test_free_form_alert_reaches_the_brain_and_the_registered_handler() -> None:
    assert parse_alert_command(FREE_ALERT) is None  # not an exact shape
    r = room(**ALL_FLAGS)
    reply = r.say(FREE_ALERT, alert(price="145"))
    assert reply.startswith("🔔 Alert set: SOL hits $145")
    assert r.keyboard == CANCEL
    assert len(r.chat.model.calls) == 1
    assert isinstance(r.alerts, FakeAlerts)
    assert r.alerts.answered == [AlertArgs("SOL", AlertKind.PRICE_CROSS, price=145)]  # type: ignore[arg-type]


def test_an_alert_price_the_owner_did_not_write_is_asked_not_used() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say(FREE_ALERT, alert(price="150"))
    assert "which price" in reply.lower()
    assert isinstance(r.alerts, FakeAlerts) and r.alerts.answered == []
    pending = r.chat.pending
    assert pending is not None and pending.intent == "create_alert"


def test_an_alert_coin_the_owner_did_not_write_is_asked() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say("pop me a message once it touches 145", alert(coin="ETH", price="145"))
    assert reply == "Which coin should I watch?"
    assert isinstance(r.alerts, FakeAlerts) and r.alerts.answered == []


def test_an_unbacked_direction_or_repeat_is_dropped_not_used() -> None:
    r = room(**ALL_FLAGS)
    r.say(FREE_ALERT, alert(price="145", direction="above", repeat=True, cooldown_minutes=5))
    assert isinstance(r.alerts, FakeAlerts)
    (armed,) = r.alerts.answered
    assert armed.direction is None and armed.repeat is False and armed.cooldown_minutes is None


def test_a_written_direction_repeat_and_expiry_are_kept() -> None:
    r = room(**ALL_FLAGS)
    text = "buzz me every time solana drops below 140 for a week"
    r.say(text, alert(price="140", direction="below", repeat=True, expiry_hours="168"))
    assert isinstance(r.alerts, FakeAlerts)
    (armed,) = r.alerts.answered
    assert (armed.direction, armed.repeat, armed.expiry_hours) == ("below", True, 168)


def test_a_conflicting_direction_is_asked() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say("buzz me when solana drops below 140", alert(price="140", direction="above"))
    assert "above or below" in reply
    assert isinstance(r.alerts, FakeAlerts) and r.alerts.answered == []


def test_volume_and_level_alerts_need_their_words() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say("pop me a message about SOL", alert(kind="volume_spike"))
    assert "volume" in reply
    reply = r.say("pop me a message about SOL again", alert(kind="level_touch"))
    assert "support" in reply
    assert isinstance(r.alerts, FakeAlerts) and r.alerts.answered == []
    r.say("ping me if volume picks up on HYPE", alert(coin="HYPE", kind="volume_spike"))
    assert r.alerts.answered[0].kind is AlertKind.VOLUME_SPIKE


def test_an_alert_question_asks_and_only_a_plain_yes_arms_it() -> None:
    r = room(**ALL_FLAGS)
    question = "could you pop me a message once solana touches 145?"
    reply = r.say(question, alert(price="145"))
    assert reply == "Alert: SOL hits $145. Do you want me to do it?"
    assert isinstance(r.alerts, FakeAlerts) and r.alerts.answered == []
    reply = r.say("yes", alert(price="145"))
    assert reply.startswith("🔔 Alert set: SOL hits $145")
    assert len(r.alerts.answered) == 1


def test_a_negated_alert_is_never_set() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say("don't pop me a message when solana touches 145", alert(price="145"))
    assert reply == "Understood, nothing changed."
    assert isinstance(r.alerts, FakeAlerts) and r.alerts.answered == []


# ---------------------------------------------------------------- watchlist and status


def test_watchlist_phrasing_the_grammar_does_not_read_reaches_the_intent() -> None:
    text = "get SOL on the watchlist in place of TAO please"
    assert parse_control(text, lambda coin: True) is None
    r = room(**ALL_FLAGS)
    reply = r.say(text, tool("watchlist_replace", coins_out=["TAO"], coins_in=["SOL"]))
    assert reply.startswith("✅ Watchlist updated")
    assert r.keyboard == UNDO  # its own Undo button
    assert r.control.calls == [("watchlist_replace", {"coins_out": ["TAO"], "coins_in": ["SOL"]})]


def test_a_swapped_watchlist_reading_is_asked_not_applied() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say(
        "get SOL on the watchlist in place of TAO please",
        tool("watchlist_replace", coins_out=["SOL"], coins_in=["TAO"]),
    )
    assert reply.startswith("Which coins should I stop watching")
    assert r.control.calls == []


def test_add_and_remove_need_wording_and_coins_the_owner_wrote() -> None:
    r = room(**ALL_FLAGS)
    r.say("put LINK on my radar", tool("watchlist_add", coins=["LINK"]))
    assert parse_control("take HYPE off my radar please", lambda coin: True) is None
    r.say("take HYPE off my radar please", tool("watchlist_remove", coins=["HYPE"]))
    assert [c[0] for c in r.control.calls] == ["watchlist_add", "watchlist_remove"]
    reply = r.say("put LINK on my radar", tool("watchlist_add", coins=["DOGE"]))
    assert reply == "Which coins should I start watching? Name them."
    reply = r.say("take it off the radar", tool("watchlist_add", coins=["LINK"]))  # wrong verb
    assert reply.startswith("Which coins") or reply.startswith("Do you want")
    assert len(r.control.calls) == 2


def test_a_watchlist_question_never_changes_it() -> None:
    assert parse_control("should I watch SOL?", lambda coin: True) is None
    r = room(**ALL_FLAGS)
    reply = r.say("should I watch SOL?", tool("watchlist_add", coins=["SOL"]))
    assert reply == "Watch SOL. Do you want me to do it?"
    assert r.control.calls == []
    reply = r.say("yes", tool("watchlist_add", coins=["SOL"]))
    assert reply.startswith("✅ Watchlist updated") and r.keyboard == UNDO
    assert r.control.calls == [("watchlist_add", {"coins": ["SOL"]})]


def test_status_wording_reaches_the_read_only_intent() -> None:
    r = room(**ALL_FLAGS)
    assert r.say("how are my positions looking?", tool("status", kind="open")) == "Open: nothing"
    assert r.control.calls == [("status", {"kind": "open"})]
    reply = r.say("how are my positions looking?", tool("status", kind="nonsense"))
    assert reply == UNCLEAR and len(r.control.calls) == 1


# ---------------------------------------------------------------- strategy control


def test_strategy_phrasing_the_grammar_does_not_read_reaches_the_intent() -> None:
    text = "disable the nested setup on HYPE"
    assert parse_strategy(text, {"HYPE"}) is None
    r = room(**ALL_FLAGS)
    reply = r.say(text, tool("strategy_control", coin="HYPE", strategy="nested", action="off"))
    assert reply == "✅ Strategies changed" and r.keyboard == UNDO
    assert r.strategy.runs == [StrategyChange(action="off", coins=("HYPE",), families=("nested",))]


def test_strategy_fields_must_match_the_owners_words() -> None:
    r = room(**ALL_FLAGS)
    text = "disable the nested setup on HYPE"
    reply = r.say(text, tool("strategy_control", coin="HYPE", strategy="sfp", action="off"))
    assert "Which strategy" in reply
    reply = r.say(text, tool("strategy_control", coin="HYPE", strategy="nested", action="on"))
    assert "on or off" in reply
    reply = r.say(text, tool("strategy_control", coin="ZEC", strategy="nested", action="off"))
    assert reply.startswith("Which coin")
    assert r.strategy.runs == []


def test_pause_and_resume_read_like_the_exact_grammar() -> None:
    r = room(**ALL_FLAGS)
    r.say("freeze everything on ZEC for now", tool("strategy_control", coin="ZEC", action="pause"))
    r.say(
        "freeze the nested setup on HYPE",
        tool("strategy_control", coin="HYPE", strategy="nested", action="pause"),
    )
    assert r.strategy.runs == [
        StrategyChange(action="pause", coins=("ZEC",), families=()),
        StrategyChange(action="off", coins=("HYPE",), families=("nested",)),
    ]


def test_a_strategy_question_never_changes_anything() -> None:
    r = room(**ALL_FLAGS)
    question = "should I disable the nested setup on HYPE?"
    reply = r.say(question, tool("strategy_control", coin="HYPE", strategy="nested", action="off"))
    assert reply == "Turn off Nested on HYPE. Do you want me to do it?"
    assert r.strategy.runs == []
    reply = r.say("yes", tool("strategy_control", coin="HYPE", strategy="nested", action="off"))
    assert reply == "✅ Strategies changed" and r.keyboard == UNDO
    assert len(r.strategy.runs) == 1


def test_strategy_status_is_read_only_and_uses_only_a_coin_the_owner_wrote() -> None:
    r = room(**ALL_FLAGS)
    r.say("what is running on ETH right now", tool("strategy_status", coin="ETH"))
    r.say("what is running right now", tool("strategy_status", coin="ETH"))
    assert r.strategy.runs == [StrategyStatus(coins=("ETH",)), StrategyStatus(coins=())]


# ---------------------------------------------------------------- market conditions on a trade


CONDITIONAL = (
    "I want to buy ethereum at 1480, stop 1450, only when the funding rate is negative, half risk"
)


def trade_with(*conditions: dict[str, Any], **fields: Any) -> str:
    args: dict[str, Any] = {
        "side": "long",
        "coin": "ETH",
        "entry": "level",
        "level": "1480",
        "stop": {"kind": "price", "value": "1450"},
        "risk_r": "0.5",
        "data_conditions": list(conditions),
    }
    args.update(fields)
    return decision(args=args)


FUNDING = {"kind": "funding", "comparator": "below", "threshold": "0"}


def test_a_trade_carries_a_market_condition_checked_against_the_owners_words() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say(CONDITIONAL, trade_with(FUNDING))
    assert reply.startswith("✅"), reply
    (plan,) = r.chat.executor.armed
    (condition,) = plan.instruction.conditions.data
    assert condition.kind is MarketConditionKind.FUNDING and condition.comparator == "below"


def test_an_invented_market_condition_number_is_asked() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say(CONDITIONAL, trade_with({**FUNDING, "threshold": "-0.05"}))
    assert "match the numbers" in reply
    assert r.chat.executor.armed == []


def test_a_market_condition_the_owner_did_not_name_is_refused() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say(
        "buy ethereum at 1480, stop 1450, half risk",
        trade_with({"kind": "cvd", "comparator": "rising", "candles": 3, "timeframe": "5m"}),
    )
    assert "not in your message" in reply
    assert r.chat.executor.armed == []


def test_market_conditions_are_refused_with_their_flag_off() -> None:
    r = room(telegram_market_conditions_enabled=False)
    reply = r.say(CONDITIONAL, trade_with(FUNDING))
    assert "aren't switched on" in reply and r.chat.executor.armed == []


def test_a_conditional_question_asks_before_placing_the_trade() -> None:
    r = room(**ALL_FLAGS)
    reply = r.say(CONDITIONAL + "?", trade_with(FUNDING))
    assert reply.endswith("Do you want me to place it?")
    assert r.chat.executor.armed == []


# ---------------------------------------------------------------- composition


def test_composition_registers_the_flagged_intents_in_the_brains_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.telegram_trade_instructions import composition

    seen: list[str] = []
    real = ConversationBrain

    class Spy(real):  # type: ignore[valid-type, misc]
        def __init__(self, registry: Any, *, complete: Any) -> None:
            super().__init__(registry, complete=complete)
            seen.extend(registry.names())

    monkeypatch.setattr("app.telegram_conversation.brain.ConversationBrain", Spy)
    control, strategy = FakeControl(), object()
    inbound = composition.build_trade_instruction_inbound(
        _settings(telegram_conversation_enabled=True, **ALL_FLAGS),
        cast(Any, lambda: None),
        organization_id=RECIPIENT.organization_id,
        user_id=RECIPIENT.user_id,
        bot_id="bot",
        chat_id="42",
        control_commands=control,
        strategy_control=strategy,
    )
    assert inbound is not None and inbound.conversation_enabled
    assert inbound.control is control and inbound.strategy is strategy
    assert {"create_alert", "watchlist_add", "status", "strategy_control"} <= set(seen)
    assert inbound.alerts is not None  # the alert hook is built when its flag is on


# ---------------------------------------------------------------- controller routing


class _ConversationInstructions:
    """Stands in for a ``TradeInstructionInbound`` with the conversation attached: it
    claims every owner message, like the real one."""

    conversation_enabled = True
    is_instruction_callback = staticmethod(TradeInstructionInbound.is_instruction_callback)

    def __init__(self) -> None:
        self.messages: list[str] = []
        self.checks: list[Any] = []

    @staticmethod
    def claims_message(text: str) -> bool:
        return bool(text.strip())

    def handle_message(
        self,
        *,
        update_id: int,
        message_id: str | None,
        text: str,
        sent_at_epoch: int | None,
        order_check: Any = None,
    ) -> bool:
        self.messages.append(text)
        self.checks.append(order_check)
        return True

    def handle_callback(self, **_kw: object) -> None: ...

    def sweep_expired(self) -> int:
        return 0


def test_the_controller_gives_each_features_exact_commands_to_its_own_hook_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.telegram_paper_agent.errors import PaperTelegramTenantError
    from app.telegram_trade_instructions.strategy_control import (
        StrategyControlInbound,
        undo_callback_data,
    )
    from tests.test_telegram_paper_activation import _world
    from tests.test_telegram_strategy_control import ORG, _FakeControl
    from tests.test_telegram_trade_instructions_routing import _callback, _message

    class FakeControlCommands:
        def __init__(self) -> None:
            self.messages: list[str] = []

        @staticmethod
        def claims_message(text: str) -> bool:
            return parse_control(text) is not None

        @staticmethod
        def is_instruction_callback(data: str | None) -> bool:
            return bool(data) and str(data).startswith("tw1:")

        def handle_message(self, **kwargs: Any) -> bool:
            self.messages.append(str(kwargs["text"]))
            return True

        def handle_callback(self, **_kw: object) -> None: ...

    undo = undo_callback_data(uuid.uuid4(), organization_id=ORG, bot_token="t")
    assert StrategyControlInbound.is_callback(undo)
    world = _world(
        updates=(
            _message(51, "turn off Nested on HYPE"),
            _message(52, "Watch SOL and LINK instead of TAO and HYPE"),
            _message(53, "cancel alerts"),
            _message(54, "tell me when SOL hits 145"),
            _message(55, "disable the nested setup on HYPE"),
            _callback(56, undo),
        )
    )
    strategy, control, instructions = (
        _FakeControl(),
        FakeControlCommands(),
        _ConversationInstructions(),
    )
    world.controller._strategy_control = strategy  # type: ignore[assignment]
    world.controller._control_commands = control  # type: ignore[assignment]
    world.controller._trade_instructions = instructions  # type: ignore[assignment]
    world.controller.arm()

    def _agent_message(**kwargs: object) -> None:
        raise PaperTelegramTenantError("not under test")

    monkeypatch.setattr(world.agent, "handle_inbound_message", _agent_message)
    world.controller.poll_once()
    assert strategy.messages == ["turn off Nested on HYPE"]
    assert strategy.callbacks == [undo]
    assert control.messages == ["Watch SOL and LINK instead of TAO and HYPE"]
    # Alert commands, cancel/list and free-form wording go to the conversation, which
    # reads the alert command itself (its fast path) and the rest with the brain.
    assert instructions.messages == [
        "cancel alerts",
        "tell me when SOL hits 145",
        "disable the nested setup on HYPE",
    ]


def test_without_the_conversation_the_instruction_handler_keeps_its_old_order() -> None:
    from tests.test_telegram_paper_activation import _world
    from tests.test_telegram_strategy_control import _FakeControl
    from tests.test_telegram_trade_instructions_routing import _FakeInstructions, _message

    world = _world(
        updates=(_message(61, "long ETH now sl 3120"), _message(62, "turn off Nested on HYPE"))
    )
    strategy, instructions = _FakeControl(), _FakeInstructions()
    world.controller._strategy_control = strategy  # type: ignore[assignment]
    world.controller._trade_instructions = instructions  # type: ignore[assignment]
    world.controller.arm()
    world.controller.poll_once()
    assert instructions.messages == ["long ETH now sl 3120"]
    assert strategy.messages == ["turn off Nested on HYPE"]


def test_the_controller_hands_the_order_check_to_the_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit TG4-01/04: the conversation owns every message, so it gets the freshness
    verdict and refuses only what would act (questions are still answered)."""

    from tests.test_telegram_paper_activation import _world
    from tests.test_telegram_trade_instructions_routing import _message

    stale = _message(72, "long ETH now sl 3120")
    stale = stale.model_copy(update={"sent_at_epoch": (stale.sent_at_epoch or 0) - 121})
    world = _world(
        updates=(
            _message(71, "long ETH now sl 3120"),
            stale,
            _message(73, "how is ETH?").model_copy(update={"forwarded": True}),
        )
    )
    instructions = _ConversationInstructions()
    world.controller._trade_instructions = instructions  # type: ignore[assignment]
    world.controller.arm()
    world.controller.poll_once()
    assert instructions.messages == ["long ETH now sl 3120", "long ETH now sl 3120", "how is ETH?"]
    fresh, old, forwarded = instructions.checks
    assert fresh is not None and fresh.refusal is None
    assert old.refusal is not None and old.refusal.reason == "order_stale"
    assert forwarded.refusal is not None and forwarded.refusal.reason == "order_forwarded"
