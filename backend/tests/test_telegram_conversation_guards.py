"""Review of PR 670: the model only proposes, code checks the owner's own words.

Each test replays a case the reviewer found, with a scripted fake model answer that
would have placed or cancelled something, and shows that nothing is placed or cancelled.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.telegram_conversation.wording import is_affirmative, order_refusal
from app.telegram_trade_instructions.replay import InMemoryReplayLedger, prune_replay_ledger
from tests.test_telegram_conversation import (
    Chat,
    ConversationExecutor,
    decision,
    make_chat,
    price_stop,
    trade,
)

D = Decimal


def _nothing_happened(chat: Chat) -> None:
    assert chat.executor.armed == [] and chat.executor.cancelled == [] and chat.rows == []


# ---------------------------------------------------------------- 2. stop kinds


def test_structure_stop_without_swing_words_asks_instead_of_arming() -> None:
    chat = make_chat()
    reply = chat.say("long ETH now", trade(stop={"kind": "structure", "value": None}))
    assert "where should the stop go?" in reply
    _nothing_happened(chat)


def test_structure_stop_with_swing_words_sits_one_tick_beyond_the_swing() -> None:
    chat = make_chat()
    chat.say("long ETH now, stop under the swing low", trade(stop={"kind": "structure"}))
    assert chat.executor.armed[0].instruction.stop == D("1451.9")
    short = make_chat(executor=ConversationExecutor(swing="1552"))
    short.say(
        "short ETH now, stop above the last high",
        trade(side="short", stop={"kind": "structure"}),
    )
    assert short.executor.armed[0].instruction.stop == D("1552.1")


def test_percent_stop_needs_a_percent_sign_next_to_the_number() -> None:
    chat = make_chat()
    reply = chat.say("long ethereum now, stop is 2", trade(stop={"kind": "percent", "value": "2"}))
    assert "where should the stop go?" in reply
    _nothing_happened(chat)


def test_a_percent_number_is_not_a_price() -> None:
    chat = make_chat()
    reply = chat.say("long ETH now, stop 2% below", trade(stop=price_stop("2")))
    assert "where should the stop go?" in reply
    _nothing_happened(chat)


def test_half_risk_is_never_a_stop_or_a_price() -> None:
    chat = make_chat()
    chat.say("long ETH now half risk, stop at 1480", trade(stop=price_stop("1480"), risk_r="0.5"))
    plan = chat.executor.armed[0].instruction
    assert plan.stop == D("1480") and plan.risk.value == D("0.5")
    other = make_chat()
    reply = other.say("long ETH now with half risk", trade(stop=price_stop("0.5"), risk_r="0.5"))
    assert "where should the stop go?" in reply
    assert other.executor.armed == []
    level = make_chat()
    reply = level.say(
        "long ETH at half risk, stop 1450",
        trade(entry="level", level="0.5", stop=price_stop("1450")),
    )
    assert level.executor.armed == [] and "At what price" in reply


def test_percent_stops_round_toward_the_entry_on_the_coin_tick() -> None:
    class Coarse(ConversationExecutor):
        def tick_size(self, instrument: str) -> Decimal | None:
            return D("0.5")

    chat = make_chat(executor=Coarse(price="1500.3"))
    chat.say("long ETH now, stop 1.5% below", trade(stop={"kind": "percent", "value": "1.5"}))
    # 1500.3 * 0.985 = 1477.7955: tightened up to 1478.0 (never wider than asked)
    assert chat.executor.armed[0].instruction.stop == D("1478.0")
    short = make_chat(executor=Coarse(price="1500.3"))
    short.say(
        "short ETH now, stop 1.5% above",
        trade(side="short", stop={"kind": "percent", "value": "1.5"}),
    )
    assert short.executor.armed[0].instruction.stop == D("1522.5")  # 1522.8045 down


# ---------------------------------------------------------------- 3. questions and musing


@pytest.mark.parametrize(
    "text",
    [
        "should I long ETH now with sl 1467? what do you think",
        "is it a good idea to long ETH now, stop 1467",
        "maybe long ETH now, stop 1467",
        "thinking about a long on ETH now with stop 1467",
        "what do you think about long ETH now sl 1467",
    ],
)
def test_a_question_or_musing_never_places_and_asks_to_confirm(text: str) -> None:
    chat = make_chat()
    reply = chat.say(text, trade(stop=price_stop("1467")))
    assert reply == "ETH long now, stop 1,467. Do you want me to place it?"
    _nothing_happened(chat)
    pending = chat.pending
    assert pending is not None and pending.confirm is True
    # Only a plain yes to THAT question places it, from what code stored (not the model's echo).
    done = chat.say("yes", trade(stop=price_stop("1400")))
    assert done.startswith("✅")
    assert [p.instruction.stop for p in chat.executor.armed] == [D("1467")]


def test_a_question_that_is_not_complete_asks_nothing_that_a_bare_number_could_finish() -> None:
    chat = make_chat()
    chat.say("should I long ETH now?", decision(action="ask", reply="Where should the stop go?"))
    assert chat.pending is None
    reply = chat.say("1467", trade(stop=price_stop("1467")))
    assert reply.startswith("Which coin?")
    _nothing_happened(chat)
    # The same through the handler's own question.
    other = make_chat()
    reply = other.say("should I long ETH now?", trade())
    assert "I haven't placed anything" in reply and other.pending is None


def test_not_now_but_later_does_not_go_in_at_market() -> None:
    chat = make_chat()
    reply = chat.say("not now, but long ETH later", trade())
    assert "I haven't placed anything" in reply
    _nothing_happened(chat)
    again = make_chat()
    again.say("don't long ETH now, stop 1467", trade(stop=price_stop("1467")))
    _nothing_happened(again)


def test_confirm_then_something_else_does_not_place() -> None:
    chat = make_chat()
    chat.say("should I long ETH now, sl 1467?", trade(stop=price_stop("1467")))
    reply = chat.say("no", decision(action="chat", intent=None, reply="Okay."))
    assert reply == "Okay." and chat.pending is None
    chat.say("yes", trade(stop=price_stop("1467")))  # nothing is pending any more
    _nothing_happened(chat)


def test_wording_checks() -> None:
    assert order_refusal("long ETH now sl 1467") is None
    assert order_refusal("should I long ETH now?") == "question"
    assert order_refusal("maybe long eth") == "musing"
    assert order_refusal("not now") == "negated"
    assert order_refusal("no, not that") == "negated"
    assert order_refusal("cancel that, not all of them", ignore_not_all=True) is None
    assert is_affirmative("yes") and is_affirmative("do it") and is_affirmative("the first one")
    assert not is_affirmative("no, not that") and not is_affirmative("yes?")
    assert not is_affirmative("ok so what is the weather like in the next few days")


# ---------------------------------------------------------------- 4. approval


def test_no_not_that_is_not_an_approval() -> None:
    chat = make_chat()
    chat.say("long ETH now", trade())
    reply = chat.say("no, not that", trade(stop=price_stop("1477.5")))
    assert "I haven't placed anything" in reply and chat.pending is None
    _nothing_happened(chat)


def test_a_later_ok_thanks_cannot_finish_an_old_question() -> None:
    chat = make_chat()
    chat.say("long ETH now", trade())
    assert chat.pending is not None
    chat.say("how's my day?", decision(action="chat", intent=None, reply="Quiet so far."))
    assert chat.pending is None  # an unrelated turn ended the question
    reply = chat.say("ok thanks", trade(stop=price_stop("1477.5")))
    assert reply.startswith("Which coin?")
    _nothing_happened(chat)


def test_a_plain_yes_completes_the_offered_stop_even_when_the_model_echoes_private_keys() -> None:
    chat = make_chat()
    chat.say("long ETH now", trade())
    pending = chat.pending
    assert pending is not None and "pct:1.5" in pending.offered  # stored by code
    done = chat.say("yes", trade(stop=price_stop("1477.5"), _offered=["1400"]))
    assert done.startswith("✅"), done
    assert chat.executor.armed[0].instruction.stop == D("1477.5")


def test_the_model_never_sees_offered_values_and_cannot_write_them() -> None:
    chat = make_chat()
    chat.say("long ETH now", trade())
    chat.say(
        "hmm",
        decision(
            action="ask",
            intent="trade",
            args={"side": "long", "coin": "ETH", "_offered": ["1400"], "stop": {"_x": 1}},
            reply="Which stop?",
        ),
    )
    pending = chat.pending
    assert pending is not None and pending.offered == ()
    assert "_offered" not in json.dumps(pending.args) and "_x" not in json.dumps(pending.args)
    chat.say("yes", trade(stop=price_stop("1400"), _offered=["1400"]))
    chat.say("ok", decision(action="chat", intent=None, reply="Hi."))
    for _, payload, _ in chat.model.calls:
        assert "_offered" not in json.dumps(payload) and "offered" not in json.dumps(payload)
    assert chat.executor.armed == []


def test_yes_with_the_offered_swing_uses_the_structure_stop() -> None:
    chat = make_chat()
    chat.say("long ETH now", trade())
    done = chat.say("the swing one", trade(stop={"kind": "structure"}))
    assert "✅ Armed" in done and chat.executor.armed[0].instruction.stop == D("1451.9")


def test_an_offered_number_is_not_approved_by_a_negated_message() -> None:
    chat = make_chat()
    chat.say("long ETH now", trade())
    chat.say("not 1477.5", trade(stop=price_stop("1477.5")))
    _nothing_happened(chat)


def test_the_pending_question_must_still_be_the_last_bot_message() -> None:
    chat = make_chat()
    chat.say("long ETH now", trade())
    chat.say("list")  # a fast-path command: a newer bot message
    chat.say("yes", trade(stop=price_stop("1477.5")))
    assert chat.executor.armed == []


# ---------------------------------------------------------------- 5. cancel targeting


def _arm(chat: Chat, text: str) -> None:
    assert chat.say(text).startswith("✅ Armed")


def test_cancel_the_sol_one_never_cancels_eth() -> None:
    chat = make_chat()
    _arm(chat, "long ETH @1480 sl 1460")
    _arm(chat, "long BTC @1490 sl 1470")
    reply = chat.say("cancel the btc one", decision(intent="cancel", args={"coin": "ETH"}))
    assert reply.startswith("Cancelled: BTC")
    assert len(chat.executor.cancelled) == 1
    cancelled_rows = [row for row in chat.rows if row.state == "cancelled"]
    assert len(cancelled_rows) == 1 and cancelled_rows[0].fields["parsed"]["coin"] == "BTC"


def test_forget_it_during_a_question_only_drops_the_question() -> None:
    chat = make_chat()
    _arm(chat, "short ETH @1520 sl 1540")
    chat.say("long BTC now", trade(coin="BTC"))
    assert chat.pending is not None
    reply = chat.say("forget it", decision(intent="cancel", args={"coin": "ETH"}))
    assert reply == "Okay, dropped it. Nothing placed and nothing cancelled."
    assert chat.executor.cancelled == [] and chat.pending is None
    # Whatever intent the model picks, the words decide.
    chat.say("long BTC now", trade(coin="BTC"))
    chat.say("never mind", trade(coin="BTC", stop=price_stop("1")))
    assert chat.executor.cancelled == [] and len(chat.executor.armed) == 1


def test_forget_it_with_nothing_pending_cancels_nothing() -> None:
    chat = make_chat()
    _arm(chat, "short ETH @1520 sl 1540")
    reply = chat.say("forget it", decision(intent="cancel", args={"coin": "ETH"}))
    assert "Nothing was pending" in reply and chat.executor.cancelled == []


def test_cancel_that_not_all_of_them_does_not_cancel_everything() -> None:
    chat = make_chat()
    _arm(chat, "long ETH @1480 sl 1460")
    _arm(chat, "long BTC @1490 sl 1470")
    reply = chat.say("cancel that, not all of them", decision(intent="cancel", args={"coin": None}))
    assert reply == "Which one: BTC, ETH? Or say cancel all."
    assert chat.executor.cancelled == []


def test_that_resolves_only_to_a_single_open_target() -> None:
    chat = make_chat()
    _arm(chat, "long ETH @1480 sl 1460")
    _arm(chat, "long BTC @1490 sl 1470")
    reply = chat.say("cancel that", decision(intent="cancel", args={"coin": "ETH"}))
    assert reply.startswith("Which one:")  # the model's pick is not the owner's word
    assert chat.executor.cancelled == []


def test_the_model_coin_is_read_from_the_current_message_only() -> None:
    chat = make_chat()
    _arm(chat, "long ETH @1480 sl 1460")
    _arm(chat, "long BTC @1490 sl 1470")
    chat.say("what is armed on eth?", decision(action="answer", intent=None, reply="ETH long."))
    reply = chat.say("cancel it", decision(intent="cancel", args={"coin": "ETH"}))
    assert reply.startswith("Which one:") and chat.executor.cancelled == []


def test_a_question_about_cancelling_does_not_cancel() -> None:
    chat = make_chat()
    _arm(chat, "long ETH @1480 sl 1460")
    reply = chat.say(
        "should I cancel the eth one?", decision(intent="cancel", args={"coin": "ETH"})
    )
    assert reply.startswith("Nothing cancelled") and chat.executor.cancelled == []


# ------------------------------------------------ 6. replay window, replies, snapshot


def test_replay_ledger_claims_each_update_once_in_any_order() -> None:
    ledger = InMemoryReplayLedger()

    def claim(update_id: int, chat: str = "42") -> bool:
        return ledger.claim(bot_id="bot", chat_id=chat, update_id=update_id) is not None

    assert claim(10) and claim(7) and claim(12)
    assert not claim(10) and not claim(7) and not claim(12)
    assert claim(11)  # an older id not seen yet still counts
    for update_id in range(100, 400):  # no window: nothing falls out
        assert claim(update_id)
    assert not claim(10) and not claim(150)
    assert claim(10, chat="43")  # the key is per chat


def test_replay_ledger_reserves_one_instruction_id_per_claim_and_prunes_by_age() -> None:
    from datetime import UTC, datetime

    now = [datetime(2026, 12, 1, tzinfo=UTC)]
    ledger = InMemoryReplayLedger(clock=lambda: now[0])
    first = ledger.claim(bot_id="bot", chat_id="42", update_id=1)
    now[0] += timedelta(days=6)
    second = ledger.claim(bot_id="bot", chat_id="42", update_id=2)
    assert first is not None and second is not None
    assert first.instruction_id != second.instruction_id
    now[0] += timedelta(days=1, seconds=1)
    assert prune_replay_ledger(ledger, now=now[0]) == 1  # only the claim older than 7 days
    assert ledger.claimed(bot_id="bot", chat_id="42", update_id=1) is None
    assert ledger.claimed(bot_id="bot", chat_id="42", update_id=2) == second.instruction_id


def test_a_pending_question_expires_with_time_too() -> None:
    chat = make_chat()
    chat.say("long ETH now", trade())
    chat.clock.now += timedelta(minutes=16)
    chat.say("yes", trade(stop=price_stop("1477.5")))
    _nothing_happened(chat)


def test_a_reply_with_a_small_made_up_number_is_replaced_by_the_facts() -> None:
    chat = make_chat()
    reply = chat.say(
        "how is it going?",
        decision(action="answer", intent=None, reply="You are up 7.5% and risk 2R today."),
    )
    assert reply == "Nothing armed and no open trades."


def test_snapshot_open_trades_are_demo_account_trades_only() -> None:
    import uuid

    from app.telegram_trade_instructions.composition import _open_trades_source
    from tests.test_demo_close_requests_api import ACCOUNT, _seed_trade
    from tests.test_guest_demo import SOFIEN_ORG, SOFIEN_USER, _make_env

    overrides: dict[str, Any] = {
        "governed_blofin_demo_organization_id": str(SOFIEN_ORG),
        "governed_blofin_demo_user_id": str(SOFIEN_USER),
        "governed_blofin_demo_account_id": str(ACCOUNT),
    }
    envs = _make_env(**overrides)
    env = next(envs)
    _seed_trade(env, symbol="SOL-USDT")
    _seed_trade(env, symbol="ETH-USDT", account=uuid.uuid4())  # another account
    read = _open_trades_source(env.factory, SOFIEN_ORG, env.settings)
    assert [trade_["coin"] for trade_ in read()] == ["SOL"]
    wrong_org = _open_trades_source(env.factory, uuid.uuid4(), env.settings)
    assert wrong_org() == []


# ---------------------------------------------------------------- re-review


@pytest.mark.parametrize(
    "answer",
    ["ok wait, let me think", "sure, later", "please hold off", "yes but not yet", "ok if"],
)
def test_only_a_whole_message_yes_approves(answer: str) -> None:
    assert not is_affirmative(answer)
    chat = make_chat()
    chat.say("should I long ETH now, sl 1467?", trade(stop=price_stop("1467")))
    chat.say(answer, trade(stop=price_stop("1467")))
    assert chat.executor.armed == []
    stop_q = make_chat()
    stop_q.say("long ETH now", trade())
    stop_q.say(answer, trade(stop=price_stop("1477.5")))
    assert stop_q.executor.armed == []


def test_whole_message_yes_forms_still_approve() -> None:
    for text in ("yes", "ok, do it", "sure", "the first one", "yes please", "1477.5", "ok thanks"):
        assert is_affirmative(text), text


@pytest.mark.parametrize(
    "text",
    [
        "hold off on the long ETH now sl 1467",
        "long ETH now sl 1467 if it looks good to you",
        "long ETH now sl 1467 if you agree",
        "wait, long ETH now sl 1467",
        "long ETH now sl 1467, your call",
        "long ETH now sl 1467 later",
    ],
)
def test_hold_and_conditional_wording_asks_instead_of_arming(text: str) -> None:
    chat = make_chat()
    reply = chat.say(text, trade(stop=price_stop("1467")))
    assert reply == "ETH long now, stop 1,467. Do you want me to place it?"
    assert chat.executor.armed == []


def test_yes_places_exactly_the_stop_shown_even_after_the_price_moved() -> None:
    chat = make_chat()
    reply = chat.say(
        "should I long ETH now, stop 1.5% below?",
        trade(stop={"kind": "percent", "value": "1.5"}),
    )
    assert reply == "ETH long now, stop 1,477.5. Do you want me to place it?"
    chat.executor.price = D("1400")  # re-resolving 1.5% would now give 1,379
    again = chat.say("yes", trade(stop={"kind": "percent", "value": "1.5"}))
    assert chat.executor.armed == []
    assert again.startswith("The price moved") and "where should the stop go?" in again
    # A smaller move that keeps the shown stop valid places exactly the shown stop.
    ok = make_chat()
    ok.say(
        "should I long ETH now, stop 1.5% below?", trade(stop={"kind": "percent", "value": "1.5"})
    )
    ok.executor.price = D("1490")
    ok.say("yes", trade(stop=price_stop("1")))
    assert [p.instruction.stop for p in ok.executor.armed] == [D("1477.5")]


@pytest.mark.parametrize(
    "text",
    [
        "if ETH dips to 3180 and volume dries up, go long, stop 3120",
        "When BTC hits 98k, short it with a stop at 99.2k",
        "long ETH at 3180 sl 3120 but only if volume slows",
        "go long SOL if volume does not spike, stop 141",
        "if SOL hits 145 tell me",
        "short HYPE at 40 sl 41.5 if it breaks the low",
    ],
)
def test_conditional_orders_are_orders_not_musings(text: str) -> None:
    # The owner's core use: a conditional order with no confirmation step.
    assert order_refusal(text) is None


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("long ETH now sl 1467 if it looks good to you", "musing"),
        ("long ETH now sl 1467 if you think so", "musing"),
        ("long ETH now sl 1467 but not yet", "musing"),
        ("not now, but long ETH later", "musing"),
        ("don't long ETH", "negated"),
        ("no, not that", "negated"),
        ("when should I long ETH?", "question"),
        ("what if ETH dumps", "musing"),
    ],
)
def test_real_hesitation_is_still_refused(text: str, kind: str) -> None:
    assert order_refusal(text) is not None
