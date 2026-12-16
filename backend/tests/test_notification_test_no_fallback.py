"""/notifications/test only reaches the caller's own destination (audit A1-06).

It must never fall back to the deployment-wide TELEGRAM_CHAT_ID or the global alert webhook:
any signed-in trader could otherwise push messages into the owner's chat or webhook.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.errors import AppError
from app.db.base import Base
from app.db.models import Membership, Organization, User
from app.db.session import get_session
from app.main import create_app
from app.providers.alert_delivery.base import AlertDeliveryPayload, AlertDeliveryResult
from app.schemas.common import AlertDeliveryChannel, MembershipRole
from app.schemas.notifications import NotificationPreferencesUpdate
from app.security.passwords import hash_password
from app.security.rate_limit import reset_rate_limiter
from app.services.alert_delivery_service import (
    NOTIFICATION_TEST_NO_DESTINATION_MESSAGE,
    AlertDeliveryService,
)
from app.services.audit_service import AuditService
from app.services.notifications.preferences_service import NotificationPreferencesService

ORG_ID = uuid.UUID("00000000-0000-0000-0000-0000000ac001")
USER_ID = uuid.UUID("00000000-0000-0000-0000-0000000ac011")
PASSWORD = "TestPassword123!"
GLOBAL_CHAT = "-100999000111"
USER_CHAT = "424242"

_SETTINGS: dict[str, Any] = {
    "environment": "local",
    "log_json": False,
    "execution_mode": "paper",
    "enable_real_trading": False,
    "database_url": "sqlite+pysqlite:///:memory:",
    "jwt_secret": "notification-test-no-fallback-secret!!",
    "rate_limit_use_redis": False,
    "access_token_denylist_use_redis": False,
    "provider_mode": "mock",
    "alert_delivery_enabled": True,
    "telegram_alerts_enabled": True,
    "telegram_bot_token": "123456:test-bot-token",
    "telegram_chat_id": GLOBAL_CHAT,
    "alert_webhook_enabled": True,
    "alert_webhook_url": "https://hooks.example.invalid/owner",
}


class _RecordingProvider:
    def __init__(self, channel: AlertDeliveryChannel) -> None:
        self.channel = channel
        self.payloads: list[AlertDeliveryPayload] = []

    def is_enabled(self) -> bool:
        return True

    def deliver(self, payload: AlertDeliveryPayload) -> AlertDeliveryResult:
        self.payloads.append(payload)
        return AlertDeliveryResult(success=True, channel=self.channel)


@pytest.fixture
def factory() -> Iterator[sessionmaker[Session]]:
    reset_rate_limiter()
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    settings = Settings(**_SETTINGS)
    with maker() as session:
        session.add(Organization(id=ORG_ID, name="Trader Org"))
        session.add(
            User(
                id=USER_ID,
                email="trader@test.example",
                hashed_password=hash_password(PASSWORD, settings),
                email_verified=True,
            )
        )
        session.flush()
        session.add(Membership(user_id=USER_ID, organization_id=ORG_ID, role=MembershipRole.OWNER))
        session.commit()
    yield maker
    Base.metadata.drop_all(engine)
    engine.dispose()
    reset_rate_limiter()


def _service(
    session: Session,
) -> tuple[AlertDeliveryService, _RecordingProvider, _RecordingProvider]:
    telegram = _RecordingProvider(AlertDeliveryChannel.TELEGRAM)
    webhook = _RecordingProvider(AlertDeliveryChannel.WEBHOOK)
    service = AlertDeliveryService(session, Settings(**_SETTINGS), providers=[telegram, webhook])
    return service, telegram, webhook


def _set_prefs(session: Session, **fields: Any) -> None:
    NotificationPreferencesService(session, AuditService(session)).update(
        NotificationPreferencesUpdate(**fields), organization_id=ORG_ID, user_id=USER_ID
    )
    session.commit()


def test_no_own_destination_is_400_and_nothing_is_sent(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        _set_prefs(session, telegram_enabled=True, webhook_enabled=True)
        service, telegram, webhook = _service(session)
        with pytest.raises(AppError) as excinfo:
            service.send_test_notification(organization_id=ORG_ID, user_id=USER_ID)
    assert excinfo.value.status_code == 400
    assert NOTIFICATION_TEST_NO_DESTINATION_MESSAGE in str(excinfo.value)
    assert telegram.payloads == []
    assert webhook.payloads == []


def test_own_chat_is_used_and_global_destinations_are_not(
    factory: sessionmaker[Session],
) -> None:
    with factory() as session:
        _set_prefs(session, telegram_enabled=True, webhook_enabled=True, telegram_chat_id=USER_CHAT)
        service, telegram, webhook = _service(session)
        result = service.send_test_notification(organization_id=ORG_ID, user_id=USER_ID)
    assert result.paper_only is True
    assert [p.telegram_chat_id for p in telegram.payloads] == [USER_CHAT]
    # The webhook is a deployment-wide destination, never the caller's own.
    assert webhook.payloads == []


def test_api_returns_400_without_own_destination(factory: sessionmaker[Session]) -> None:
    app = create_app(settings=Settings(**_SETTINGS))

    def _override_session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_session
    try:
        with TestClient(app) as client:
            login = client.post(
                "/auth/login", json={"email": "trader@test.example", "password": PASSWORD}
            )
            assert login.status_code == 200, login.text
            headers = {"Authorization": f"Bearer {login.json()['tokens']['access_token']}"}
            response = client.post("/notifications/test", headers=headers)
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 400, response.text
    assert NOTIFICATION_TEST_NO_DESTINATION_MESSAGE in response.text
    assert GLOBAL_CHAT not in response.text
