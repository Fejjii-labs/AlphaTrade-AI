"""Public self-registration is closed outside local (audit A1-01, A1-04).

Strangers must not be able to create a user + organisation on a deployed environment and then
spend the owner's model keys. Login, the guest demo and existing users keep working.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.errors import ForbiddenError
from app.db.base import Base
from app.db.models import Membership, Organization, User
from app.db.session import get_session
from app.main import create_app
from app.schemas.auth import RegisterRequest
from app.schemas.common import MembershipRole
from app.security.passwords import hash_password
from app.security.rate_limit import reset_rate_limiter
from app.services.auth_service import REGISTRATION_CLOSED_MESSAGE, AuthService

PASSWORD = "SecurePass123!"
OWNER_ORG = uuid.UUID("00000000-0000-0000-0000-0000000ab001")
OWNER_USER = uuid.UUID("00000000-0000-0000-0000-0000000ab011")

_BASE: dict[str, Any] = {
    "environment": "local",
    "log_json": False,
    "execution_mode": "paper",
    "enable_real_trading": False,
    "database_url": "sqlite+pysqlite:///:memory:",
    "jwt_secret": "registration-closed-test-secret-32chars!",
    "rate_limit_use_redis": False,
    "access_token_denylist_use_redis": False,
    "provider_mode": "mock",
    "market_data_provider": "mock",
    "alert_delivery_enabled": False,
    "telegram_alerts_enabled": False,
    "worker_enabled": False,
    "market_watcher_enabled": False,
}

_REGISTER_BODY = {
    "email": "stranger@test.example",
    "password": PASSWORD,
    "organization_name": "Stranger Org",
}


class _Env:
    def __init__(self, factory: sessionmaker[Session], client: TestClient) -> None:
        self.factory = factory
        self.client = client

    def counts(self) -> tuple[int, int]:
        with self.factory() as session:
            orgs = session.scalar(select(func.count()).select_from(Organization)) or 0
            users = session.scalar(select(func.count()).select_from(User)) or 0
        return int(orgs), int(users)


def _make_env(**overrides: Any) -> Iterator[_Env]:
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
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = Settings(**{**_BASE, **overrides})
    with factory() as session:
        session.add(Organization(id=OWNER_ORG, name="Owner Org"))
        session.add(
            User(
                id=OWNER_USER,
                email="owner@test.example",
                hashed_password=hash_password(PASSWORD, settings),
                email_verified=True,
            )
        )
        session.flush()
        session.add(
            Membership(user_id=OWNER_USER, organization_id=OWNER_ORG, role=MembershipRole.OWNER)
        )
        session.commit()
    app = create_app(settings=settings)

    def _override_session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_session
    try:
        with TestClient(app) as client:
            yield _Env(factory, client)
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()
        reset_rate_limiter()


@pytest.fixture
def closed_env() -> Iterator[_Env]:
    yield from _make_env(registration_enabled=False, guest_demo_enabled=True)


@pytest.fixture
def open_env() -> Iterator[_Env]:
    yield from _make_env()


# --- Settings -------------------------------------------------------------------------------


def test_registration_open_by_default_only_in_local() -> None:
    assert Settings(**_BASE).registration_open is True


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_registration_closed_by_default_outside_local(
    environment: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("REGISTRATION_ENABLED", raising=False)
    settings = Settings.model_construct(environment=environment, registration_enabled=None)
    assert settings.registration_open is False


def test_registration_flag_overrides_default() -> None:
    assert Settings(**{**_BASE, "registration_enabled": False}).registration_open is False
    closed = Settings.model_construct(environment="production", registration_enabled=True)
    assert closed.registration_open is True


# --- Closed ---------------------------------------------------------------------------------


def test_register_returns_403_with_fixed_message_when_closed(closed_env: _Env) -> None:
    before = closed_env.counts()
    response = closed_env.client.post("/auth/register", json=_REGISTER_BODY)
    assert response.status_code == 403, response.text
    body = response.json()
    assert REGISTRATION_CLOSED_MESSAGE in str(body)
    # Nothing was created: no organisation, no user.
    assert closed_env.counts() == before


def test_register_closed_refuses_before_validating_payload(closed_env: _Env) -> None:
    """A closed door says "closed", even to an existing email or a weak password."""
    response = closed_env.client.post(
        "/auth/register",
        json={"email": "owner@test.example", "password": PASSWORD, "organization_name": "X"},
    )
    assert response.status_code == 403, response.text


def test_org_creating_service_path_refuses_when_closed(closed_env: _Env) -> None:
    """Defence in depth: the service that creates the organisation refuses on its own."""
    settings = Settings(**{**_BASE, "registration_enabled": False})
    with closed_env.factory() as session:
        service = AuthService(session, settings)
        with pytest.raises(ForbiddenError) as excinfo:
            service.register(RegisterRequest(**_REGISTER_BODY))
        assert excinfo.value.status_code == 403
        assert REGISTRATION_CLOSED_MESSAGE in str(excinfo.value)
        session.rollback()
    assert closed_env.counts() == (1, 1)


def test_registration_status_reports_closed(closed_env: _Env) -> None:
    response = closed_env.client.get("/auth/registration/status")
    assert response.status_code == 200
    assert response.json() == {"enabled": False}


def test_login_still_works_when_closed(closed_env: _Env) -> None:
    response = closed_env.client.post(
        "/auth/login", json={"email": "owner@test.example", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    token = response.json()["tokens"]["access_token"]
    me = closed_env.client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text


def test_guest_demo_still_works_when_closed(closed_env: _Env) -> None:
    response = closed_env.client.post("/auth/guest-demo")
    assert response.status_code == 201, response.text
    assert response.json()["organization"]["is_guest_sandbox"] is True


# --- Open (local / test) --------------------------------------------------------------------


def test_register_works_when_open(open_env: _Env) -> None:
    response = open_env.client.post("/auth/register", json=_REGISTER_BODY)
    assert response.status_code == 201, response.text
    assert response.json()["organization"]["name"] == "Stranger Org"
    assert open_env.counts() == (2, 2)


def test_registration_status_reports_open(open_env: _Env) -> None:
    response = open_env.client.get("/auth/registration/status")
    assert response.status_code == 200
    assert response.json() == {"enabled": True}
