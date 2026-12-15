"""Telegram market alerts end to end on Postgres: arm, send, list/cancel, expiry,
restart rehydration and the Bot page card. Fake feed, market and Telegram; no network."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.db import models
from app.db.telegram_trade_instructions import TelegramTradeInstructionRow
from app.services.guest_demo_seed_common import SeedContext
from app.services.guest_demo_seed_telegram import _SAMPLES, seed_telegram_instructions
from app.telegram_trade_instructions.alert_eval import LevelSet
from app.telegram_trade_instructions.alert_hook import AlertHook
from app.telegram_trade_instructions.alert_watch import LevelBook
from app.telegram_trade_instructions.conditions import Candle
from app.telegram_trade_instructions.inbound import InstructionRecipient, TradeInstructionInbound
from app.telegram_trade_instructions.store import InstructionStore
from app.telegram_trade_instructions.view import telegram_instructions_view
from tests.test_telegram_alerts import FakeFeed
from tests.test_telegram_trade_instructions_inbound import FakeReplier, _settings

D = Decimal
NOW = datetime(2026, 12, 7, 14, 30, tzinfo=UTC)
UUID_TEXT = re.compile(r"[0-9a-f]{8}-?[0-9a-f]{4}|[0-9a-f]{32}")


class FakeMarket:
    def __init__(self) -> None:
        self.prices = {"SOL-USDT": D("139.2"), "BTC-USDT": D("97400"), "PEPE-USDT": D("0.0000123")}
        self.listed = {"PEPE-USDT"}
        self.reads: list[str] = []

    def instrument_listed(self, instrument: str) -> bool | None:
        self.reads.append(instrument)
        return instrument in self.listed

    def last_price(self, instrument: str) -> Decimal | None:
        return self.prices.get(instrument)


class MarketFeed(FakeFeed):
    """The live feed price is the market's (as after the demo socket's first push)."""

    def __init__(self, market: FakeMarket) -> None:
        super().__init__()
        self.market = market

    def reference(self, instrument: str) -> object:
        price = self.market.prices.get(instrument)
        if price is None:
            raise LookupError(instrument)
        return SimpleNamespace(price=price, is_live=self.live)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    url = os.getenv("PHASE1_POSTGRES_URL") or os.getenv("AT028_POSTGRES_URL")
    if not url:
        pytest.skip("Requires a disposable PHASE1_POSTGRES_URL or AT028_POSTGRES_URL")
    from tests.support.postgres_template import clone_database, drop_clone

    engine = clone_database(url)
    w = SimpleNamespace(factory=sessionmaker(bind=engine), org=uuid4(), user=uuid4())
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Synthetic org"))
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        session.commit()
    w.clock = Clock()
    w.market = FakeMarket()
    w.replier = FakeReplier()
    w.update = 0
    _boot(w)
    yield w
    drop_clone(engine)


def _boot(w: SimpleNamespace, *, trade: bool = False) -> None:
    """A fresh process: new feed, watcher and handler over the same database."""

    settings = _settings(
        telegram_trade_instructions_enabled=trade, telegram_market_alerts_enabled=True
    )
    w.feed = MarketFeed(w.market)
    levels = LevelBook(fetch=lambda *_: [])
    levels._cache[("BTC-USDT", "1h")] = (
        1e18,
        LevelSet(supports=(D("96000"),), resistances=(D("99000"),)),
    )
    w.hook = AlertHook(
        settings=settings,
        session_factory=w.factory,
        replier=w.replier,
        organization_id=w.org,
        feed=w.feed,
        market=w.market,
        levels=levels,
        clock=w.clock,
    )
    w.inbound = TradeInstructionInbound(
        settings=settings,
        store=InstructionStore(w.factory),
        replier=w.replier,
        recipient=InstructionRecipient(
            organization_id=w.org, user_id=w.user, bot_id="bot", chat_id="42"
        ),
        clock=w.clock,
        alerts=w.hook,
    )


def _send(w: SimpleNamespace, text: str) -> tuple[str, dict[str, object] | None]:
    assert w.inbound.claims_message(text), text
    w.update += 1
    before = len(w.replier.sent)
    assert w.inbound.handle_message(update_id=w.update, message_id="m", text=text)
    assert len(w.replier.sent) == before + 1
    return w.replier.sent[-1]


def _push(w: SimpleNamespace, coin: str, close: str, minute: int = 0) -> None:
    candle = Candle(
        open_time=NOW + timedelta(minutes=minute),
        open=D(close),
        high=D(close),
        low=D(close),
        close=D(close),
        volume=D(1),
    )
    w.hook.watcher.on_update(f"{coin}-USDT", "1m", candle)


def _row(w: SimpleNamespace, text: str) -> TelegramTradeInstructionRow:
    with w.factory() as session:
        row = session.scalar(
            select(TelegramTradeInstructionRow).where(TelegramTradeInstructionRow.raw_text == text)
        )
        assert row is not None
        session.expunge(row)
        return row


def _callback(keyboard: dict[str, object] | None) -> str:
    assert keyboard is not None
    return str(keyboard["inline_keyboard"][0][0]["callback_data"])  # type: ignore[index]


def test_price_alert_arms_at_once_and_sends_one_message(world: SimpleNamespace) -> None:
    w = world
    text, keyboard = _send(w, "tell me when SOL hits 145")
    assert text.splitlines()[0] == "🔔 Alert set: SOL rises to $145 (now $139.2)"
    assert "Once, then it stops." in text and "Alerts never trade." in text
    assert _callback(keyboard).startswith("ta1:c:")
    row = _row(w, "tell me when SOL hits 145")
    assert (row.kind, row.state, row.side, row.stop) == ("alert", "armed", None, None)
    assert row.trigger_direction == "rises_to" and row.level == D("145")
    assert row.expires_at == datetime(2026, 12, 7, 23, 59, 59, tzinfo=UTC)  # end of UTC day
    assert w.market.reads == []  # a listed coin needs no instrument read
    _push(w, "SOL", "144")
    _push(w, "SOL", "145.2", 1)
    message = w.replier.sent[-1][0]
    assert message.splitlines()[0] == "🔔 SOL rose to $145"
    assert message.splitlines()[1].startswith("Price $145.2 at Mon ")
    assert "Alert done." in message and not UUID_TEXT.search(message)
    row = _row(w, "tell me when SOL hits 145")
    assert (row.state, row.reason) == ("closed", "alert_sent")
    assert row.plan["alert"]["sent"] == 1
    count = len(w.replier.sent)
    _push(w, "SOL", "144", 2)
    _push(w, "SOL", "146", 3)
    assert len(w.replier.sent) == count


def test_alerts_only_mode_claims_alerts_list_and_cancel_but_no_trades(
    world: SimpleNamespace,
) -> None:
    assert not world.inbound.claims_message("long ETH now sl 3120")
    assert world.inbound.claims_message("list")
    assert world.inbound.claims_message("cancel all")
    assert not world.inbound.claims_message("what do you think of SOL?")
    text, _ = _send(world, "list")
    assert text == "No open instructions."


def test_unlisted_coin_is_validated_and_typos_are_refused(world: SimpleNamespace) -> None:
    w = world
    text, keyboard = _send(w, "notify me when volume spikes on PEPE")
    assert text.startswith("🔔 Alert set: PEPE volume spike (5m)") and keyboard is not None
    assert w.market.reads == ["PEPE-USDT"] and ("PEPE-USDT", "5m") in w.feed.subscribed
    text, keyboard = _send(w, "tell me when FAKECOIN hits 3")
    assert text == "Not set: FAKECOIN is not a USDT perpetual on BloFin." and keyboard is None
    assert _row(w, "tell me when FAKECOIN hits 3").state == "refused"
    text, _ = _send(w, "alert me if BTC drops below 98")
    assert text.startswith("Not set: $98 is 100% from BTC now ($97,400)")
    text, _ = _send(w, "notify me when volume spikes on HYPE on 15m")
    assert text.startswith("Not set: Volume alerts use 1m or 5m candles.")


def test_list_cancel_and_the_cancel_button(world: SimpleNamespace) -> None:
    w = world
    _send(w, "tell me when SOL hits 145")
    _, pepe_keyboard = _send(w, "notify me when volume spikes on PEPE")
    _send(w, "alert me every time BTC drops below 97k for a week")
    listing, _ = _send(w, "list")
    assert listing.splitlines()[0] == "Alerts:"
    assert "- SOL rises to $145, until Tue 00:59 CET" in listing
    assert "- BTC drops to $97,000, every time, until Thu 15:30 CET" in listing  # capped at 72h
    assert not UUID_TEXT.search(listing)
    text, _ = _send(w, "cancel SOL")
    assert text == "Cancelled alert: SOL rises to $145, until Tue 00:59 CET"
    assert w.inbound.claims_message("cancel PEPE")  # unlisted coin with an open alert
    assert not w.inbound.claims_message("cancel DOGE")
    w.inbound.handle_callback(message_id="9", callback_query_id="q", data=_callback(pepe_keyboard))
    assert w.replier.answers[-1] == "Cancelled." and w.replier.edits[-1].startswith(
        "Cancelled alert: PEPE volume spike"
    )
    w.inbound.handle_callback(message_id="9", callback_query_id="q", data=_callback(pepe_keyboard))
    assert w.replier.answers[-1] == "Already cancelled."
    text, _ = _send(w, "cancel all")
    assert text.startswith("Cancelled alert: BTC drops to $97,000, every time")
    assert not w.hook.watcher.watched()
    _push(w, "BTC", "96000")
    assert _send(w, "list")[0] == "No open instructions."


def test_expiry_ends_the_alert_and_tells_the_owner(world: SimpleNamespace) -> None:
    w = world
    _send(w, "tell me when SOL hits 145 for 2h")
    w.clock.now = NOW + timedelta(hours=2, seconds=1)
    _push(w, "SOL", "150")  # past expiry: never sends
    assert w.inbound.sweep_expired() == 1
    assert w.replier.sent[-1][0] == "Alert ended: SOL rises to $145, until Mon 17:30 CET"
    assert _row(w, "tell me when SOL hits 145 for 2h").state == "expired"
    assert not w.hook.watcher.watched()
    assert w.inbound.sweep_expired() == 0


def test_restart_resumes_watching_with_phase_and_cooldown(world: SimpleNamespace) -> None:
    w = world
    _send(w, "tell me every time SOL goes above 145")
    _push(w, "SOL", "146")
    assert w.replier.sent[-1][0].startswith("🔔 SOL rose to $145")
    row = _row(w, "tell me every time SOL goes above 145")
    assert row.state == "armed" and row.plan["alert"]["phase"] == "rearm"
    sent = len(w.replier.sent)
    _boot(w)  # the process restarts: nothing is watched in memory
    assert not w.hook.watcher.watched()
    assert w.inbound.ensure_watching() == 1
    assert w.inbound.ensure_watching() == 0  # already watching
    w.clock.now = NOW + timedelta(minutes=10)
    _push(w, "SOL", "144", 10)
    _push(w, "SOL", "145.5", 11)  # a fresh cross, but inside the 30 min cooldown
    assert len(w.replier.sent) == sent
    w.clock.now = NOW + timedelta(minutes=31)
    _push(w, "SOL", "144", 31)
    _push(w, "SOL", "145.5", 32)
    assert len(w.replier.sent) == sent + 1
    assert _row(w, "tell me every time SOL goes above 145").plan["alert"]["sent"] == 2


def test_unreadable_alert_row_is_marked_failed_on_resume(world: SimpleNamespace) -> None:
    w = world
    _send(w, "tell me when SOL hits 145")
    row = _row(w, "tell me when SOL hits 145")
    InstructionStore(w.factory).record(row.id, parsed={"alert": {"coin": "SOL"}})
    _boot(w)
    assert w.inbound.ensure_watching() == 0
    assert _row(w, "tell me when SOL hits 145").state == "failed"
    assert w.replier.sent[-1][0].startswith("Stopped watching an alert on SOL")


def test_level_alert_names_the_level(world: SimpleNamespace) -> None:
    w = world
    text, _ = _send(w, "alert me when BTC reaches support")
    assert text.splitlines()[:2] == [
        "🔔 Alert set: BTC near support (1h) (now $97,400)",
        "Nearest support now: $96,000 (1.46% away)",
    ]
    _push(w, "BTC", "96200")
    message = w.replier.sent[-1][0]
    assert message.startswith("🔔 BTC at support $96,000 (1h swing low, 0.21% away)")


def test_trade_paths_never_see_alert_rows(world: SimpleNamespace) -> None:
    w = world
    _boot(w, trade=True)
    _send(w, "tell me when SOL hits 145")
    store = InstructionStore(w.factory)
    assert store.open_views(w.org) == []
    assert store.armed_rows(w.org, now=NOW) == []
    w.clock.now = NOW + timedelta(days=1)
    assert store.due_expired(now=w.clock.now) == []
    w.clock.now = NOW
    # The trade resume path (no executor) leaves the alert armed and watched.
    w.inbound.ensure_watching()
    assert _row(w, "tell me when SOL hits 145").state == "armed"
    assert w.inbound.claims_message("long ETH now sl 3120")


def test_card_shows_alerts_and_the_guest_demo_has_one(world: SimpleNamespace) -> None:
    w = world
    _send(w, "tell me when SOL hits 145")
    settings = _settings(
        telegram_trade_instructions_enabled=False, telegram_market_alerts_enabled=True
    )
    with w.factory() as session:
        view = telegram_instructions_view(session, settings, organization_id=w.org, now=NOW)
    assert view.alerts_enabled and view.items == []
    assert [(a.watch, a.state, a.sent) for a in view.alerts] == [
        ("SOL rises to $145", "watching", 0)
    ]
    guest = uuid4()
    with w.factory() as session:
        session.add(models.Organization(id=guest, name="Guest", is_guest_sandbox=True))
        session.commit()
        ctx = SeedContext(session, _settings(), organization_id=guest, user_id=w.user, now=NOW)
        # Every sample instruction plus the one sample alert (not a hard-coded count).
        assert seed_telegram_instructions(ctx) == len(_SAMPLES) + 1
        session.commit()
        demo = telegram_instructions_view(session, _settings(), organization_id=guest)
    assert demo.simulation and demo.alerts_enabled
    (alert,) = demo.alerts
    assert alert.state == "sent" and alert.watch == "SOL rises to $148"
    texts = [line.text for line in demo.example]
    index = texts.index("tell me when SOL hits 148")
    assert texts[index + 1].startswith("🔔 Alert set: SOL rises to $148")
    assert demo.example[index + 1].button == "Cancel"
    assert texts[index + 2].startswith("🔔 SOL rose to $148")
    assert any(text.startswith("Skipped: price sliced through the level") for text in texts)


def test_a_failed_send_keeps_the_alert_armed_and_retries_then_gives_up(
    world: SimpleNamespace,
) -> None:
    w = world
    _send(w, "tell me when SOL hits 145")
    _send(w, "tell me when SOL hits 150")
    delivered: list[str] = []
    outcomes = iter([False, True])

    def flaky(*, text: str, keyboard: dict[str, object] | None = None) -> bool:
        ok = next(outcomes)
        if ok:
            delivered.append(text)
        return ok

    w.replier.send = flaky
    _push(w, "SOL", "146")  # the send fails: still armed, not marked sent
    row = _row(w, "tell me when SOL hits 145")
    assert (row.state, row.plan["alert"]["sent"]) == ("armed", 0)
    assert w.hook.watcher.watching(row.id)
    _push(w, "SOL", "146.5", 1)  # next evaluation retries and succeeds
    row = _row(w, "tell me when SOL hits 145")
    assert (row.state, row.reason) == ("closed", "alert_sent") and len(delivered) == 1

    w.replier.send = lambda **_: False  # the outage
    for minute in range(2, 6):
        _push(w, "SOL", str(151 + minute), minute)
    row = _row(w, "tell me when SOL hits 150")
    assert (row.state, row.reason) == ("failed", "send_failed")
    assert not w.hook.watcher.watching(row.id)


def test_cancel_scopes_say_what_was_cancelled(world: SimpleNamespace) -> None:
    w = world
    _boot(w, trade=True)
    _send(w, "tell me when SOL hits 145")
    _send(w, "tell me when BTC hits 98000")
    assert _send(w, "cancel SOL alert")[0].startswith("Cancelled alert: SOL rises to $145")
    assert _send(w, "cancel trades")[0] == "Nothing to cancel."
    assert _row(w, "tell me when BTC hits 98000").state == "armed"
    text, _ = _send(w, "cancel all alerts")
    assert text.startswith("Cancelled alert: BTC rises to $98,000")
    assert _send(w, "cancel alerts")[0] == "No open alerts to cancel."
    _send(w, "tell me when SOL hits 146")
    _send(w, "notify me when volume spikes on PEPE")
    assert _send(w, "cancel PEPE alert")[0].startswith("Cancelled alert: PEPE volume spike")
    assert _row(w, "tell me when SOL hits 146").state == "armed"
    assert _send(w, "cancel alerts")[0].startswith("Cancelled alert: SOL rises to $146")
    assert not w.hook.watcher.watched()
    assert ("SOL-USDT", "1m") in w.feed.unsubscribed


def test_card_keeps_trades_and_alerts_in_their_own_limits_and_expires_stale_rows(
    world: SimpleNamespace,
) -> None:
    w = world
    _boot(w, trade=True)
    for price in range(141, 141 + 22):
        _send(w, f"tell me when SOL hits {price + 10}")
    store = InstructionStore(w.factory)
    for i in range(2):
        w.update += 1
        row_id = store.claim_update(
            instruction_id=uuid4(), organization_id=w.org, user_id=w.user, bot_id="bot",
            update_id=5000 + i,
            message_id="m", received_at=NOW - timedelta(days=1),
            raw_text=f"long ETH now sl {3100 + i}",
            parser="grammar",
        )  # fmt: skip
        assert row_id is not None
        store.record(
            row_id, outcome="instruction", coin="ETH", side="long", stop=D("3100"),
            kind="now", state="closed", reason="completed",
        )  # fmt: skip
    settings = _settings(
        telegram_trade_instructions_enabled=True, telegram_market_alerts_enabled=True
    )
    with w.factory() as session:
        view = telegram_instructions_view(session, settings, organization_id=w.org, now=NOW)
    assert len(view.items) == 2 and all(i.coin == "ETH" for i in view.items)
    assert len(view.alerts) <= 20
    with w.factory() as session:  # the sweep never ran (flag off): past expiry is expired
        view = telegram_instructions_view(
            session, settings, organization_id=w.org, now=NOW + timedelta(days=2)
        )
    assert {a.state for a in view.alerts} == {"expired"}
