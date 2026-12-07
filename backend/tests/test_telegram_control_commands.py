"""Owner watchlist and status commands from the bound Telegram chat.

- Grammar: many phrasings are read; questions, chatter and trade instructions are not.
- Watchlist: applied through the Settings store with the venue check first; refusals
  for unknown coins, duplicates and more than five; Undo restores only while unchanged.
- A removed coin's open bot trade stays listed and managed (exit management does not
  read the watchlist).
- Status replies use the dashboard open-positions service's own numbers.
- Routing: control commands are claimed before trade instructions; chat reaches the agent.
"""

from __future__ import annotations

import inspect
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy import text as sql

from app.db.models import (
    AccountRiskAccountingState,
    AuditLog,
    BotRiskSettings,
    JournalTrade,
    KillSwitchState,
)
from app.repositories.watcher_watchlist import WatcherWatchlistRepository
from app.schemas.common import JournalTradeStatus
from app.services.dashboard import open_positions as dashboard_module
from app.telegram_trade_instructions import control_status
from app.telegram_trade_instructions.control import (
    CONTROL_TOOLS,
    StatusIntentReader,
    TelegramControlCommands,
    sample_exchange,
    status_shaped,
)
from app.telegram_trade_instructions.control_grammar import (
    BadCommand,
    StatusQuery,
    WatchlistChange,
    parse_control,
)
from app.telegram_trade_instructions.control_watchlist import (
    CoinCheck,
    VenueCoinChecker,
    WatchlistPlan,
    WatchlistRefusal,
    parse_undo_callback,
    plan_change,
    undo_callback_data,
)
from app.telegram_trade_instructions.parser import claims as trade_claims
from tests.test_dashboard_open_positions import PATH, _bot_trade, _exit, _feed
from tests.test_demo_close_requests_api import ACCOUNT
from tests.test_guest_demo import SOFIEN_ORG, SOFIEN_USER, Env, _make_env
from tests.test_telegram_trade_instructions_inbound import FakeReplier

D = Decimal
DEFAULT = ("BTC", "ZEC", "ETH", "TAO", "HYPE")


# --------------------------------------------------------------------------- #
# Grammar
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("text", "out", "into"),
    [
        ("Watch SOL and LINK instead of TAO and HYPE", ("TAO", "HYPE"), ("SOL", "LINK")),
        ("watch SOL and LINK instead of TAO and HYPE.", ("TAO", "HYPE"), ("SOL", "LINK")),
        ("watch sol, link instead of tao & hype", ("TAO", "HYPE"), ("SOL", "LINK")),
        ("please watch SOL instead of TAO", ("TAO",), ("SOL",)),
        ("replace HYPE with SOL", ("HYPE",), ("SOL",)),
        ("Replace HYPE and TAO with SOL and LINK", ("HYPE", "TAO"), ("SOL", "LINK")),
        ("swap TAO for SOL", ("TAO",), ("SOL",)),
        ("switch TAO to $SOL", ("TAO",), ("SOL",)),
        ("change HYPE to SOLUSDT", ("HYPE",), ("SOL",)),
        ("add SOL", (), ("SOL",)),
        ("add sol to the watchlist", (), ("SOL",)),
        ("add SOL, LINK & ARB to my watchlist please", (), ("SOL", "LINK", "ARB")),
        ("start watching LINK", (), ("LINK",)),
        ("also watch PEPE", (), ("PEPE",)),
        ("watch SOL", (), ("SOL",)),
        ("stop watching TAO", ("TAO",), ()),
        ("Stop watching TAO and HYPE", ("TAO", "HYPE"), ()),
        ("remove TAO from the watchlist", ("TAO",), ()),
        ("drop HYPE", ("HYPE",), ()),
        ("unwatch tao", ("TAO",), ()),
        ("don't watch ZEC", ("ZEC",), ()),
        ("don\u2019t watch ZEC", ("ZEC",), ()),
    ],
)
def test_watchlist_phrasings(text: str, out: tuple[str, ...], into: tuple[str, ...]) -> None:
    assert parse_control(text) == WatchlistChange(coins_out=out, coins_in=into)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("what are you watching?", "watching"),
        ("What coins are you watching", "watching"),
        ("watchlist", "watching"),
        ("show me the watchlist", "watching"),
        ("what's on the watchlist?", "watching"),
        ("what's open?", "open"),
        ("What\u2019s open?", "open"),
        ("whats open", "open"),
        ("open positions", "open"),
        ("positions", "open"),
        ("any open trades?", "open"),
        ("what trades are open?", "open"),
        ("P&L today?", "pnl"),
        ("pnl", "pnl"),
        ("today's pnl", "pnl"),
        ("what's my P&L today?", "pnl"),
        ("how much did I make today?", "pnl"),
        ("status", "status"),
        ("/status", "status"),
        ("Bot status?", "status"),
        ("what's the status?", "status"),
    ],
)
def test_status_phrasings(text: str, kind: str) -> None:
    assert parse_control(text) == StatusQuery(kind)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text",
    [
        "should I watch SOL?",
        "add SOL?",
        "why is TAO dumping?",
        "watch out for the BTC pump",
        "watch BTC closely",
        "add a stop to my ETH trade",
        "remove the stop",
        "drop it",
        "what do you think about SOL?",
        "is HYPE worth watching?",
        "replace my stop with 3100",
        "status of my ETH idea is unclear",
        "what was open yesterday?",
        "long ETH now sl 3120",
        "short BTC 98500 sl 99200",
        "list",
        "cancel all",
        "",
    ],
)
def test_near_misses_are_not_claimed(text: str) -> None:
    assert parse_control(text) is None


def test_trade_instructions_are_never_control_commands() -> None:
    for text in ("long ETH now sl 3120", "cancel ETH", "list", "buy SOL 180 sl 170"):
        assert parse_control(text) is None
    # And no control command is something the trade grammar claims.
    for text in ("add SOL", "replace HYPE with SOL", "what's open?", "status"):
        assert not trade_claims(text)


def test_bad_commands_say_why() -> None:
    assert parse_control("watch SOL instead of SOL") == BadCommand("SOL is both added and removed.")
    assert parse_control("add SOL and SOL") == BadCommand("SOL is named twice.")
    assert isinstance(parse_control("add A1, B1, C1, D1, E1, F1"), (BadCommand, type(None)))
    assert parse_control("add SOL, LINK, ARB, OP, SUI, APT") == BadCommand(
        "name at most 5 coins at a time."
    )


# --------------------------------------------------------------------------- #
# Planning
# --------------------------------------------------------------------------- #


def _slots(*coins: str, off: tuple[str, ...] = ()) -> tuple[tuple[str, bool], ...]:
    return tuple((f"{c}USDT", c not in off) for c in coins)


def test_replace_reuses_the_removed_slots_in_order() -> None:
    plan = plan_change(_slots(*DEFAULT), coins_out=("TAO", "HYPE"), coins_in=("SOL", "LINK"),
                       max_watched=5)  # fmt: skip
    assert isinstance(plan, WatchlistPlan)
    assert plan.after == _slots("BTC", "ZEC", "ETH", "SOL", "LINK")


def test_add_needs_a_free_slot() -> None:
    full = plan_change(_slots(*DEFAULT), coins_out=(), coins_in=("SOL",), max_watched=5)
    assert isinstance(full, WatchlistRefusal) and "all 5 slots are in use" in full.reason
    free = plan_change(_slots(*DEFAULT, off=("TAO",)), coins_out=(), coins_in=("SOL",),
                       max_watched=5)  # fmt: skip
    assert isinstance(free, WatchlistPlan)
    assert free.after == _slots("BTC", "ZEC", "ETH", "SOL", "HYPE")
    short = plan_change(_slots("BTC", "ETH"), coins_out=(), coins_in=("SOL",), max_watched=5)
    assert isinstance(short, WatchlistPlan) and short.after == _slots("BTC", "ETH", "SOL")
    # A switched-off slot that already holds the coin is switched back on.
    own = plan_change(_slots(*DEFAULT, off=("TAO", "HYPE")), coins_out=(), coins_in=("HYPE",),
                      max_watched=5)  # fmt: skip
    assert isinstance(own, WatchlistPlan)
    assert own.after == _slots(*DEFAULT, off=("TAO",))


def test_planning_refusals() -> None:
    slots = _slots(*DEFAULT)
    missing = plan_change(slots, coins_out=("SOL",), coins_in=(), max_watched=5)
    assert isinstance(missing, WatchlistRefusal) and missing.reason.startswith("I'm not watching")
    again = plan_change(slots, coins_out=(), coins_in=("BTC",), max_watched=5)
    assert again == WatchlistRefusal("I'm already watching BTC.")
    capped = plan_change(_slots("BTC", "ETH", "ZEC"), coins_out=(), coins_in=("SOL",),
                         max_watched=3)  # fmt: skip
    assert isinstance(capped, WatchlistRefusal) and "at most 3 coins" in capped.reason
    removed = plan_change(slots, coins_out=("TAO",), coins_in=(), max_watched=5)
    assert isinstance(removed, WatchlistPlan)
    assert removed.after == _slots(*DEFAULT, off=("TAO",))


# --------------------------------------------------------------------------- #
# Handler on the app database
# --------------------------------------------------------------------------- #


class FakeChecker:
    def __init__(self, unknown: tuple[str, ...] = ("FAKE",)) -> None:
        self.unknown = unknown
        self.checked: list[str] = []

    def check(self, coin: str) -> CoinCheck:
        self.checked.append(coin)
        if coin in self.unknown:
            return CoinCheck(False, f"{coin} isn't a trading USDT perpetual on Binance.")
        return CoinCheck(True)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    monkeypatch.setattr(dashboard_module, "partial_exits_enabled", lambda settings, venue: True)
    yield from _make_env(
        governed_blofin_demo_organization_id=str(SOFIEN_ORG),
        governed_blofin_demo_user_id=str(SOFIEN_USER),
        governed_blofin_demo_account_id=str(ACCOUNT),
        telegram_watchlist_commands_enabled=True,
        telegram_status_commands_enabled=True,
    )


NOW = datetime.now(UTC)


def _handler(
    env: Env, *, checker: FakeChecker | None = None, llm: Any = None, **flags: bool
) -> tuple[TelegramControlCommands, FakeReplier]:
    replier = FakeReplier()
    settings = env.settings.model_copy(update=flags) if flags else env.settings
    handler = TelegramControlCommands(
        settings=settings,
        session_factory=env.factory,
        replier=replier,
        organization_id=SOFIEN_ORG,
        user_id=SOFIEN_USER,
        checker=checker or FakeChecker(),
        llm=llm,
        clock=lambda: NOW,
    )
    return handler, replier


def _say(handler: TelegramControlCommands, text: str) -> bool:
    if not handler.claims_message(text):
        return False
    return handler.handle_message(update_id=1, message_id="m", text=text)


def _watched(env: Env) -> tuple[str, ...]:
    with env.factory() as session:
        config = WatcherWatchlistRepository(session).load(SOFIEN_ORG)
    return tuple(slot.symbol[:-4] for slot in config.slots if slot.enabled)


def _revision(env: Env) -> int:
    with env.factory() as session:
        return WatcherWatchlistRepository(session).load(SOFIEN_ORG).revision


def _undo_data(replier: FakeReplier) -> str:
    keyboard = replier.sent[-1][1]
    assert keyboard is not None
    return str(keyboard["inline_keyboard"][0][0]["callback_data"])  # type: ignore[index]


def test_owner_request_replaces_two_coins_at_once(env: Env) -> None:
    handler, replier = _handler(env)
    assert _say(handler, "Watch SOL and LINK instead of TAO and HYPE")
    assert _watched(env) == ("BTC", "ZEC", "ETH", "SOL", "LINK")
    text, keyboard = replier.sent[-1]
    assert "Was: BTC, ZEC, ETH, TAO, HYPE" in text
    assert "Now: BTC, ZEC, ETH, SOL, LINK" in text
    assert "an open trade would keep being managed" in text
    assert keyboard is not None and keyboard["inline_keyboard"][0][0]["text"] == "Undo"  # type: ignore[index]
    assert len(_undo_data(replier)) <= 64  # Telegram's callback_data limit
    with env.factory() as session:
        audit = session.scalars(select(AuditLog).where(AuditLog.resource_type ==
                                "telegram_watchlist_change")).one()  # fmt: skip
        assert audit.organization_id == SOFIEN_ORG
        assert audit.before is not None and audit.after is not None
        assert audit.after["revision"] == audit.before["revision"] + 1


def test_unknown_coin_duplicate_and_full_are_refused_without_a_change(env: Env) -> None:
    checker = FakeChecker(unknown=("FAKE",))
    handler, replier = _handler(env, checker=checker)
    before = _revision(env)
    assert _say(handler, "replace HYPE with FAKE")
    assert replier.sent[-1][0] == (
        "Watchlist not changed: FAKE isn't a trading USDT perpetual on Binance."
    )
    assert _say(handler, "add SOL and SOL")
    assert replier.sent[-1][0] == "Watchlist not changed: SOL is named twice."
    assert _say(handler, "add SOL")
    assert "all 5 slots are in use" in replier.sent[-1][0]
    assert _say(handler, "add BTC")
    assert replier.sent[-1][0] == "Watchlist not changed: I'm already watching BTC."
    assert _say(handler, "stop watching DOGE")
    assert replier.sent[-1][0].startswith("Watchlist not changed: I'm not watching DOGE.")
    assert _revision(env) == before and _watched(env) == DEFAULT
    assert all(sent[1] is None for sent in replier.sent)  # no Undo on a refusal


def test_venue_check_runs_for_each_new_coin_only(env: Env) -> None:
    checker = FakeChecker(unknown=())
    handler, _ = _handler(env, checker=checker)
    assert _say(handler, "stop watching TAO")
    assert checker.checked == []
    assert _say(handler, "add LINK")
    assert checker.checked == ["LINK"]
    assert _watched(env) == ("BTC", "ZEC", "ETH", "LINK", "HYPE")


def test_undo_restores_the_previous_watchlist(env: Env) -> None:
    handler, replier = _handler(env)
    assert _say(handler, "replace HYPE with SOL")
    data = _undo_data(replier)
    assert handler.is_instruction_callback(data)
    handler.handle_callback(message_id="900", callback_query_id="cb", data=data)
    assert replier.answers[-1] == "Undone."
    assert replier.edits[-1] == "↩️ Undone. Watching: BTC, ZEC, ETH, TAO, HYPE"
    assert _watched(env) == DEFAULT
    # A second press finds the watchlist changed since (by the Undo itself).
    handler.handle_callback(message_id="900", callback_query_id="cb", data=data)
    assert replier.answers[-1] == "Can't undo: it changed since."
    assert _watched(env) == DEFAULT


def test_undo_after_another_change_is_refused(env: Env) -> None:
    handler, replier = _handler(env)
    assert _say(handler, "replace HYPE with SOL")
    first = _undo_data(replier)
    assert _say(handler, "replace TAO with LINK")
    handler.handle_callback(message_id="900", callback_query_id="cb", data=first)
    assert replier.answers[-1] == "Can't undo: it changed since."
    assert "Watching now: BTC, ZEC, ETH, LINK, SOL" in replier.sent[-1][0]
    assert _watched(env) == ("BTC", "ZEC", "ETH", "LINK", "SOL")


def test_undo_of_the_latest_change_after_a_refused_one(env: Env) -> None:
    handler, replier = _handler(env)
    assert _say(handler, "replace HYPE with SOL")
    assert _say(handler, "replace TAO with LINK")
    latest = _undo_data(replier)
    handler.handle_callback(message_id="901", callback_query_id="cb", data=latest)
    assert replier.answers[-1] == "Undone."
    assert _watched(env) == ("BTC", "ZEC", "ETH", "TAO", "SOL")


def test_forged_or_foreign_undo_is_not_found(env: Env) -> None:
    handler, replier = _handler(env)
    assert _say(handler, "replace HYPE with SOL")
    data = _undo_data(replier)
    forged = data[:-1] + ("0" if data[-1] != "0" else "1")
    handler.handle_callback(message_id="900", callback_query_id="cb", data=forged)
    assert replier.answers[-1] == "Not found."
    change = uuid.UUID(hex=data.split(":")[2])
    other_org = undo_callback_data(env.settings, uuid.uuid4(), change)
    assert parse_undo_callback(env.settings, SOFIEN_ORG, other_org) is None
    handler.handle_callback(message_id="900", callback_query_id="cb", data=other_org)
    assert replier.answers[-1] == "Not found."
    assert _watched(env) == ("BTC", "ZEC", "ETH", "TAO", "SOL")


def test_removing_a_coin_with_an_open_trade_keeps_it_managed(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    handler, replier = _handler(env)
    assert _say(handler, "replace HYPE with SOL")
    _bot_trade(env)  # an open governed demo SOL trade
    _feed(monkeypatch, "104")
    assert _say(handler, "stop watching SOL")
    text = replier.sent[-1][0]
    assert "Your open SOL trade keeps being managed: stop and targets stay on BloFin." in text
    assert "SOL" not in _watched(env)
    assert _say(handler, "what's open?")
    assert "SOL long" in replier.sent[-1][0]


def test_exit_management_never_reads_the_watchlist() -> None:
    """Ladder, reconcile and the dashboard work per execution command, not per coin."""

    from app.services import governed_blofin_demo
    from app.services.partial_exits import demo, demo_wiring, ladder

    for module in (governed_blofin_demo, demo, demo_wiring, ladder):
        source = inspect.getsource(module)
        assert "watcher_watchlist" not in source and "WatchlistConfiguration" not in source
        assert "enabled_symbols" not in source


def test_status_open_matches_the_dashboard_endpoint(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    command_id, _ = _bot_trade(env)
    fill = {"event_kind": "fill", "fill_kind": "target"}
    _exit(env, command_id, "f1", 30, **fill, leg_order=1, quantity=D("0.3"), price=D("110"))
    _feed(monkeypatch, "115")
    api = env.client.get(PATH, headers=env.sofien_headers()).json()
    with env.factory() as session:
        mine = control_status.read_open_positions(
            session, env.settings, organization_id=SOFIEN_ORG, user_id=SOFIEN_USER
        )
    ours = json.loads(mine.model_dump_json())
    for body in (api, ours):
        body.pop("generated_at")
        for item in body["items"]:
            item["price"].pop("as_of")
    assert ours == api
    handler, replier = _handler(env)
    assert _say(handler, "what's open?")
    text = replier.sent[-1][0]
    [item] = api["items"]
    assert D(item["unrealized_pnl_percent"]) == D("15.00")
    assert "Open positions: 1" in text and "SOL long (Bot)" in text
    assert "Entry 100 · now 115" in text
    assert "P&L +15.00% · +2.10R (+$10.50)" in text  # 0.7 coins open x 15
    assert "Stop 95 · Next TP2 120 (+$4.00 if hit)" in text
    assert D(item["unrealized_pnl"]) == D("10.50") and D(item["unrealized_r"]) == D("2.10")


def test_pnl_today_budget_and_kill_switch(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    command_id, _ = _bot_trade(env)
    fill = {"event_kind": "fill", "fill_kind": "target"}
    _exit(env, command_id, "f1", 5, **fill, leg_order=1, quantity=D("0.3"), price=D("110"))
    _feed(monkeypatch, "104")
    _, closed_trade = _bot_trade(env, status=JournalTradeStatus.CLOSED)
    today = NOW.date()
    with env.factory() as session:
        session.execute(sql("PRAGMA foreign_keys=OFF"))  # no execution account row
        trade = session.get(JournalTrade, closed_trade)
        assert trade is not None
        trade.exit_time = NOW - timedelta(minutes=1)
        trade.net_pnl = D("-7.50")
        session.add(
            BotRiskSettings(
                id=1, risk_per_trade_pct=D("1"), daily_stop_pct=D("5"), grade_risk_overrides={},
                grades_gate_entries=False, leverage=10, margin_mode="isolated",
            )
        )  # fmt: skip
        session.add(
            AccountRiskAccountingState(
                organization_id=SOFIEN_ORG, account_id=ACCOUNT, max_notional=D("1000"),
                max_daily_loss=D("100"), max_trade_slots=5, max_symbol_notional=D("1000"),
                demo_equity_baseline=D("1000"), demo_equity_baseline_date=today,
                demo_equity_last=D("990"), demo_equity_last_at=NOW,
            )
        )  # fmt: skip
        session.add(KillSwitchState(organization_id=SOFIEN_ORG, active=True))
        session.commit()
    handler, replier = _handler(env)
    assert _say(handler, "P&L today?")
    reply = replier.sent[-1][0]
    # Realised: TP1 today 0.3 x 10 = $3.00, the closed trade -$7.50. Unrealised 0.7 x 4.
    assert "P&L today (UTC): -$1.70 (-0.17%)" in reply
    assert "Realised -$4.50 · Unrealised +$2.80" in reply
    assert "Daily budget: 1.00% used of 5%" in reply
    assert "Kill switch: ON, no new entries" in reply
    assert _say(handler, "status")
    status = replier.sent[-1][0]
    assert "P&L today (UTC): -$1.70" in status and "Open positions: 1" in status
    assert "Watching (5): BTC, ZEC, ETH, TAO, HYPE" in status
    assert "Prices:" in status


def test_pnl_without_an_equity_reading_today(env: Env) -> None:
    handler, replier = _handler(env)
    assert _say(handler, "pnl")
    assert replier.sent[-1][0] == (
        "P&L today (UTC): $0.00\nRealised $0.00 · Unrealised $0.00\n"
        "Daily budget (5%): no demo equity reading yet today\nKill switch: off"
    )


def test_watching_reply_names_the_price_source(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    sources = {"BTC": "Binance", "ZEC": "Binance", "ETH": "Binance", "TAO": "Bybit (failover)"}
    monkeypatch.setattr(
        control_status, "price_sources", lambda s, st, coins: {c: sources.get(c, "no fresh price")
                                                             for c in coins}
    )  # fmt: skip
    handler, replier = _handler(env)
    assert _say(handler, "what are you watching?")
    assert replier.sent[-1][0] == (
        "Watching (5): BTC, ZEC, ETH, TAO, HYPE\n"
        "Prices: Binance for BTC, ZEC, ETH; Bybit (failover) for TAO; no fresh price for HYPE"
    )


def test_flags_off_claim_nothing(env: Env) -> None:
    off, _ = _handler(
        env, telegram_watchlist_commands_enabled=False, telegram_status_commands_enabled=False
    )
    for text in ("add SOL", "status", "what are you watching?"):
        assert not off.claims_message(text)
    status_only, _ = _handler(env, telegram_watchlist_commands_enabled=False)
    assert status_only.claims_message("status") and not status_only.claims_message("add SOL")
    assert not status_only.is_instruction_callback("tw1:u:00:00")
    watch_only, _ = _handler(env, telegram_status_commands_enabled=False)
    assert watch_only.claims_message("add SOL") and watch_only.claims_message("watchlist")
    assert not watch_only.claims_message("what's open?")


def test_tools_are_typed_and_run_the_same_operations(env: Env) -> None:
    assert {tool.name for tool in CONTROL_TOOLS} == {
        "watchlist_replace", "watchlist_add", "watchlist_remove", "status",
    }  # fmt: skip
    handler, _ = _handler(env)
    reply = handler.call_tool("watchlist_replace", {"coins_out": ["hype"], "coins_in": ["SOL"]})
    assert "Now: BTC, ZEC, ETH, TAO, SOL" in reply.text and reply.keyboard is not None
    assert handler.call_tool("watchlist_add", {"coins": []}).text.startswith("I couldn't read")
    assert handler.call_tool("status", {"kind": "watching"}).text.startswith("Watching (5)")
    assert handler.call_tool("trade", {}).text == "I can't do that from Telegram."


# --------------------------------------------------------------------------- #
# LLM fallback (status only)
# --------------------------------------------------------------------------- #


def test_llm_picks_a_status_reply_for_other_wordings(env: Env) -> None:
    calls: list[str] = []

    def complete(message: str, prompt: Any, correlation: str) -> str:
        calls.append(message)
        assert prompt.id == "telegram_control_intent" and len(prompt.sha256) == 64
        return '{"intent": "pnl"}' if "day" in message else '{"intent": "other"}'

    reader = StatusIntentReader(complete=complete)
    handler, replier = _handler(env, llm=reader, telegram_status_llm_fallback_enabled=True)
    assert _say(handler, "how's my profit looking for the day")
    assert replier.sent[-1][0].startswith("P&L today (UTC)")
    assert not handler.claims_message("are my trades doing ok vs the backtest")
    assert not handler.claims_message("why is BTC pumping")  # not status-shaped: no call
    assert not handler.claims_message("long ETH 3100 sl 3000 if the trade looks good")
    assert calls == [
        "how's my profit looking for the day",
        "are my trades doing ok vs the backtest",
    ]
    off, _ = _handler(env, llm=reader)  # fallback flag off
    assert not off.claims_message("how's my profit looking for the day")


def test_status_shaped_gate() -> None:
    assert status_shaped("how are my open trades doing")
    assert not status_shaped("why is BTC pumping")
    assert not status_shaped("short SOL 190 sl 195 if the trade fails")


# --------------------------------------------------------------------------- #
# Venue checker (fakes; no network)
# --------------------------------------------------------------------------- #


def test_venue_checker_needs_all_three_venues(env: Env) -> None:
    seen: list[str] = []

    def ok(name: str) -> Any:
        def read(coin: str) -> CoinCheck:
            seen.append(name)
            return CoinCheck(True)

        return read

    def missing(coin: str) -> CoinCheck:
        return CoinCheck(False, f"{coin} isn't a USDT perpetual on BloFin.")

    assert (
        VenueCoinChecker(env.settings, reads=(ok("binance"), ok("bybit"), ok("blofin")))
        .check("SOL")
        .ok
    )
    assert seen == ["binance", "bybit", "blofin"]
    refused = VenueCoinChecker(env.settings, reads=(ok("binance"), ok("bybit"), missing))
    assert refused.check("SOL") == CoinCheck(False, "SOL isn't a USDT perpetual on BloFin.")


def test_venue_checker_reads_real_payload_shapes(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from app.market_contracts import contract_discovery
    from app.market_contracts.provider_contracts import ContractProviderUnreachableError

    checker = VenueCoinChecker(env.settings)
    book = {
        "futuresType": "U_MARGINED",
        "symbols": [
            {"symbol": "SOLUSDT", "contractType": "PERPETUAL", "quoteAsset": "USDT",
             "status": "TRADING", "baseAsset": "SOL", "filters": []},
        ],
    }  # fmt: skip
    monkeypatch.setattr(
        contract_discovery, "fetch_binance_usdm_exchange_info", lambda **kwargs: book
    )
    assert checker._binance("SOL").ok
    assert checker._binance("LINK") == CoinCheck(
        False, "LINK isn't a trading USDT perpetual on Binance."
    )

    def unreachable(**kwargs: Any) -> dict[str, object]:
        raise ContractProviderUnreachableError("blocked")

    monkeypatch.setattr(contract_discovery, "fetch_binance_usdm_exchange_info", unreachable)
    assert not VenueCoinChecker(env.settings)._binance("SOL").ok

    class Response:
        status_code = 200

        @staticmethod
        def json() -> dict[str, object]:
            return {"result": {"category": "linear", "list": [
                {"symbol": "SOLUSDT", "contractType": "LinearPerpetual", "quoteCoin": "USDT",
                 "status": "Trading", "baseCoin": "SOL"}]}}  # fmt: skip

    monkeypatch.setattr(httpx, "get", lambda *a, **k: Response())
    assert checker._bybit("SOL").ok
    assert not checker._bybit("LINK").ok

    def down(*a: Any, **k: Any) -> Any:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(httpx, "get", down)
    assert checker._bybit("SOL") == CoinCheck(False, "I couldn't reach Bybit to check SOL.")

    class Client:
        def __init__(self, rows: list[dict[str, object]]) -> None:
            self.rows = rows
            self.calls: list[tuple[str, str]] = []

        def request(self, method: str, path: str, params: dict[str, str]) -> object:
            self.calls.append((method, path))
            return {"code": "0", "data": self.rows}

    client = Client([])

    class Provider:
        _client = client

    monkeypatch.setattr(
        "app.telegram_trade_instructions.executor.governed_demo_provider_factory",
        lambda settings: lambda: Provider(),
    )
    assert checker._blofin("SOL") == CoinCheck(False, "SOL isn't a USDT perpetual on BloFin.")
    assert client.calls == [("GET", "/api/v1/market/instruments")]  # reads only


# --------------------------------------------------------------------------- #
# Routing through the activation controller, and the guest demo sample
# --------------------------------------------------------------------------- #


def test_controller_routes_control_commands_before_trade_instructions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.telegram_paper_agent.errors import PaperTelegramTenantError
    from tests.test_telegram_paper_activation import _world
    from tests.test_telegram_trade_instructions_routing import (
        _callback,
        _FakeInstructions,
        _message,
    )

    class FakeControl:
        def __init__(self) -> None:
            self.messages: list[str] = []
            self.callbacks: list[str] = []

        @staticmethod
        def claims_message(text: str) -> bool:
            return parse_control(text) is not None

        @staticmethod
        def is_instruction_callback(data: str | None) -> bool:
            return bool(data) and str(data).startswith("tw1:")

        def handle_message(self, **kwargs: Any) -> bool:
            self.messages.append(str(kwargs["text"]))
            return True

        def handle_callback(self, **kwargs: Any) -> None:
            self.callbacks.append(str(kwargs["data"]))

    world = _world(
        updates=(
            _message(31, "Watch SOL and LINK instead of TAO and HYPE"),
            _message(32, "long ETH now sl 3120"),
            _message(33, "should I watch SOL?"),
            _callback(34, "tw1:u:" + "0" * 32 + ":" + "0" * 16),
            _message(35, "what's open?"),
        )
    )
    control, instructions = FakeControl(), _FakeInstructions()
    world.controller._control_commands = control  # type: ignore[assignment]
    world.controller._trade_instructions = instructions  # type: ignore[assignment]
    world.controller.arm()
    chat: list[str] = []

    def _agent_message(**kwargs: object) -> None:
        chat.append(str(kwargs.get("text")))
        raise PaperTelegramTenantError("not under test")

    monkeypatch.setattr(world.agent, "handle_inbound_message", _agent_message)
    world.controller.poll_once()
    assert control.messages == ["Watch SOL and LINK instead of TAO and HYPE", "what's open?"]
    assert control.callbacks == ["tw1:u:" + "0" * 32 + ":" + "0" * 16]
    assert instructions.messages == ["long ETH now sl 3120"]
    assert chat == ["should I watch SOL?"]


def test_guest_sample_shows_the_commands_with_sample_data() -> None:
    lines = sample_exchange()
    owner = [text for speaker, text, _ in lines if speaker == "owner"]
    assert owner == ["Watch SOL and LINK instead of TAO and HYPE", "what's open?", "P&L today?"]
    assert ("bot", lines[1][1], "Undo") == lines[1]
    for speaker, text, _ in lines:
        if speaker == "owner":
            assert parse_control(text) is not None
    assert "Now: BTC, ZEC, ETH, SOL, LINK" in lines[1][1]
    assert "+0.57R (+$17.00)" in lines[3][1]  # dollars next to the R
    assert "Daily budget" in lines[5][1]
