"""PR 669 x PR 670: close / close-at-level / move-stop as conversation intents.

The model only proposes. Each case scripts a model answer that would close or move
something and shows that code re-reads the owner's own words first: the coin must be named
(or be the one open trade), "all" must be explicit, prices must be written by the owner,
and a question or a musing only asks "Do you want me to do it?".
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pytest

from app.telegram_control_registry import build_trade_control_service
from app.telegram_conversation.intents import default_registry
from app.telegram_conversation.registry import ConversationFeatures
from app.telegram_trade_control.service import ControlReply
from tests.test_telegram_conversation import Chat, ConversationExecutor, decision, make_chat
from tests.test_telegram_trade_instructions_inbound import _settings

D = Decimal


@dataclass
class FakeTradeControl:
    open: list[str] | None = field(default_factory=lambda: ["ETH"])
    calls: list[tuple[str, Any, str | None]] = field(default_factory=list)
    refuse: dict[str, str] = field(default_factory=dict)  # intent name -> refusal reply

    def open_coins(self) -> list[str] | None:
        return self.open

    def close_trade(self, args: Any, *, source_key: str | None) -> ControlReply:
        self.calls.append(("close_trade", args, source_key))
        if "close_trade" in self.refuse:
            return ControlReply(self.refuse["close_trade"], "refused")
        return ControlReply("Closing now: ok", "close_requested")

    def close_at_level(self, args: Any, *, source_key: str | None) -> ControlReply:
        self.calls.append(("close_trade_at_level", args, source_key))
        if "close_trade_at_level" in self.refuse:
            return ControlReply(self.refuse["close_trade_at_level"], "refused")
        return ControlReply("Close at level set", "close_at_requested")

    def move_stop(self, args: Any, *, source_key: str | None) -> ControlReply:
        self.calls.append(("move_stop", args, source_key))
        if "move_stop" in self.refuse:
            return ControlReply(self.refuse["move_stop"], "refused")
        return ControlReply("Stop moved", "stop_move_requested")


def chat_with(control: FakeTradeControl | None = None, *, enabled: bool = True) -> tuple[Chat, Any]:
    control = control or FakeTradeControl()
    features = ConversationFeatures(trade_control=enabled)
    chat = make_chat(executor=ConversationExecutor(), registry=default_registry(features))
    chat.inbound.attach_control(trade_control=control)
    return chat, control


def close(**args: Any) -> str:
    return decision(intent="close_trade", args={"all_trades": False, **args})


def close_at(**args: Any) -> str:
    return decision(intent="close_trade_at_level", args=args)


def stop(**args: Any) -> str:
    return decision(intent="move_stop", args=args)


def test_intents_register_only_when_the_flag_is_on() -> None:
    off = default_registry(ConversationFeatures())
    on = default_registry(ConversationFeatures(trade_control=True))
    names = {"close_trade", "close_trade_at_level", "move_stop"}
    assert names.isdisjoint(off.names()) and names <= set(on.names())
    assert ConversationFeatures.from_settings(
        _settings(telegram_trade_control_enabled=True)
    ).trade_control
    assert not ConversationFeatures.from_settings(_settings()).trade_control


def test_service_is_built_only_with_the_flag_and_a_bot_token() -> None:
    from uuid import uuid4

    off = _settings(telegram_trade_control_enabled=False)
    assert build_trade_control_service(off, None, organization_id=uuid4(), user_id=uuid4()) is None  # type: ignore[arg-type]


def test_close_runs_the_typed_intent_for_the_named_coin() -> None:
    chat, control = chat_with(FakeTradeControl(open=["ETH", "SOL"]))
    reply = chat.say("get rid of the ethereum position", close(coin="ETH"))
    assert reply == "Closing now: ok"
    ((name, args, key),) = control.calls
    assert name == "close_trade" and args.coin == "ETH" and args.fraction == 1
    assert key is not None and key.endswith(f":{chat.update_id}")


def test_the_owners_coin_beats_the_models_coin() -> None:
    chat, control = chat_with(FakeTradeControl(open=["ETH", "SOL"]))
    chat.say("close SOL please", close(coin="ETH"))
    assert control.calls[0][1].coin == "SOL"


def test_a_model_coin_the_owner_did_not_write_is_not_used_when_two_are_open() -> None:
    chat, control = chat_with(FakeTradeControl(open=["ETH", "SOL"]))
    reply = chat.say("close it", close(coin="ETH"))
    assert reply == "Which coin? You have ETH, SOL open." and control.calls == []
    # The answer names the coin: now it runs.
    chat.say("ETH", close(coin="ETH"))
    assert control.calls[0][1].coin == "ETH"


def test_the_single_open_trade_is_used_when_no_coin_is_named() -> None:
    chat, control = chat_with(FakeTradeControl(open=["SOL"]))
    chat.say("close that one", close())
    assert control.calls[0][1].coin == "SOL"
    other, other_control = chat_with(FakeTradeControl(open=["SOL"]))
    reply = other.say("close that one", close(coin="ETH"))  # the model contradicts the book
    assert other_control.calls == [] and reply.startswith("Which coin?")


def test_nothing_open_is_said_plainly() -> None:
    chat, control = chat_with(FakeTradeControl(open=[]))
    assert chat.say("close that one", close()) == "You have no open bot trade."
    assert control.calls == []


def test_close_all_needs_the_owner_to_say_all() -> None:
    chat, control = chat_with(FakeTradeControl(open=["ETH", "SOL"]))
    reply = chat.say("close it", close(all_trades=True))
    assert reply.startswith("Which coin?") and control.calls == []
    chat.say("close everything", close(all_trades=True))
    assert control.calls[0][1].all_trades is True and control.calls[0][1].coin is None


def test_not_all_is_not_all() -> None:
    chat, control = chat_with(FakeTradeControl(open=["ETH", "SOL"]))
    reply = chat.say("close ETH, not all of them", close(all_trades=True, coin="ETH"))
    assert control.calls[0][1].coin == "ETH" and not control.calls[0][1].all_trades
    assert reply == "Closing now: ok"
    other, other_control = chat_with(FakeTradeControl(open=["ETH", "SOL"]))
    other.say("don't close all of them", close(all_trades=True))
    assert other_control.calls == []


@pytest.mark.parametrize(
    "text",
    [
        "should I close ETH?",
        "thinking about closing ETH",
        "maybe close ETH later",
        "what if I close ETH now",
    ],
)
def test_a_question_or_musing_asks_and_only_a_plain_yes_closes(text: str) -> None:
    chat, control = chat_with()
    reply = chat.say(text, close(coin="ETH"))
    assert reply == "Close ETH now. Do you want me to do it?" and control.calls == []
    done = chat.say("yes", close(coin="SOL"))  # the model's echo is ignored
    assert done == "Closing now: ok" and control.calls[0][1].coin == "ETH"


def test_a_negation_closes_nothing() -> None:
    chat, control = chat_with()
    assert chat.say("don't close ETH", close(coin="ETH")) == "Understood, nothing changed."
    assert control.calls == []


def test_a_share_comes_from_the_owners_words_and_is_refused_by_the_service() -> None:
    chat, control = chat_with()
    chat.say("close half of ETH", close(coin="ETH"))
    assert control.calls[0][1].fraction == D("0.5")
    other, other_control = chat_with()
    reply = other.say("close ETH", close(coin="ETH", fraction="0.5"))
    assert reply.startswith("Close all of ETH, or part of it?") and other_control.calls == []


def test_close_at_level_needs_a_price_the_owner_wrote() -> None:
    chat, control = chat_with()
    reply = chat.say("close ETH when it gets to 1600", close_at(coin="ETH", level="1650"))
    assert reply == "At what price should I close ETH?" and control.calls == []
    ok, ok_control = chat_with()
    ok.say("close ETH at 1,600", close_at(coin="ETH", level="1600"))
    assert ok_control.calls[0][1].level == D("1600")


def test_close_at_level_asks_for_the_price_and_a_percent_is_not_one() -> None:
    chat, control = chat_with()
    assert chat.say("close ETH at a profit", close_at(coin="ETH")) == (
        "At what price should I close ETH?"
    )
    reply = chat.say("5%", close_at(coin="ETH", level="5"))
    assert reply == "At what price should I close ETH?" and control.calls == []
    chat.say("1600", close_at(level="1600"))
    assert control.calls[0][1].coin == "ETH" and control.calls[0][1].level == D("1600")


def test_cancelling_a_close_at_level_passes_no_level() -> None:
    chat, control = chat_with()
    chat.say("cancel the close on ETH", close_at(coin="ETH", cancel=True))
    assert control.calls[0][1].level is None
    # A model that says cancel when the owner did not is not believed.
    other, other_control = chat_with()
    other.say("close ETH at 1600", close_at(coin="ETH", level="1600", cancel=True))
    assert other_control.calls[0][1].level == D("1600")


def test_move_stop_to_a_written_price_or_break_even_only() -> None:
    chat, control = chat_with()
    chat.say("move the ETH stop to 1480", stop(coin="ETH", stop="1480"))
    assert control.calls[0][1].stop == D("1480") and control.calls[0][1].breakeven is False
    be, be_control = chat_with()
    be.say("put the ETH stop at break-even", stop(coin="ETH", breakeven=True))
    assert be_control.calls[0][1].breakeven is True
    made_up, made_up_control = chat_with()
    reply = made_up.say("tighten the ETH stop", stop(coin="ETH", stop="1490"))
    assert reply.startswith("Where should the ETH stop go?") and made_up_control.calls == []
    careful, careful_control = chat_with()
    careful.say("should I be careful with ETH?", stop(coin="ETH", breakeven=True))
    assert careful_control.calls == []


def test_a_stop_percent_is_not_a_price_and_two_targets_ask() -> None:
    chat, control = chat_with()
    reply = chat.say("move ETH stop 2% closer", stop(coin="ETH", stop="2"))
    assert reply.startswith("Where should the ETH stop go?") and control.calls == []
    both, both_control = chat_with()
    reply = both.say(
        "ETH stop to break-even or 1480", stop(coin="ETH", stop="1480", breakeven=True)
    )
    assert reply.startswith("Move the ETH stop to break-even, or to 1480?")
    assert both_control.calls == []


def test_unavailable_service_changes_nothing() -> None:
    chat = make_chat(registry=default_registry(ConversationFeatures(trade_control=True)))
    reply = chat.say("close ETH", close(coin="ETH"))
    assert "isn't available" in reply
    unreadable, control = chat_with(FakeTradeControl(open=None))
    assert "can't read your open trades" in unreadable.say("close ETH", close(coin="ETH"))
    assert control.calls == []


def test_the_flag_off_leaves_the_intent_unknown_to_the_brain() -> None:
    chat, control = chat_with(enabled=False)
    reply = chat.say("close ETH", close(coin="ETH"))
    assert control.calls == [] and reply  # an unknown intent is answered, never run


# --------------------------------------------------------------------------- several steps


def steps(*pairs: tuple[str, dict[str, Any]]) -> str:
    """A brain answer with an ordered list of intents from one message."""

    return json.dumps(
        {
            "action": "execute",
            "intent": None,
            "args_json": None,
            "reply": None,
            "steps": [{"intent": name, "args_json": json.dumps(args)} for name, args in pairs],
        }
    )


HALF_THEN_BE = steps(
    ("close_trade", {"coin": "ETH", "all_trades": False, "fraction": "0.5"}),
    ("move_stop", {"coin": "ETH", "breakeven": True}),
)


def test_two_steps_run_in_order_and_the_owner_gets_one_reply() -> None:
    chat, control = chat_with()
    reply = chat.say("close half of ETH and move the stop to break-even", HALF_THEN_BE)
    assert [name for name, _, _ in control.calls] == ["close_trade", "move_stop"]
    assert control.calls[0][1].fraction == D("0.5") and control.calls[1][1].breakeven is True
    assert reply == "Closing now: ok\n\nStop moved"
    assert len(chat.replier.sent) == 1  # exactly one message for the whole request


def test_the_steps_are_run_without_a_confirmation_step() -> None:
    chat, control = chat_with()
    chat.say("take a third off ETH and put the stop at 3150", steps(
        ("close_trade", {"coin": "ETH", "all_trades": False, "fraction": "0.3333"}),
        ("move_stop", {"coin": "ETH", "stop": "3150"}),
    ))  # fmt: skip
    assert chat.pending is None and len(control.calls) == 2
    third = control.calls[0][1].fraction
    assert abs(third - D(1) / D(3)) < D("0.000001")  # a third is read from "a third", not the model
    assert control.calls[1][1].stop == D("3150")


def test_the_run_stops_at_the_first_step_that_is_refused() -> None:
    control = FakeTradeControl(refuse={"close_trade": "I can't close half of ETH: too small."})
    chat, _ = chat_with(control)
    reply = chat.say("close half of ETH and move the stop to break-even", HALF_THEN_BE)
    assert [name for name, _, _ in control.calls] == ["close_trade"]  # the stop was not touched
    assert reply == (
        "I can't close half of ETH: too small.\n\n"
        "I stopped there, so I haven't done: move the ETH stop to break-even."
    )


def test_a_refused_second_step_keeps_what_the_first_did() -> None:
    control = FakeTradeControl(refuse={"move_stop": "Not moved: not tighter than the stop."})
    chat, _ = chat_with(control)
    reply = chat.say("close half of ETH and move the stop to break-even", HALF_THEN_BE)
    assert [name for name, _, _ in control.calls] == ["close_trade", "move_stop"]
    assert reply == "Closing now: ok\n\nNot moved: not tighter than the stop."


def test_every_step_is_checked_before_the_first_one_runs() -> None:
    chat, control = chat_with()
    # The model invents a stop price the owner never wrote: the second step asks, and the
    # first (which is fine) has NOT run yet, so nothing is half done.
    reply = chat.say("close half of ETH and tighten the stop", steps(
        ("close_trade", {"coin": "ETH", "all_trades": False, "fraction": "0.5"}),
        ("move_stop", {"coin": "ETH", "stop": "3160"}),
    ))  # fmt: skip
    assert reply.startswith("Where should the ETH stop go?") and control.calls == []
    pending = chat.pending
    assert pending is not None and pending.intent == "move_stop" and pending.multi
    # The answer finishes both steps: the share is still read from the first message.
    chat.say("3150", steps(
        ("close_trade", {"coin": "ETH", "all_trades": False, "fraction": "0.5"}),
        ("move_stop", {"coin": "ETH", "stop": "3150"}),
    ))  # fmt: skip
    assert [name for name, _, _ in control.calls] == ["close_trade", "move_stop"]
    assert control.calls[0][1].fraction == D("0.5") and control.calls[1][1].stop == D("3150")
    assert chat.pending is None


def test_two_open_coins_and_none_named_asks_which_before_anything_runs() -> None:
    chat, control = chat_with(FakeTradeControl(open=["ETH", "SOL"]))
    reply = chat.say("close half and move the stop to break-even", steps(
        ("close_trade", {"all_trades": False, "fraction": "0.5"}),
        ("move_stop", {"breakeven": True}),
    ))  # fmt: skip
    assert reply == "Which coin? You have ETH, SOL open." and control.calls == []


def test_the_share_is_the_owners_even_inside_a_chain() -> None:
    chat, control = chat_with()
    reply = chat.say("close ETH and move the stop to break-even", steps(
        ("close_trade", {"coin": "ETH", "all_trades": False, "fraction": "0.5"}),
        ("move_stop", {"coin": "ETH", "breakeven": True}),
    ))  # fmt: skip
    assert reply.startswith("Close all of ETH, or part of it?") and control.calls == []


@pytest.mark.parametrize(
    "text",
    [
        "should I close half of ETH and move the stop to break-even?",
        "thinking about closing half of ETH and moving the stop to break-even",
    ],
)
def test_a_question_or_a_thought_about_a_chain_runs_nothing(text: str) -> None:
    chat, control = chat_with()
    reply = chat.say(text, HALF_THEN_BE)
    assert reply == "I haven't changed anything. If you want those, tell me as a request."
    assert control.calls == [] and chat.pending is None


def test_a_negated_chain_runs_nothing() -> None:
    chat, control = chat_with()
    reply = chat.say("don't close half of ETH and move the stop to break-even", HALF_THEN_BE)
    assert reply == "Understood, nothing changed." and control.calls == []


def test_only_closing_and_stop_steps_can_be_chained() -> None:
    chat, control = chat_with()
    reply = chat.say("close half of ETH and long SOL now", steps(
        ("close_trade", {"coin": "ETH", "all_trades": False, "fraction": "0.5"}),
        ("trade", {"side": "long", "coin": "SOL", "entry": "now"}),
    ))  # fmt: skip
    assert reply.startswith("I can chain closing, closing at a price and moving a stop")
    assert control.calls == []


def test_an_unknown_step_does_nothing_at_all() -> None:
    chat, control = chat_with()
    reply = chat.say("close half of ETH and do magic", steps(
        ("close_trade", {"coin": "ETH", "all_trades": False, "fraction": "0.5"}),
        ("teleport", {}),
    ))  # fmt: skip
    assert reply.startswith("I couldn't work that out") and control.calls == []


def test_a_list_of_one_step_is_just_that_intent() -> None:
    chat, control = chat_with()
    chat.say("close half of ETH", steps(
        ("close_trade", {"coin": "ETH", "all_trades": False, "fraction": "0.5"}),
    ))  # fmt: skip
    assert [name for name, _, _ in control.calls] == ["close_trade"]


def test_at_most_four_steps_are_accepted() -> None:
    from app.telegram_conversation.brain import BrainDecision

    one = {"intent": "move_stop", "args_json": "{}"}
    ok = {"action": "execute", "intent": None, "args_json": None, "reply": None, "steps": [one] * 4}
    BrainDecision.model_validate(ok)
    with pytest.raises(ValueError):
        BrainDecision.model_validate({**ok, "steps": [one] * 5})


def test_a_replayed_message_records_each_step_once() -> None:
    chat, control = chat_with()
    chat.say("close half of ETH and move the stop to break-even", HALF_THEN_BE)
    keys = [key for _, _, key in control.calls]
    assert keys[0] == keys[1] and keys[0] is not None  # one update id; the audit types differ
