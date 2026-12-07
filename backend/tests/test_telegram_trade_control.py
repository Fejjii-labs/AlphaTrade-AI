"""A3, Telegram side: close / close at a level / move the stop of open bot demo trades.

Against the SQLite app database with seeded governed demo ladder trades (entry 100,
long, stop 95, size 1). No venue, no Telegram: the price comes from a fake, the reply
from a list. Each request is checked as the durable audit record the ladder step reads.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

from app.core.errors import ValidationAppError
from app.db.models import AuditLog, JournalTrade, Membership
from app.schemas.common import (
    AuditEventType,
    JournalTradeSource,
    JournalTradeStatus,
    MembershipRole,
    TradeDirection,
)
from app.services.dashboard import open_positions as positions_module
from app.services.demo_close_requests import demo_close_state
from app.services.demo_owner_requests import close_at_request, owner_stop_requests
from app.telegram_control_registry import build_command_handlers
from app.telegram_trade_control.handler import TradeControlHandler, run_intent
from app.telegram_trade_control.intents import (
    INTENTS_BY_NAME,
    TRADE_CONTROL_INTENTS,
    CloseAtLevelArgs,
    CloseTradeArgs,
    MoveStopArgs,
)
from app.telegram_trade_control.service import ControlRecipient, TradeControlService
from tests.test_demo_close_requests_api import ACCOUNT, NOW, _seed_trade
from tests.test_guest_demo import SOFIEN_ORG, SOFIEN_USER, Env, _make_env

D = Decimal


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    for target in (
        "app.services.partial_exits.flags.partial_exits_enabled",
        "app.services.dashboard.open_positions.partial_exits_enabled",
    ):
        monkeypatch.setattr(target, lambda settings, venue: True)

    def no_feed(self: object, symbol: str) -> None:
        raise ValidationAppError("not followed")

    monkeypatch.setattr(positions_module.PersistedMarketMonitorReader, "view", no_feed)
    yield from _make_env(
        governed_blofin_demo_organization_id=str(SOFIEN_ORG),
        governed_blofin_demo_user_id=str(SOFIEN_USER),
        governed_blofin_demo_account_id=str(ACCOUNT),
        telegram_trade_control_enabled=True,
    )


class World:
    def __init__(self, env: Env, price: str | None = "105", **settings: Any) -> None:
        self.env = env
        self.price = None if price is None else D(price)
        self.sent: list[str] = []
        self.service = TradeControlService(
            settings=env.settings.model_copy(update=settings),
            session_factory=env.factory,
            recipient=ControlRecipient(organization_id=SOFIEN_ORG, user_id=SOFIEN_USER),
            price_of=lambda instrument: self.price,
        )
        self.handler = TradeControlHandler(
            service=self.service, send=self.sent.append, bot_id="bot"
        )

    def say(self, text: str, update_id: int = 1) -> str:
        assert self.handler.handle_message(update_id=update_id, message_id="m", text=text)
        return self.sent[-1]


def _seed(env: Env, symbol: str = "ETH-USDT", **kw: Any) -> uuid.UUID:
    command_id = _seed_trade(env, symbol=symbol, **kw)
    with env.factory() as session:
        trade = session.scalar(
            select(JournalTrade).where(JournalTrade.execution_lifecycle_id == command_id)
        )
        assert trade is not None
        trade.size = D("1")
        session.commit()
    return command_id


def _manual(env: Env, symbol: str = "SOLUSDT") -> None:
    with env.factory() as session:
        session.add(
            JournalTrade(
                organization_id=SOFIEN_ORG,
                user_id=SOFIEN_USER,
                source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
                status=JournalTradeStatus.OPEN,
                symbol=symbol,
                exchange="BLOFIN_DEMO",
                external_ref="blofin-demo-open:abc",
                timeframe="15m",
                direction=TradeDirection.LONG,
                entry_price=D("140"),
                entry_time=NOW - timedelta(minutes=30),
            )
        )
        session.commit()


def _actions(env: Env, command_id: uuid.UUID) -> list[str]:
    with env.factory() as session:
        return [
            str(action)
            for action in session.scalars(
                select(AuditLog.action).where(AuditLog.resource_id == str(command_id))
            )
        ]


# --------------------------------------------------------------------------- close now


def test_close_now_records_the_owner_close_request_once(env: Env) -> None:
    command = _seed(env)
    world = World(env)
    reply = world.say("close ETH now")
    assert reply.startswith("Closing now: ETH long")
    assert "one market close" in reply
    with env.factory() as session:
        state = demo_close_state(session, organization_id=SOFIEN_ORG, command_id=command)
    assert state.open and state.sequence == 1
    again = world.say("close eth", update_id=2)
    assert again.startswith("Already closing")
    assert _actions(env, command).count(AuditEventType.DEMO_CLOSE_REQUESTED) == 1


def test_close_all_closes_every_open_bot_ladder_trade(env: Env) -> None:
    first, second = _seed(env), _seed(env, symbol="BTC-USDT")
    _seed(env, symbol="XRP-USDT", ladder=False)
    reply = World(env).say("close all trades")
    assert reply.startswith("Closing 2 trades now")
    for command in (first, second):
        assert AuditEventType.DEMO_CLOSE_REQUESTED in _actions(env, command)


@pytest.mark.parametrize("text", ["close half ETH", "close 50% of ETH", "close 25% eth"])
def test_closing_part_of_a_trade_is_refused_with_the_reason(env: Env, text: str) -> None:
    command = _seed(env)
    reply = World(env).say(text)
    assert "can't close part of ETH yet" in reply and "close ETH now" in reply
    assert _actions(env, command) == []


def test_a_manual_trade_is_read_only(env: Env) -> None:
    _manual(env)
    reply = World(env).say("close SOL now")
    assert "your own manual trade on BloFin" in reply and "close or move it on BloFin" in reply


def test_a_non_ladder_trade_is_not_closed(env: Env) -> None:
    command = _seed(env, ladder=False)
    reply = World(env).say("close ETH")
    assert "isn't a bot ladder trade" in reply
    assert _actions(env, command) == []


def test_no_open_trade(env: Env) -> None:
    assert World(env).say("close ETH") == "No open ETH bot trade."


def test_flag_off_records_nothing(env: Env) -> None:
    command = _seed(env)
    reply = World(env, telegram_trade_control_enabled=False).say("close ETH")
    assert "isn't switched on" in reply and _actions(env, command) == []


def test_only_the_owner_may_change_trades(env: Env) -> None:
    command = _seed(env)
    with env.factory() as session:
        membership = session.scalar(select(Membership).where(Membership.user_id == SOFIEN_USER))
        assert membership is not None
        membership.role = MembershipRole.TRADER
        session.commit()
    assert World(env).say("close ETH") == "Only the account owner can change trades."
    assert _actions(env, command) == []


def test_another_organization_than_the_governed_demo_is_refused(env: Env) -> None:
    command = _seed(env)
    world = World(env, governed_blofin_demo_organization_id=str(uuid.uuid4()))
    assert "isn't bound to the bot's demo account" in world.say("close ETH")
    assert _actions(env, command) == []


# --------------------------------------------------------------------------- stop moves


def test_move_stop_to_a_tighter_price(env: Env) -> None:
    command = _seed(env)
    reply = World(env).say("move ETH stop to 98")
    assert reply.startswith("OK: moving the stop on ETH long to 98 (from 95)")
    assert "-$2.00" in reply  # what the open size loses at 98
    with env.factory() as session:
        requests = owner_stop_requests(session, organization_id=SOFIEN_ORG, command_id=command)
    assert [(r.stop, r.breakeven) for r in requests] == [(D("98"), False)]


def test_a_replayed_update_records_the_stop_once(env: Env) -> None:
    command = _seed(env)
    world = World(env)
    world.say("ETH stop 98", update_id=7)
    world.say("ETH stop 98", update_id=7)
    assert _actions(env, command).count(AuditEventType.DEMO_STOP_MOVE_REQUESTED) == 1


def test_move_stop_to_break_even(env: Env) -> None:
    command = _seed(env)
    reply = World(env).say("move ETH stop to BE")
    assert "to break-even" in reply and "entry plus costs" in reply
    with env.factory() as session:
        (request,) = owner_stop_requests(session, organization_id=SOFIEN_ORG, command_id=command)
    assert request.breakeven and request.stop is None


@pytest.mark.parametrize("text", ["move ETH stop to 93", "ETH stop 95"])
def test_a_looser_or_equal_stop_is_refused(env: Env, text: str) -> None:
    command = _seed(env)
    reply = World(env).say(text)
    assert reply.startswith("Not moved") and "never loosens" in reply
    assert _actions(env, command) == []


def test_a_stop_past_the_price_is_refused(env: Env) -> None:
    command = _seed(env)
    reply = World(env, price="104").say("ETH stop to 104.5")
    assert "would close ETH long at once" in reply and "close ETH now" in reply
    assert _actions(env, command) == []


def test_break_even_below_water_is_refused(env: Env) -> None:
    _seed(env)
    assert "would close" in World(env, price="99").say("ETH stop to break-even")


def test_no_fresh_price_changes_nothing(env: Env) -> None:
    command = _seed(env)
    reply = World(env, price=None).say("ETH stop 98")
    assert "can't read a fresh ETH price" in reply and _actions(env, command) == []


# --------------------------------------------------------------------------- close at level


def test_close_at_a_profit_level_is_watched_by_the_ladder(env: Env) -> None:
    command = _seed(env)
    reply = World(env).say("close ETH at 112")
    assert reply.startswith("OK: I'll close ETH long when the price rises to 112 (now 105)")
    assert "+$12.00" in reply and "cancel close ETH" in reply
    with env.factory() as session:
        request = close_at_request(session, organization_id=SOFIEN_ORG, command_id=command)
    assert request is not None and (request.level, request.direction) == (D("112"), "above")


def test_close_at_a_level_on_the_stop_side_moves_the_stop(env: Env) -> None:
    command = _seed(env)
    reply = World(env).say("close ETH at 99")
    assert reply.startswith("OK: closing ETH long if the price reaches 99: the stop moves there")
    with env.factory() as session:
        assert close_at_request(session, organization_id=SOFIEN_ORG, command_id=command) is None
        (request,) = owner_stop_requests(session, organization_id=SOFIEN_ORG, command_id=command)
    assert request.stop == D("99")


def test_cancel_close_at(env: Env) -> None:
    command = _seed(env)
    world = World(env)
    world.say("close ETH at 112", update_id=1)
    assert world.say("cancel close ETH", update_id=2).startswith("Cancelled the close-at-level")
    with env.factory() as session:
        assert close_at_request(session, organization_id=SOFIEN_ORG, command_id=command) is None


def test_close_at_the_current_price_says_close_now(env: Env) -> None:
    _seed(env)
    assert "close ETH now" in World(env).say("close ETH at 105")


def test_two_trades_on_a_coin_are_not_guessed(env: Env) -> None:
    _seed(env)
    _seed(env)
    assert "won't guess" in World(env).say("ETH stop 98")


# --------------------------------------------------------------------------- intents


def test_intents_are_typed_tools_for_the_brain(env: Env) -> None:
    assert [spec.name for spec in TRADE_CONTROL_INTENTS] == [
        "close_trade",
        "close_trade_at_level",
        "move_stop",
    ]
    for spec in TRADE_CONTROL_INTENTS:
        assert spec.description and spec.args.model_json_schema()["type"] == "object"
    command = _seed(env)
    world = World(env)
    reply = run_intent(world.service, "move_stop", MoveStopArgs(coin="eth-usdt", stop=D("97")),
                       source_key="brain:1")  # fmt: skip
    assert reply.outcome == "stop_move_requested"
    assert AuditEventType.DEMO_STOP_MOVE_REQUESTED in _actions(env, command)


def test_intent_arguments_are_strict() -> None:
    with pytest.raises(ValueError):
        CloseTradeArgs(coin="ETH", fraction=D("1.5"))
    with pytest.raises(ValueError):
        CloseAtLevelArgs(coin="ETH", level=D("-1"))
    with pytest.raises(ValueError):
        MoveStopArgs.model_validate({"coin": "ETH", "stop": "98", "extra": 1})
    assert CloseTradeArgs(coin="btcusdt", fraction=D(1)).coin == "BTC"
    assert INTENTS_BY_NAME["close_trade"].args is CloseTradeArgs


def test_a_failing_intent_changes_nothing_and_says_so(env: Env) -> None:
    world = World(env)

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("db down")

    world.service._positions = boom  # type: ignore[method-assign]
    reply = run_intent(
        world.service, "close_trade", CloseTradeArgs(coin="ETH", fraction=D(1)), source_key=None
    )
    assert reply.outcome == "error" and "nothing was changed" in reply.text


def test_registry_builds_the_handler_only_with_the_flag(env: Env) -> None:
    def build(**flags: object) -> list[object]:
        settings = env.settings.model_copy(
            update={"telegram_bot_token": "123456:simulated-token-value", **flags}
        )
        return list(
            build_command_handlers(
                settings,
                env.factory,
                organization_id=SOFIEN_ORG,
                user_id=SOFIEN_USER,
                bot_id="bot",
                chat_id="42",
            )
        )

    assert build(telegram_trade_control_enabled=False) == []
    (handler,) = build()
    assert isinstance(handler, TradeControlHandler)
    assert handler.claims_message("close ETH now") and not handler.claims_message("hello")


# --------------------------------------------------------------------------- review fixes


def test_which_coin_names_the_single_open_trade_and_records_nothing(env: Env) -> None:
    command = _seed(env)
    world = World(env)
    for text in ("move stop to be", "move sl to be", "move stop to 3120", "close one", "close now",
                 "close it", "close half"):  # fmt: skip
        assert world.say(text) == "Which coin? (you have ETH open)"
    assert _actions(env, command) == []


def test_which_coin_lists_several_and_says_when_nothing_is_open(env: Env) -> None:
    world = World(env)
    assert world.say("close it") == "No open bot trade."
    _seed(env)
    _seed(env, symbol="SOL-USDT")
    assert world.say("close it") == "Which coin? (you have ETH, SOL open)"


def test_close_half_of_a_coin_hits_the_half_close_refusal_with_its_reason(env: Env) -> None:
    command = _seed(env)
    reply = World(env).say("close half ETH")
    assert "can't close part of ETH yet" in reply and "take-profit ladder is sized" in reply
    assert _actions(env, command) == []


def test_a_missing_coin_never_closes_everything(env: Env) -> None:
    first, second = _seed(env), _seed(env, symbol="BTC-USDT")
    world = World(env)
    assert world.say("close it").startswith("Which coin?")
    with pytest.raises(ValueError):
        CloseTradeArgs.model_validate({"fraction": "1"})
    # A typed call without a coin is refused by the intent, not run as "all".
    reply = run_intent(
        world.service,
        "close_trade",
        CloseTradeArgs.model_construct(coin=None, all_trades=False, fraction=D(1)),
        source_key=None,
    )
    assert reply.outcome == "which_coin"
    assert _actions(env, first) == [] and _actions(env, second) == []


def test_break_even_is_checked_against_the_ladders_level_not_the_entry(env: Env) -> None:
    command = _seed(env)
    # Entry 100, the ladder's break-even is 100.5 (entry plus costs): at 100.3 a stop
    # there would close the trade at once, though 100.3 is above the entry.
    reply = World(env, price="100.3").say("ETH stop to break-even")
    assert "would close ETH long at once" in reply and "100.5" in reply
    assert _actions(env, command) == []
    reply = World(env, price="101").say("ETH stop to break-even", update_id=2)
    assert "break-even (100.5, entry plus costs)" in reply
    with env.factory() as session:
        (request,) = owner_stop_requests(session, organization_id=SOFIEN_ORG, command_id=command)
    assert request.breakeven


def test_the_reply_says_rests_on_blofin_only_when_the_backup_stop_is_on(env: Env) -> None:
    _seed(env)
    off = World(env).say("move ETH stop to 98")
    assert "the bot watches the price" in off and "resting on BloFin" not in off
    assert "no stop is placed on BloFin" in off
    _seed(env, symbol="SOL-USDT")
    on = World(env, governed_demo_ladder_backup_stop=True).say("move SOL stop to 98", update_id=2)
    assert "the stop resting on BloFin follows" in on


def test_a_price_is_rounded_to_the_tick_away_from_the_market(env: Env) -> None:
    command = _seed(env)
    reply = World(env).say("move ETH stop to 98.07")
    assert "to 98 (from 95)" in reply and "rounded to BloFin's 0.1 tick" in reply
    with env.factory() as session:
        (request,) = owner_stop_requests(session, organization_id=SOFIEN_ORG, command_id=command)
    assert request.stop == D("98")  # a long's stop rounds down: never nearer the price


def test_rounding_decides_the_not_tighter_check(env: Env) -> None:
    _seed(env)
    # 95.04 rounds down to 95.0 for a long: equal to the stop, not tighter.
    assert World(env).say("ETH stop 95.04").startswith("Not moved")


def test_the_check_uses_a_fresh_blofin_ticker_for_the_instrument(env: Env) -> None:
    _seed(env)
    world = World(env)
    asked: list[str] = []
    world.service._price_of = lambda instrument: asked.append(instrument) or D("104")  # type: ignore[assignment,func-returns-value]
    # The dashboard's mark may read otherwise; the BloFin ticker (104) decides.
    assert "would close ETH long at once" in world.say("ETH stop to 104.5")
    assert asked == ["ETH-USDT"]


def test_a_pending_earlier_request_is_mentioned(env: Env) -> None:
    command = _seed(env)
    world = World(env)
    world.say("move ETH stop to 97", update_id=1)
    reply = world.say("move ETH stop to 98", update_id=2)
    assert "your earlier request to move it to 97 isn't applied yet" in reply
    assert (
        "earlier request"
        not in World(env).say("move ETH stop to 99", update_id=3).split("Note:")[0]
    )
    with env.factory() as session:
        assert (
            len(owner_stop_requests(session, organization_id=SOFIEN_ORG, command_id=command)) == 3
        )
