"""Open-trade facts in the Telegram brain's snapshot: price, P&L, R, take-profits, stop, age.

The figures are the Dashboard's own (read from saved rows, no BloFin call). Replies are
grounded: a number in a reply must appear in the snapshot, so these tests also show that a
reply quoting the live P&L and R passes and an invented P&L does not.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import Mock

import pytest

from app.schemas.dashboard_open_positions import (
    OpenPosition,
    OpenPositionPrice,
    OpenPositionTarget,
)
from app.services.dashboard import open_positions as module
from app.telegram_conversation import open_trade_facts as facts_module
from app.telegram_conversation.brain import ungrounded_numbers
from app.telegram_conversation.open_trade_facts import (
    live_facts,
    open_trades_source,
    read_open_trades,
    time_in_trade,
)
from app.telegram_conversation.services import ConversationServices
from app.telegram_conversation.snapshot import Snapshot, SnapshotBuilder
from app.telegram_conversation.trade_refs import journal_trade
from tests.test_dashboard_open_positions import _bot_trade, _exit, _feed
from tests.test_demo_close_requests_api import ACCOUNT
from tests.test_guest_demo import SOFIEN_ORG, SOFIEN_USER, Env, _make_env

D = Decimal
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    monkeypatch.setattr(module, "partial_exits_enabled", lambda settings, venue: True)
    yield from _make_env(
        governed_blofin_demo_organization_id=str(SOFIEN_ORG),
        governed_blofin_demo_user_id=str(SOFIEN_USER),
        governed_blofin_demo_account_id=str(ACCOUNT),
    )


def _read(env: Env) -> list[dict[str, Any]]:
    with env.factory() as session:
        return read_open_trades(session, env.settings, organization_id=SOFIEN_ORG, now=NOW)


def _only(env: Env) -> dict[str, Any]:
    [trade] = _read(env)
    return trade


def _snapshot(env: Env) -> Snapshot:
    services = Mock(spec=ConversationServices, coins=frozenset())
    services.open_views.return_value = []
    services.reference_price.return_value = None
    return SnapshotBuilder(
        services=services,
        clock=lambda: NOW,
        positions=lambda: _read(env),
    ).build(set())


def _grounded_reply_is_rejected(reply: str, snapshot: Snapshot) -> bool:
    return ungrounded_numbers(reply, json.dumps(snapshot.data), "")


# ------------------------------------------------------------------ the new fields


def test_a_winning_trade_carries_price_pnl_r_and_percent(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bot_trade(env)
    _feed(monkeypatch, "104")
    trade = _only(env)
    assert (trade["coin"], trade["side"], trade["entry"], trade["stop"]) == (
        "SOL",
        "long",
        "100",
        "95",
    )
    assert trade["current_price"] == "104"
    assert trade["unrealized_pnl_usd"] == "+4.00"
    assert trade["r_so_far"] == "+0.80"  # $4 against the $5 risked at entry
    assert trade["move_from_entry_percent"] == "+4.00"
    assert trade["state"] == "winning"
    assert trade["take_profits_filled"] == []
    assert trade["remaining_size"] == "1"
    assert trade["stop_moved"] is False
    assert "price_read_at_utc" in trade and "opened_at_utc" in trade and "time_in_trade" in trade
    assert "unavailable" not in trade


def test_a_losing_trade_is_negative_everywhere(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _bot_trade(env)
    _feed(monkeypatch, "98")
    trade = _only(env)
    assert trade["unrealized_pnl_usd"] == "-2.00"
    assert trade["r_so_far"] == "-0.40"
    assert trade["move_from_entry_percent"] == "-2.00"
    assert trade["state"] == "losing"


def test_tp1_filled_shows_the_fill_the_remaining_size_and_the_moved_stop(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    command_id, _ = _bot_trade(env)
    fill = {"event_kind": "fill", "fill_kind": "target"}
    _exit(env, command_id, "f1", 30, **fill, leg_order=1, quantity=D("0.3"), price=D("110"))
    _exit(
        env,
        command_id,
        "breakeven",
        29,
        event_kind="stop_move",
        stop_reason="breakeven",
        new_stop=D("100"),
        tightened=True,
    )
    _feed(monkeypatch, "104")
    trade = _only(env)
    assert trade["take_profits_filled"] == ["TP1"]
    assert trade["remaining_size"] == "0.7"
    assert trade["realized_pnl_usd"] == "+3.00"
    assert trade["unrealized_pnl_usd"] == "+2.80"  # 0.7 coins left, 4 up
    assert trade["stop"] == "100" and trade["stop_moved"] is True


def test_a_missing_price_leaves_the_figures_out_and_says_why(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bot_trade(env)
    _feed(monkeypatch, None)
    trade = _only(env)
    for key in ("current_price", "unrealized_pnl_usd", "r_so_far", "move_from_entry_percent"):
        assert key not in trade
    assert trade["unavailable"] == (
        "no fresh price for SOL right now, so profit, loss and R cannot be given"
    )
    assert trade["entry"] == "100" and trade["stop"] == "95"  # the plan is still known


def test_a_stale_price_is_never_used(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _bot_trade(env)
    _feed(monkeypatch, "104", stale=True)
    trade = _only(env)
    assert "unrealized_pnl_usd" not in trade and "current_price" not in trade
    assert "no fresh price" in trade["unavailable"]


def test_a_missing_planned_risk_keeps_pnl_but_leaves_r_out() -> None:
    position = OpenPosition(
        trade_id="00000000-0000-0000-0000-000000000001",  # type: ignore[arg-type]
        symbol="ETHUSDT",
        direction="long",
        strategy="Manual",
        kind="manual",
        opened_at=NOW - timedelta(hours=3),
        entry_price=D("3000"),
        quantity=D("2"),
        price=OpenPositionPrice(value=D("3472.56"), source="market_feed", as_of=NOW, stale=False),
        unrealized_pnl=D("945.12"),
        unrealized_pnl_percent=D("15.75"),
        unrealized_r=None,
    )
    facts = live_facts(position, coin="ETH", now=NOW)
    assert facts["unrealized_pnl_usd"] == "+945.12"
    assert facts["move_from_entry_percent"] == "+15.75"
    assert "r_so_far" not in facts
    assert (
        facts["unavailable"] == "no planned risk is recorded for this trade, so R cannot be given"
    )
    assert "take_profits_filled" not in facts  # no targets known: nothing to say
    assert facts["time_in_trade"] == "3 hours"


def test_partly_filled_targets_are_named() -> None:
    position = OpenPosition(
        trade_id="00000000-0000-0000-0000-000000000002",  # type: ignore[arg-type]
        symbol="SOLUSDT",
        direction="short",
        strategy="Nested",
        kind="bot",
        entry_price=D("100"),
        price=OpenPositionPrice(),
        targets=[
            OpenPositionTarget(label="TP1", status="filled"),
            OpenPositionTarget(label="TP2", status="partial"),
            OpenPositionTarget(label="TP3"),
        ],
    )
    facts = live_facts(position, coin="SOL", now=NOW)
    assert facts["take_profits_filled"] == ["TP1"]
    assert facts["take_profits_partly_filled"] == ["TP2"]
    assert "opened_at_utc" not in facts and facts["strategy"] == "Nested"


def test_the_trade_set_is_unchanged_and_other_accounts_are_left_out(env: Env) -> None:
    import uuid

    _bot_trade(env, symbol="SOL-USDT")
    _bot_trade(env, symbol="ETH-USDT", account=uuid.uuid4())
    assert [t["coin"] for t in _read(env)] == ["SOL"]
    with env.factory() as session:
        assert read_open_trades(session, env.settings, organization_id=uuid.uuid4(), now=NOW) == []


def test_a_failed_dashboard_read_keeps_the_trade_and_says_so(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bot_trade(env)

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("down")

    monkeypatch.setattr("app.telegram_trade_instructions.control_status.read_open_positions", boom)
    trade = _only(env)
    assert trade["coin"] == "SOL" and "unrealized_pnl_usd" not in trade
    assert "could not be read" in trade["unavailable"]


def test_the_read_is_cached_for_twenty_seconds(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _bot_trade(env)
    _feed(monkeypatch, "104")
    reads: list[int] = []
    real = facts_module.read_open_trades

    def counting(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        reads.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(facts_module, "read_open_trades", counting)
    tick = [0.0]
    source = open_trades_source(
        env.factory, SOFIEN_ORG, env.settings, clock=lambda: NOW, monotonic=lambda: tick[0]
    )
    first = source()
    tick[0] = 19.0
    assert source() is first and len(reads) == 1
    tick[0] = 21.0
    source()
    assert len(reads) == 2


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        (0, "0 minutes"),
        (1, "1 minute"),
        (125, "2 hours 5 minutes"),
        (120, "2 hours"),
        (7 * 1440 + 4 * 60 + 9, "7 days 4 hours"),
        (1440, "1 day"),
        (-5, "0 minutes"),
    ],
)
def test_time_in_trade_wording(minutes: int, text: str) -> None:
    assert time_in_trade(NOW - timedelta(minutes=minutes), NOW) == text


# ------------------------------------------------------------------ the summary line


def test_summary_line_carries_pnl_and_r_or_the_reason() -> None:
    winning = {
        "coin": "ETH",
        "side": "long",
        "entry": "3000",
        "stop": "2900",
        "unrealized_pnl_usd": "+945.12",
        "r_so_far": "+1.23",
    }
    losing = {**winning, "unrealized_pnl_usd": "-12.30", "r_so_far": "-0.12"}
    no_price = {
        "coin": "SOL",
        "side": "long",
        "entry": "100",
        "stop": "95",
        "unavailable": "no fresh price for SOL right now, so profit, loss and R cannot be given",
    }
    assert Snapshot({"open_trades": [winning]}).summary() == (
        "Open trades: ETH long, entry 3000, stop 2900, P&L +$945.12, +1.23R"
    )
    assert "P&L -$12.30, -0.12R" in Snapshot({"open_trades": [losing]}).summary()
    assert (
        "(P&L not available: no fresh price for SOL"
        in Snapshot({"open_trades": [no_price]}).summary()
    )


# ------------------------------------------------------------------ grounding


def test_a_reply_quoting_the_live_pnl_and_r_passes_the_grounding_check(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    command_id, trade_id = _bot_trade(env)
    fill = {"event_kind": "fill", "fill_kind": "target"}
    _exit(env, command_id, "f1", 30, **fill, leg_order=1, quantity=D("0.3"), price=D("110"))
    _feed(monkeypatch, "104")
    snapshot = _snapshot(env)
    [trade] = snapshot.data["open_trades"]
    assert snapshot.refs == (journal_trade(trade_id),)
    assert str(trade_id) not in json.dumps(snapshot.data)
    for reply in (
        "Yes, your SOL long is winning: up $2.80, which is 0.56R, 4.00% above your entry.",
        "SOL is at 104 and the trade is +2.80 (+0.56R). TP1 is filled and 0.7 is still open.",
        f"It has been open {trade['time_in_trade']}; the stop is at 95.",
    ):
        assert not _grounded_reply_is_rejected(reply, snapshot), reply


def test_a_reply_with_an_invented_pnl_fails_the_grounding_check(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bot_trade(env)
    _feed(monkeypatch, "104")
    snapshot = _snapshot(env)
    [trade] = snapshot.data["open_trades"]
    assert trade["unrealized_pnl_usd"] == "+4.00"
    assert _grounded_reply_is_rejected("Your SOL trade is up $945.12 right now.", snapshot)
    assert _grounded_reply_is_rejected("You are at +1.50R on SOL.", snapshot)
    assert not _grounded_reply_is_rejected("Your SOL trade is up $4.00 (0.80R).", snapshot)


def test_unsigned_and_signed_pnl_quotes_both_match() -> None:
    trade = {"coin": "ETH", "unrealized_pnl_usd": "+945.12", "r_so_far": "-0.42"}
    snapshot = Snapshot({"armed": [], "open_trades": [trade]})
    for reply in ("You're up 945.12", "P&L is +945.12", "down 0.42R", "-0.42R so far"):
        assert not _grounded_reply_is_rejected(reply, snapshot), reply
