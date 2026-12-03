"""Settings -> Alerts on/off switches for the server-chat Telegram messages."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.db import models
from app.db.base import Base
from app.schemas.common import TradeDirection
from app.schemas.notifications import NotificationPreferencesUpdate, TelegramMessageSwitches
from app.schemas.telegram_policy import NotificationEventType, TelegramNotificationPolicyV2
from app.services.audit_service import AuditService
from app.services.demo_trade_telegram import (
    queue_demo_trade_closed_telegram,
    queue_demo_trade_opened_telegram,
)
from app.services.notifications.message_switches import telegram_message_switched_on
from app.services.notifications.preferences_service import NotificationPreferencesService
from app.services.paper_exit_monitor import ExitMonitorAlert
from app.services.safety_alerts import TELEGRAM_SAFETY_MANDATORY_CODES, queue_safety_alert

_QUEUE_KEY = "alphatrade_safety_alerts"
_MUTED = TelegramNotificationPolicyV2(
    event_types=(NotificationEventType.RISK,), forming_alerts=False, confirmed_alerts=False
)


@pytest.fixture
def db() -> Iterator[SimpleNamespace]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    w = SimpleNamespace(factory=sessionmaker(bind=engine), org=uuid.uuid4(), user=uuid.uuid4())
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Synthetic org"))
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        session.commit()
    yield w
    engine.dispose()


def _service(session: Session) -> NotificationPreferencesService:
    return NotificationPreferencesService(session, AuditService(session))


def _set(w: SimpleNamespace, payload: NotificationPreferencesUpdate) -> Any:
    with w.factory() as session:
        result = _service(session).update(payload, organization_id=w.org, user_id=w.user)
        session.commit()
    return result


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        telegram_bot_token="123456:simulated-token",
        telegram_chat_id="424242",
        telegram_safety_alert_allowlist=["demo_trade_opened", "demo_trade_closed"],
    )


def _trade(org: uuid.UUID, **overrides: object) -> Any:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "organization_id": org,
        "symbol": "BTCUSDT",
        "timeframe": "15m",
        "direction": TradeDirection.LONG,
        "entry_price": Decimal("100"),
        "exit_price": Decimal("110"),
        "exit_reason": "target_hit",
        "net_pnl": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _queue_both(session: Session, org: uuid.UUID) -> tuple[bool, bool]:
    opened = queue_demo_trade_opened_telegram(
        session, _settings(), _trade(org), strategy="s", stop_price=Decimal("95"), targets=[]
    )
    closed = queue_demo_trade_closed_telegram(
        session, _settings(), _trade(org), strategy="s", stop_price=Decimal("95")
    )
    return opened, closed


def test_switches_default_on_except_the_daily_loss_review(db: SimpleNamespace) -> None:
    with db.factory() as session:
        prefs = _service(session).get(organization_id=db.org, user_id=db.user)
        assert prefs.message_switches == TelegramMessageSwitches()
        assert {k for k, v in prefs.message_switches.model_dump().items() if not v} == {
            "daily_loss_review"
        }
        for code in ("demo_trade_opened", "demo_trade_closed"):
            assert telegram_message_switched_on(session, db.org, code)
        assert _queue_both(session, db.org) == (True, True)
        assert [a.code for _, a in session.info[_QUEUE_KEY]] == [
            "demo_trade_opened",
            "demo_trade_closed",
        ]


def test_switches_are_stored_without_touching_the_setup_alert_policy(
    db: SimpleNamespace,
) -> None:
    _set(db, NotificationPreferencesUpdate(telegram_policy=_MUTED))
    with db.factory() as session:
        before = session.scalars(select(models.UserNotificationPreferences)).one().telegram_policy
    off = TelegramMessageSwitches(trade_opened=False, sfp_setup=False)
    result = _set(db, NotificationPreferencesUpdate(message_switches=off))
    assert result.message_switches == off
    assert result.telegram_policy == _MUTED
    with db.factory() as session:
        stored = session.scalars(select(models.UserNotificationPreferences)).one().telegram_policy
    assert {k: v for k, v in stored.items() if k != "message_switches"} == before
    # Saving the set-up alert policy again keeps the switches.
    result = _set(db, NotificationPreferencesUpdate(telegram_policy=_MUTED))
    assert result.message_switches == off
    # Switching everything back on leaves the policy alone.
    result = _set(db, NotificationPreferencesUpdate(message_switches=TelegramMessageSwitches()))
    assert result.telegram_policy == _MUTED and result.message_switches == TelegramMessageSwitches()


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("trade_opened", "demo_trade_opened"),
        ("trade_closed", "demo_trade_closed"),
        ("trade_updates", "demo_trade_update"),
        ("daily_summary", "demo_daily_summary"),
        ("sfp_setup", "sfp_spotter_setup"),
    ],
)
def test_each_switch_off_suppresses_only_its_message(
    db: SimpleNamespace, field: str, code: str
) -> None:
    _set(
        db,
        NotificationPreferencesUpdate(message_switches=TelegramMessageSwitches(**{field: False})),
    )
    others = {
        "demo_trade_opened",
        "demo_trade_closed",
        "demo_trade_update",
        "demo_daily_summary",
        "sfp_spotter_setup",
    }
    with db.factory() as session:
        assert not telegram_message_switched_on(session, db.org, code)
        assert all(telegram_message_switched_on(session, db.org, c) for c in others - {code})
        # Another organization is not affected.
        assert telegram_message_switched_on(session, uuid.uuid4(), code)


def test_trade_pages_switched_off_are_not_queued(db: SimpleNamespace) -> None:
    _set(
        db,
        NotificationPreferencesUpdate(
            message_switches=TelegramMessageSwitches(trade_opened=False, trade_closed=False)
        ),
    )
    with db.factory() as session:
        assert _queue_both(session, db.org) == (False, False)
        assert session.info.get(_QUEUE_KEY, []) == []


def test_safety_alerts_have_no_switch(db: SimpleNamespace) -> None:
    _set(
        db,
        NotificationPreferencesUpdate(
            message_switches=TelegramMessageSwitches(
                trade_opened=False, trade_closed=False, daily_summary=False, sfp_setup=False
            )
        ),
    )
    with db.factory() as session:
        for code in TELEGRAM_SAFETY_MANDATORY_CODES:
            assert telegram_message_switched_on(session, db.org, code)
        code = sorted(TELEGRAM_SAFETY_MANDATORY_CODES)[0]
        queue_safety_alert(
            session,
            _settings(),
            ExitMonitorAlert(code=code, severity="critical", message="x", fields={}),
        )
        assert [a.code for _, a in session.info[_QUEUE_KEY]] == [code]


def test_delivery_status_exposes_only_a_boolean_for_the_server_chat(db: SimpleNamespace) -> None:
    from app.services.alert_delivery_service import AlertDeliveryService

    with db.factory() as session:
        status = AlertDeliveryService(session, _settings()).get_status(
            organization_id=db.org, user_id=db.user
        )
        assert status.telegram_server_chat_configured is True
        dumped = status.model_dump_json()
        assert "simulated-token" not in dumped and "424242" not in dumped
        for missing in ({"telegram_bot_token": ""}, {"telegram_chat_id": " "}):
            unconfigured = _settings().model_copy(update=missing)
            status = AlertDeliveryService(session, unconfigured).get_status(
                organization_id=db.org, user_id=db.user
            )
            assert status.telegram_server_chat_configured is False


def test_loss_review_switches_weekly_on_daily_off_until_turned_on(db: SimpleNamespace) -> None:
    def on(code: str) -> bool:
        with db.factory() as session:
            return telegram_message_switched_on(session, db.org, code)

    # No preference row yet: the weekly message is on, the daily one is off.
    assert on("loss_review_weekly") and not on("loss_review_daily")
    _set(db, NotificationPreferencesUpdate(message_switches=TelegramMessageSwitches()))
    assert on("loss_review_weekly") and not on("loss_review_daily")
    _set(
        db,
        NotificationPreferencesUpdate(
            message_switches=TelegramMessageSwitches(daily_loss_review=True)
        ),
    )
    assert on("loss_review_weekly") and on("loss_review_daily")
    with db.factory() as session:
        stored = session.scalars(select(models.UserNotificationPreferences)).one().telegram_policy
    assert stored["message_switches"]["daily_loss_review"] is True
    off = TelegramMessageSwitches(weekly_loss_review=False, daily_loss_review=True)
    result = _set(db, NotificationPreferencesUpdate(message_switches=off))
    assert result.message_switches == off
    assert not on("loss_review_weekly") and on("loss_review_daily")
    # Other messages keep their own switches.
    assert on("demo_daily_summary") and on("demo_trade_opened")
    # Back to the defaults stores nothing and restores the defaults.
    _set(db, NotificationPreferencesUpdate(message_switches=TelegramMessageSwitches()))
    assert on("loss_review_weekly") and not on("loss_review_daily")
    with db.factory() as session:
        assert "message_switches" not in (
            session.scalars(select(models.UserNotificationPreferences)).one().telegram_policy or {}
        )
