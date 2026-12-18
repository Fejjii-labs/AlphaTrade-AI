"""Disposable PostgreSQL: a demo trade's open page is retried until Telegram takes it.

Production, 17 Dec 2026: a BTC short (D-line, 1h) sent "Demo trade closed" with no
"Demo trade opened" before it. The open page was queued once, by the reconcile that
first journaled the entry, and sent once on a background thread. When that one send
failed (Telegram error or timeout, or the worker restarting before the thread ran),
nothing tried again: every later reconcile saw the journaled entry and skipped the
page, while the close page still went out at the stop-out.

Only Telegram's HTTP send is faked; the reconcile, the queue, the after-commit
background send and the durable record are the production code.
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import select

from app.db.models import JournalTrade
from app.providers.alert_delivery.base import AlertDeliveryResult
from app.providers.alert_delivery.telegram import TelegramAlertDeliveryProvider
from app.schemas.common import AlertDeliveryChannel, JournalTradeStatus
from app.services import safety_alerts
from app.services.safety_alerts import reset_safety_alert_dedup
from tests.support.postgres_persistence import requires_postgres
from tests.test_governed_demo_lifecycle import open_world

pytestmark = requires_postgres


class FakeTelegram:
    """Records what reached Telegram; refuses every send while ``down``."""

    def __init__(self) -> None:
        self.down = True
        self.sent: list[str] = []
        self.refused: list[str] = []
        self._lock = threading.Lock()

    def deliver(self, _provider, payload, *, bypass_enable_check=False):
        with self._lock:
            if self.down:
                self.refused.append(payload.message)
                return AlertDeliveryResult(
                    success=False,
                    channel=AlertDeliveryChannel.TELEGRAM,
                    error="simulated Telegram timeout",
                )
            self.sent.append(payload.message)
            return AlertDeliveryResult(success=True, channel=AlertDeliveryChannel.TELEGRAM)

    def opens(self, messages: list[str]) -> list[str]:
        return [m for m in messages if m.startswith("🟢 Demo trade opened")]

    def closes(self, messages: list[str]) -> list[str]:
        return [m for m in messages if "Demo trade closed" in m.splitlines()[0]]


def _drain() -> None:
    """Wait until the background Telegram thread has sent everything queued so far."""

    executor = safety_alerts._BACKGROUND
    if executor is not None:
        executor.submit(lambda: None).result(timeout=10)


@pytest.fixture
def telegram(monkeypatch: pytest.MonkeyPatch) -> FakeTelegram:
    reset_safety_alert_dedup()
    fake = FakeTelegram()
    for module in ("governed_blofin_demo", "demo_trade_telegram"):
        monkeypatch.setattr(f"app.services.{module}.demo_trade_pages_enabled", lambda *_: True)
    monkeypatch.setattr(safety_alerts, "safety_alert_telegram_allowed", lambda *_: True)
    monkeypatch.setattr(safety_alerts, "telegram_safety_configured", lambda *_: True)
    monkeypatch.setattr(
        TelegramAlertDeliveryProvider,
        "deliver",
        lambda provider, payload, **kw: fake.deliver(provider, payload, **kw),
    )
    yield fake
    _drain()
    reset_safety_alert_dedup()


def _reconcile(world) -> str:
    with world.factory() as session:
        reason = world.loop.reconcile_command(session, command_id=world.command_id)
    _drain()
    return reason


def test_open_page_that_failed_is_sent_before_the_stop_out_close_page(monkeypatch, telegram):
    # The entry is journaled and its one open page fails at Telegram.
    world = open_world(monkeypatch)
    _drain()
    assert len(telegram.opens(telegram.refused)) == 1
    assert telegram.sent == []
    telegram.down = False

    # The stop fires before any other reconcile: the owner must still see the entry,
    # and before the close.
    world.venue.exited = True
    assert _reconcile(world) == "demo_closed_reconciled"
    with world.factory() as session:
        assert session.scalar(select(JournalTrade)).status is JournalTradeStatus.CLOSED
    assert len(telegram.opens(telegram.sent)) == 1, telegram.sent
    assert len(telegram.closes(telegram.sent)) == 1, telegram.sent
    assert telegram.sent.index(telegram.opens(telegram.sent)[0]) < telegram.sent.index(
        telegram.closes(telegram.sent)[0]
    )


def test_open_page_that_failed_is_retried_while_the_trade_is_open_and_sent_once(
    monkeypatch, telegram
):
    world = open_world(monkeypatch)
    _drain()
    assert len(telegram.opens(telegram.refused)) == 1

    # Still failing: the next reconcile tries again (one attempt per reconcile).
    _reconcile(world)
    assert len(telegram.opens(telegram.refused)) == 2
    assert telegram.sent == []

    telegram.down = False
    _reconcile(world)
    assert len(telegram.opens(telegram.sent)) == 1

    # Delivered: later reconciles, a worker restart (in-process memory lost) and the
    # close never send it again.
    _reconcile(world)
    reset_safety_alert_dedup()
    _reconcile(world)
    world.venue.exited = True
    assert _reconcile(world) == "demo_closed_reconciled"
    assert len(telegram.opens(telegram.sent)) == 1, telegram.sent
    assert len(telegram.closes(telegram.sent)) == 1, telegram.sent


def test_open_page_delivered_the_first_time_is_never_sent_again(monkeypatch, telegram):
    telegram.down = False
    world = open_world(monkeypatch)
    _drain()
    assert len(telegram.opens(telegram.sent)) == 1
    reset_safety_alert_dedup()  # a restart: only the durable record remembers the send
    _reconcile(world)
    world.venue.exited = True
    assert _reconcile(world) == "demo_closed_reconciled"
    assert len(telegram.opens(telegram.sent)) == 1, telegram.sent
    assert len(telegram.closes(telegram.sent)) == 1, telegram.sent
    assert telegram.refused == []
