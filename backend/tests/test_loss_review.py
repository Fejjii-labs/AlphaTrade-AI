"""Weekly Loss review: storage, one review per trade per period, switches, the Telegram
message, the API read and the agent block. SQLite in memory; candles are fixtures and
nothing touches a network."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes.loss_review import get_loss_review
from app.core.config import Settings
from app.db import models
from app.db.base import Base
from app.db.loss_review import LossReviewRow, LossReviewSummaryRow
from app.interactive_agent.service import _loss_review_block
from app.providers.alert_delivery.base import AlertDeliveryResult
from app.providers.alert_delivery.telegram import TelegramAlertDeliveryProvider
from app.schemas import common
from app.schemas.notifications import NotificationPreferencesUpdate, TelegramMessageSwitches
from app.services import loss_review as lr
from app.services.audit_service import AuditService
from app.services.demo_trade_telegram import strategy_family_name
from app.services.notifications.preferences_service import NotificationPreferencesService
from app.services.safety_alerts import reset_safety_alert_dedup
from tests.test_loss_review_math import ENTRY, H1, H4, four_hourly, hourly
from tests.test_loss_review_report import ID_LIKE

D = Decimal
BOT, HAND = common.JournalTradeSource.PAPER_EXECUTION, common.JournalTradeSource.MANUAL
NOW = ENTRY + timedelta(days=1)  # Saturday 21 Nov 2026
SUNDAY_EVENING = datetime(2026, 11, 22, 18, 30, tzinfo=UTC)
WEEK = date(2026, 11, 16)
FAMILY = strategy_family_name(common.StrategyId.HTF_TREND_PULLBACK)


def _rows(bars: list[Any], step: timedelta) -> list[list[str]]:
    del step
    return [
        [str(int(b.start.timestamp() * 1000)), "0", str(b.high), str(b.low), str(b.close), "1"]
        for b in reversed(bars)  # BloFin returns the newest first
    ]


class Candles:
    """A fake public candle read that records what it was asked for."""

    def __init__(self) -> None:
        one = hourly({150: ("103.00", "98.60")}, count=300)
        four = four_hourly(plant={30: ("102.00", "86.0")})
        self.by_bar = {"1H": _rows(one, H1), "4H": _rows(four, H4)}
        self.calls: list[tuple[str, str, int]] = []

    def __call__(self, symbol: str, bar: str, limit: int) -> Any:
        self.calls.append((symbol, bar, limit))
        return self.by_bar[bar]


@pytest.fixture
def world() -> Iterator[SimpleNamespace]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    w = SimpleNamespace(factory=sessionmaker(bind=engine), org=uuid.uuid4(), user=uuid.uuid4())
    w.account, w.guest_org, w.candles = uuid.uuid4(), uuid.uuid4(), Candles()
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Synthetic demo org"))
        session.add(
            models.Organization(id=w.guest_org, name="Synthetic guest org", is_guest_sandbox=True)
        )
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        strategy = models.UserStrategy(
            organization_id=w.org,
            user_id=w.user,
            name="D-line",
            setup_type=common.StrategyId.HTF_TREND_PULLBACK,
        )
        session.add(strategy)
        session.flush()
        version = models.UserStrategyVersion(strategy_id=strategy.id, version=1, card={})
        version.content_hash = "a" * 64
        session.add(version)
        session.commit()
        w.version = version.id
    yield w
    engine.dispose()


def _tenant(organization_id: uuid.UUID) -> Any:
    return SimpleNamespace(organization_id=organization_id)


def _trade(w: SimpleNamespace, **over: Any) -> models.JournalTrade:
    values: dict[str, Any] = {
        "organization_id": w.org,
        "user_id": w.user,
        "account_id": w.account,
        "source": BOT,
        "status": common.JournalTradeStatus.CLOSED,
        "direction": common.TradeDirection.LONG,
        "symbol": "BTCUSDT",
        "timeframe": "1h",
        "execution_lifecycle_id": uuid.uuid4(),
        "strategy_version_id": w.version,
        "entry_time": ENTRY,
        "entry_price": D("100"),
        "planned_stop_price": D("98"),
        "exit_time": ENTRY + timedelta(hours=5),
        "exit_price": D("98"),
        "exit_reason": "stop_loss",
        "mfe_price": D("101.2"),
        "planned_targets": [{"price": "104", "size_fraction": "1", "label": "TP1"}],
    }
    return models.JournalTrade(**{**values, **over})


def _seed(w: SimpleNamespace) -> SimpleNamespace:
    loser, winner = _trade(w), _trade(w, exit_price=D("103"), exit_reason="take_profit")
    hand = _trade(w, source=HAND, execution_lifecycle_id=None)
    unfilled = _trade(w, exit_reason="cancelled")
    guest = _trade(w, organization_id=w.guest_org, strategy_version_id=None)
    with w.factory() as session:
        session.add_all([loser, winner, hand, unfilled, guest])
        session.commit()
        return SimpleNamespace(loser=loser.id, winner=winner.id, hand=hand.id, guest=guest.id)


def _snapshot(w: SimpleNamespace) -> list[tuple[Any, ...]]:
    with w.factory() as session:
        cols = list(models.JournalTrade.__table__.columns)
        trades = session.scalars(select(models.JournalTrade).order_by(models.JournalTrade.id))
        return [tuple(getattr(t, c.key) for c in cols) for t in trades]


def _review(w: SimpleNamespace, **over: Any) -> int:
    args: dict[str, Any] = {
        "organization_id": w.org,
        "account_id": w.account,
        "fetch_rows": w.candles,
        "now": NOW,
    }
    with w.factory() as session:
        written = lr.review_new_trades(session, **{**args, **over})
        session.commit()
    return written


def _count(w: SimpleNamespace, model: Any) -> int:
    with w.factory() as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def test_reviews_only_bot_losers_and_never_changes_a_trade(world: SimpleNamespace) -> None:
    ids = _seed(world)
    before = _snapshot(world)
    assert _review(world) == 1
    assert _snapshot(world) == before  # read-only: no Journal change
    with world.factory() as session:
        row = session.scalars(select(LossReviewRow)).one()
    assert row.journal_trade_id == ids.loser and row.week_start == WEEK
    assert (row.coin, row.direction, row.timeframe) == ("BTC", "long", "1h")
    assert row.strategy_family == FAMILY and row.outcome == "loss"
    assert (row.net_r, row.best_r, row.reached_half_r) == (D("-1.06"), D("0.60"), True)
    assert (row.trend, row.swing_what_if_positive, row.half_r_what_if_positive) == (
        "with",
        False,
        True,
    )
    assert row.original_stop_what_if_positive is None  # the stop was never moved
    assert row.details["nearest_timeframe"] == "4h"
    assert row.sentence.startswith(f"BTC long ({FAMILY} 1h) lost 1.06R:")
    assert not ID_LIKE.search(row.sentence)
    # Winners, hand trades and unfilled orders cost no candle read; own timeframe is 1h,
    # so the candles read are 1h and 4h once each.
    assert sorted(bar for _s, bar, _n in world.candles.calls) == ["1H", "4H"]
    # The bot demo is the default; a hand trade only when the caller asks for it.
    assert _review(world, sources=(BOT, HAND)) == 1
    assert _count(world, LossReviewRow) == 2


def test_one_review_per_trade_per_period(world: SimpleNamespace) -> None:
    _seed(world)
    assert _review(world) == 1
    calls = len(world.candles.calls)
    assert _review(world) == 0 and _review(world, now=NOW + timedelta(hours=1)) == 0
    assert len(world.candles.calls) == calls  # a reviewed trade is not read again
    assert _count(world, LossReviewRow) == 1
    # The database refuses a second row for the same trade and week.
    with world.factory() as session:
        first = session.scalars(select(LossReviewRow)).one()
        session.add(
            LossReviewRow(
                **{
                    c.key: getattr(first, c.key)
                    for c in LossReviewRow.__table__.columns
                    if c.key not in ("id", "created_at", "updated_at")
                }
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_guest_sandboxes_are_never_reviewed(world: SimpleNamespace) -> None:
    _seed(world)
    assert _review(world, organization_id=world.guest_org, account_id=None) == 0
    assert _count(world, LossReviewRow) == 0 and world.candles.calls == []
    with world.factory() as session:
        response = get_loss_review(_tenant(world.guest_org), session, week_start=WEEK)
    assert not response.available and response.trades == []


def test_a_failed_candle_read_is_retried_and_a_recent_break_even_waits(
    world: SimpleNamespace,
) -> None:
    be = _trade(
        world,
        exit_price=D("100"),
        exit_reason="breakeven_stop",
        exit_time=NOW - timedelta(hours=1),
    )
    exit_time = be.exit_time
    assert exit_time is not None
    with world.factory() as session:
        session.add(be)
        session.commit()

    def broken(*_a: Any) -> Any:
        raise RuntimeError("venue down")

    assert _review(world, fetch_rows=broken) == 0 and _count(world, LossReviewRow) == 0
    assert _review(world, now=exit_time + timedelta(hours=1)) == 0  # waits for forward candles
    assert world.candles.calls == []
    assert _review(world, now=exit_time + timedelta(hours=7)) == 1
    with world.factory() as session:
        row = session.scalars(select(LossReviewRow)).one()
    assert row.outcome == "breakeven"


def test_summary_row_and_agent_block(world: SimpleNamespace) -> None:
    _seed(world)
    assert _review(world) == 1
    with world.factory() as session:
        summary = session.scalars(select(LossReviewSummaryRow)).one()
        assert (summary.period_kind, summary.period_start, summary.reviewed) == ("week", WEEK, 1)
        assert summary.sent_at is None
        assert summary.totals["overall"]["half_r_reached"] == 1
        text = lr.latest_agent_summary(session, organization_id=world.org)
        assert text == summary.agent_text and "1 of 1 reached 0.5R first" in text
        # Only a message about losing trades reads it; other questions get nothing.
        block = _loss_review_block(session, "why did my losers lose?", organization_id=world.org)
        assert block == text
        assert _loss_review_block(session, "what is the weather", organization_id=world.org) == ""
        assert lr.latest_agent_summary(session, organization_id=world.guest_org) == ""


def test_app_read_model(world: SimpleNamespace) -> None:
    _seed(world)
    _review(world)
    with world.factory() as session:
        tenant = _tenant(world.org)
        week = get_loss_review(tenant, session, week_start=date(2026, 11, 18))  # a Wednesday
        other = get_loss_review(tenant, session, week_start=date(2026, 11, 25))
    assert week.available and week.week_start == WEEK and week.week_end == date(2026, 11, 22)
    assert week.headline == "1 of 1 losers reached 0.5R first"
    assert (week.overall.n, week.overall.half_r_reached) == (1, 1)
    assert [(g.name, g.tally.n) for g in week.by_strategy] == [(FAMILY, 1)]
    assert [g.name for g in week.by_timeframe] == ["1h"] and [g.name for g in week.by_coin] == [
        "BTC"
    ]
    assert len(week.trades) == 1 and week.trades[0].best_r == 0.6
    assert "id" not in week.trades[0].model_dump() and not ID_LIKE.search(week.model_dump_json())
    assert other.trades == [] and other.headline == "No losing or break-even bot trades."


# --------------------------------------------------------------------------- #
# Telegram
# --------------------------------------------------------------------------- #


def _settings(w: SimpleNamespace, *codes: str) -> Settings:
    return Settings(
        _env_file=None,
        telegram_bot_token="123456:simulated-token",
        telegram_chat_id="424242",
        telegram_safety_alert_allowlist=list(codes),
        governed_blofin_demo_organization_id=str(w.org),
        governed_blofin_demo_account_id=str(w.account),
    )


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    messages: list[str] = []
    delivered = threading.Event()

    def deliver(_self: Any, payload: Any, **_kwargs: Any) -> AlertDeliveryResult:
        messages.append(str(payload.message))
        delivered.set()
        return AlertDeliveryResult(success=True, channel=common.AlertDeliveryChannel.TELEGRAM)

    monkeypatch.setattr(TelegramAlertDeliveryProvider, "deliver", deliver)
    lr.reset_loss_review_memo()
    reset_safety_alert_dedup()
    messages.clear()
    yield messages
    lr.reset_loss_review_memo()
    reset_safety_alert_dedup()


def _wait(messages: list[str], count: int) -> None:
    for _ in range(100):
        if len(messages) >= count:
            return
        threading.Event().wait(0.05)
    raise AssertionError(f"expected {count} messages, got {len(messages)}")


def _switches(w: SimpleNamespace, **values: bool) -> None:
    with w.factory() as session:
        NotificationPreferencesService(session, AuditService(session)).update(
            NotificationPreferencesUpdate(message_switches=TelegramMessageSwitches(**values)),
            organization_id=w.org,
            user_id=w.user,
        )
        session.commit()


def _summary_rows(w: SimpleNamespace) -> list[tuple[str, date, bool]]:
    with w.factory() as session:
        rows = session.scalars(
            select(LossReviewSummaryRow).order_by(LossReviewSummaryRow.period_kind)
        ).all()
        return [(r.period_kind, r.period_start, r.sent_at is not None) for r in rows]


def test_weekly_message_sunday_evening_once_with_no_ids(
    world: SimpleNamespace, sent: list[str]
) -> None:
    _seed(world)
    _review(world)
    settings = _settings(world, "loss_review_weekly")
    send = lr.send_loss_reviews_if_due
    # Not before Sunday 18:00 UTC, not on another evening.
    assert send(settings, world.factory, now=SUNDAY_EVENING.replace(hour=17)) == 0
    assert send(settings, world.factory, now=SUNDAY_EVENING - timedelta(days=1)) == 0
    assert send(settings, world.factory, now=SUNDAY_EVENING) == 1
    _wait(sent, 1)
    text = sent[0]
    assert text.splitlines()[0] == "\U0001f50d Weekly loss review \u00b7 16 Nov \u2013 22 Nov"
    assert "\u2022 1 of 1 loser was up +0.5R before the stop" in text.splitlines()
    assert "\u2022 BTC long \u00b7 " in text and "\u22121.06R" in text
    assert not ID_LIKE.search(text)
    assert _summary_rows(world) == [("week", WEEK, True)]
    # A repeat, a restart and a second worker do not send it again.
    assert send(settings, world.factory, now=SUNDAY_EVENING + timedelta(minutes=10)) == 0
    lr.reset_loss_review_memo()
    reset_safety_alert_dedup()
    assert send(settings, world.factory, now=SUNDAY_EVENING + timedelta(hours=2)) == 0
    threading.Event().wait(0.2)
    assert len(sent) == 1 and _count(world, LossReviewSummaryRow) == 1


def test_weekly_switch_off_or_not_allowlisted_sends_nothing_but_keeps_the_summary(
    world: SimpleNamespace, sent: list[str]
) -> None:
    _seed(world)
    _review(world)
    off = _settings(world)  # code not in TELEGRAM_SAFETY_ALERT_ALLOWLIST
    assert lr.send_loss_reviews_if_due(off, world.factory, now=SUNDAY_EVENING) == 0
    lr.reset_loss_review_memo()
    _switches(world, weekly_loss_review=False)
    settings = _settings(world, "loss_review_weekly")
    assert lr.send_loss_reviews_if_due(settings, world.factory, now=SUNDAY_EVENING) == 0
    threading.Event().wait(0.2)
    assert sent == [] and _summary_rows(world) == [("week", WEEK, False)]
    # Turning it back on the same evening sends it.
    lr.reset_loss_review_memo()
    _switches(world, weekly_loss_review=True)
    assert lr.send_loss_reviews_if_due(settings, world.factory, now=SUNDAY_EVENING) == 1
    _wait(sent, 1)


def test_daily_message_is_off_by_default_and_skips_a_quiet_day(
    world: SimpleNamespace, sent: list[str]
) -> None:
    _seed(world)
    _review(world)
    settings = _settings(world, "loss_review_daily")
    friday_evening = datetime(2026, 11, 20, 18, 30, tzinfo=UTC)
    assert lr.send_loss_reviews_if_due(settings, world.factory, now=friday_evening) == 0
    threading.Event().wait(0.2)
    assert sent == [] and [r for r in _summary_rows(world) if r[0] == "day"] == []  # off
    _switches(world, daily_loss_review=True)
    lr.reset_loss_review_memo()
    # A day with no losing trade sends nothing.
    assert (
        lr.send_loss_reviews_if_due(settings, world.factory, now=friday_evening - timedelta(days=2))
        == 0
    )
    assert lr.send_loss_reviews_if_due(settings, world.factory, now=friday_evening) == 1
    _wait(sent, 1)
    assert sent[0].splitlines()[0].endswith("Fri 20 Nov 2026") and not ID_LIKE.search(sent[0])
    assert ("day", date(2026, 11, 20), True) in _summary_rows(world)
    assert lr.send_loss_reviews_if_due(settings, world.factory, now=friday_evening) == 0


def test_a_quiet_week_still_sends_and_a_guest_org_never_does(
    world: SimpleNamespace, sent: list[str]
) -> None:
    settings = _settings(world, "loss_review_weekly")
    assert lr.send_loss_reviews_if_due(settings, world.factory, now=SUNDAY_EVENING) == 1
    _wait(sent, 1)
    assert sent[0].endswith("No losing or break-even demo trades this week.")
    lr.reset_loss_review_memo()
    guest = settings.model_copy(
        update={"governed_blofin_demo_organization_id": str(world.guest_org)}
    )
    assert lr.send_loss_reviews_if_due(guest, world.factory, now=SUNDAY_EVENING) == 0
    assert (
        lr.send_loss_reviews_if_due(
            settings.model_copy(update={"governed_blofin_demo_organization_id": "not-a-uuid"}),
            world.factory,
            now=SUNDAY_EVENING,
        )
        == 0
    )
