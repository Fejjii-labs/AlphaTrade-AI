"""Guest demo sandbox: creation, server-side guardrails, isolation, limits and cleanup.

Every guardrail is asserted against real routes and services (docs/guest_demo.md). The UI is
never the control: a guest token is refused by the API whatever the frontend shows.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent_voice import live_socket
from app.agent_voice.config import VoiceLimits, VoiceUnavailableError
from app.agent_voice.live_config import LiveLimits
from app.api.routes import agent_voice
from app.core.config import Settings
from app.core.errors import AuthError
from app.core.exchange_demo_access import ensure_demo_account_organization
from app.core.guest_sandbox import (
    GUEST_ALLOWED_PREFIXES,
    GUEST_DEMO_LIMIT_MESSAGE,
    GUEST_SEED_SOURCE,
    GuestSandboxBlockedError,
    ensure_not_guest_organization,
    guest_path_blocked,
    not_guest_organization,
)
from app.db.base import Base
from app.db.models import (
    Conversation,
    Document,
    JournalTrade,
    Membership,
    Organization,
    OrganizationQuota,
    User,
    UserStrategy,
)
from app.db.session import get_session
from app.main import create_app
from app.providers.qdrant import InMemoryVectorStore
from app.schemas.common import (
    DocumentSourceType,
    JournalTradeSource,
    JournalTradeStatus,
    MembershipRole,
    StrategyId,
    TradeDirection,
    TradeResult,
)
from app.security.passwords import hash_password
from app.security.rate_limit import reset_rate_limiter
from app.security.tokens import GUEST_CLAIM, decode_access_token
from app.services.guest_demo_service import (
    GUEST_EMAIL_DOMAIN,
    SANDBOX_FULL_MESSAGE,
    delete_sandboxes,
)
from app.workers.guest_demo_cleanup import purge_guest_vectors, sweep_expired
from tests.test_agent_live_integration import live_limits as live_limits
from tests.test_agent_realtime_protocol import voice_limits as voice_limits

PASSWORD = "SecurePass123!"
SOFIEN_ORG = uuid.UUID("00000000-0000-0000-0000-00000000aa01")
SOFIEN_USER = uuid.UUID("00000000-0000-0000-0000-00000000aa11")
SECRET_NOTE = "SOFIEN-PRIVATE-NOTE-7f3a"
SECRET_TITLE = "SOFIEN-PRIVATE-PLAYBOOK-7f3a"
SECRET_STRATEGY = "SOFIEN-PRIVATE-STRATEGY-7f3a"

_BASE: dict[str, Any] = {
    "environment": "local",
    "log_json": False,
    "execution_mode": "paper",
    "enable_real_trading": False,
    "database_url": "sqlite+pysqlite:///:memory:",
    "jwt_secret": "guest-demo-test-secret-with-32-chars!",
    "rate_limit_use_redis": False,
    "access_token_denylist_use_redis": False,
    "provider_mode": "mock",
    "market_data_provider": "mock",
    "alert_delivery_enabled": False,
    "telegram_alerts_enabled": False,
    "worker_enabled": False,
    "market_watcher_enabled": False,
    "guest_demo_enabled": True,
    # These tests cover the agent-on behaviour (quota, rate limits, uploads, search isolation).
    # The default, agent off, is covered in test_guest_demo_agent_off.py.
    "guest_demo_agent_enabled": True,
}


class Env:
    """App, session factory and helpers shared by the tests."""

    def __init__(self, settings: Settings, factory: sessionmaker[Session], app: Any) -> None:
        self.settings = settings
        self.factory = factory
        self.app = app
        self.client = TestClient(app)

    def start_guest(self) -> dict[str, Any]:
        response = self.client.post("/auth/guest-demo")
        assert response.status_code == 201, response.text
        return response.json()

    @staticmethod
    def headers(body: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": f"Bearer {body['tokens']['access_token']}"}

    def sofien_headers(self) -> dict[str, str]:
        login = self.client.post(
            "/auth/login", json={"email": "sofien@test.example", "password": PASSWORD}
        )
        assert login.status_code == 200, login.text
        return {"Authorization": f"Bearer {login.json()['tokens']['access_token']}"}


def _make_env(**overrides: Any) -> Iterator[Env]:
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
        session.add(Organization(id=SOFIEN_ORG, name="Sofien Real Org"))
        session.add(
            User(
                id=SOFIEN_USER,
                email="sofien@test.example",
                hashed_password=hash_password(PASSWORD, settings),
                email_verified=True,
            )
        )
        session.flush()
        session.add(
            Membership(user_id=SOFIEN_USER, organization_id=SOFIEN_ORG, role=MembershipRole.OWNER)
        )
        _seed_private_rows(session)
        session.commit()
    app = create_app(settings=settings)

    def _override_session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_session
    env = Env(settings, factory, app)
    try:
        with env.client:
            yield env
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        reset_rate_limiter()


def _seed_private_rows(session: Session) -> None:
    """Rows only Sofien's organization may ever see."""
    now = datetime.now(UTC)
    session.add(
        JournalTrade(
            id=SOFIEN_TRADE_ID,
            organization_id=SOFIEN_ORG,
            user_id=SOFIEN_USER,
            source=JournalTradeSource.BLOFIN_LIVE_MANUAL,
            status=JournalTradeStatus.CLOSED,
            symbol="BTCUSDT",
            exchange="BLOFIN_LIVE",
            timeframe="4h",
            direction=TradeDirection.LONG,
            thesis=SECRET_NOTE,
            notes=SECRET_NOTE,
            entry_price=Decimal("90000"),
            exit_price=Decimal("91000"),
            entry_time=now - timedelta(days=2),
            exit_time=now - timedelta(days=1),
            net_pnl=Decimal("987654.32"),
            result=TradeResult.WIN,
        )
    )
    session.add(
        Document(
            id=uuid.UUID("00000000-0000-0000-0000-00000000dd01"),
            organization_id=SOFIEN_ORG,
            user_id=SOFIEN_USER,
            source_type=DocumentSourceType.GENERAL_NOTE,
            title=SECRET_TITLE,
            source_hash="a" * 64,
        )
    )
    session.add(
        UserStrategy(
            id=uuid.UUID("00000000-0000-0000-0000-00000000ee01"),
            organization_id=SOFIEN_ORG,
            user_id=SOFIEN_USER,
            name=SECRET_STRATEGY,
            setup_type=StrategyId.D_LINE,
            enabled=True,
        )
    )


SOFIEN_TRADE_ID = uuid.UUID("00000000-0000-0000-0000-00000000bb01")


@pytest.fixture
def env() -> Iterator[Env]:
    yield from _make_env()


# --------------------------------------------------------------------------- #
# Flag and creation
# --------------------------------------------------------------------------- #


def test_flag_defaults_off() -> None:
    assert Settings().guest_demo_enabled is False


def test_flag_off_refuses_creation_and_reports_disabled() -> None:
    for e in _make_env(guest_demo_enabled=False):
        assert e.client.get("/auth/guest-demo/status").json()["enabled"] is False
        assert e.client.post("/auth/guest-demo").status_code == 404


def test_creation_builds_flagged_org_user_quota_and_signs_in(env: Env) -> None:
    status = env.client.get("/auth/guest-demo/status").json()
    assert status == {"enabled": True, "ttl_hours": 24, "daily_message_limit": 30}

    body = env.start_guest()
    org = body["organization"]
    assert org["is_guest_sandbox"] is True
    assert body["membership_role"] == "owner"
    expires = datetime.fromisoformat(org["guest_expires_at"])
    delta = expires - datetime.now(UTC)
    assert timedelta(hours=23, minutes=55) < delta <= timedelta(hours=24)
    assert body["user"]["email"].endswith(f"@{GUEST_EMAIL_DOMAIN}")

    me = env.client.get("/auth/me", headers=env.headers(body)).json()
    assert me["organization"]["is_guest_sandbox"] is True

    with env.factory() as session:
        quota = session.scalar(
            select(OrganizationQuota).where(
                OrganizationQuota.organization_id == uuid.UUID(org["id"])
            )
        )
        assert quota is not None
        assert quota.limit_agent_chat == env.settings.guest_demo_daily_message_limit
        assert quota.monthly_token_limit == env.settings.guest_demo_daily_token_cap
        assert quota.limit_market_analyze == 0


def test_guest_token_carries_marker_and_refresh_keeps_it(env: Env) -> None:
    body = env.start_guest()
    payload = decode_access_token(body["tokens"]["access_token"], env.settings)
    assert payload[GUEST_CLAIM] is True
    refresh = env.client.post(
        "/auth/refresh", json={"refresh_token": body["tokens"]["refresh_token"]}
    )
    assert refresh.status_code == 200, refresh.text
    refreshed = decode_access_token(refresh.json()["access_token"], env.settings)
    assert refreshed[GUEST_CLAIM] is True


def test_guest_cannot_sign_in_by_password_and_sofien_token_has_no_marker(env: Env) -> None:
    body = env.start_guest()
    login = env.client.post(
        "/auth/login", json={"email": body["user"]["email"], "password": PASSWORD}
    )
    assert login.status_code == 401
    sofien = env.sofien_headers()["Authorization"].split()[1]
    assert GUEST_CLAIM not in decode_access_token(sofien, env.settings)


def test_token_marker_must_match_the_organization(env: Env) -> None:
    from app.security.tokens import create_access_token

    body = env.start_guest()
    guest_org = uuid.UUID(body["organization"]["id"])
    guest_user = uuid.UUID(body["user"]["id"])
    # A guest-org token without the marker would skip the global gate: it is refused.
    unmarked, _ = create_access_token(
        user_id=guest_user,
        organization_id=guest_org,
        email=body["user"]["email"],
        settings=env.settings,
    )
    response = env.client.get("/auth/me", headers={"Authorization": f"Bearer {unmarked}"})
    assert response.status_code == 401
    # And a marker on a real organization's token is refused too.
    forged, _ = create_access_token(
        user_id=SOFIEN_USER,
        organization_id=SOFIEN_ORG,
        email="sofien@test.example",
        settings=env.settings,
        guest_sandbox=True,
    )
    response = env.client.get("/auth/me", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401


def test_guest_session_reads_its_own_populated_pages(env: Env) -> None:
    headers = env.headers(env.start_guest())
    for path in (
        "/dashboard/summary",
        "/journal/trades",
        "/journal/statistics",
        "/strategies",
        "/risk/settings",
        "/knowledge/documents",
        "/agent/memory",
    ):
        response = env.client.get(path, headers=headers)
        assert response.status_code == 200, (path, response.text)


# --------------------------------------------------------------------------- #
# Guardrail 1, 2 and 6: no exchange, no Telegram, no admin, billing or real-money controls
# --------------------------------------------------------------------------- #

BLOCKED_REQUESTS: list[tuple[str, str]] = [
    # BloFin / exchange (audit M-1 routes first)
    ("GET", "/exchange/diagnostics/summary"),
    ("GET", "/exchange/status"),
    ("GET", "/exchange/instruments"),
    ("GET", "/exchange/balances"),
    ("GET", "/exchange/positions"),
    ("GET", "/exchange/account/position-mode"),
    ("GET", "/exchange/account/leverage-info"),
    ("GET", f"/exchange/orders/BTC-USDT/{uuid.uuid4()}"),
    ("POST", f"/exchange/orders/BTC-USDT/{uuid.uuid4()}/cancel"),
    ("POST", "/exchange/blofin/sync"),
    ("GET", "/exchange/blofin/sync/latest"),
    ("GET", "/exchange/blofin/activity"),
    # Manual demo order preview / dispatch and any execution route
    ("GET", "/execution/manual-demo/instrument"),
    ("POST", "/execution/manual-demo/preview"),
    ("POST", "/execution/manual-demo/confirm"),
    ("GET", "/execution/manual-demo/commands"),
    ("POST", f"/execution/manual-demo/{uuid.uuid4()}/resolve"),
    ("POST", f"/execution/manual-demo/{uuid.uuid4()}/reconcile"),
    ("POST", f"/execution/manual-demo/{uuid.uuid4()}/cancel"),
    ("POST", "/execution/paper"),
    # Read-only live (real-money) journal and the BloFin demo snapshot
    ("GET", "/journal/live-mirror-status"),
    ("GET", "/journal/live-account"),
    ("GET", "/dashboard/demo-account"),
    ("POST", "/dashboard/demo-account/refresh"),
    ("POST", "/journal/trades/replay-excursions"),
    # Telegram
    ("POST", "/telegram-paper/enrollment/start"),
    ("POST", "/alerts/test-telegram"),
    ("POST", "/alerts/deliver-pending"),
    ("POST", f"/alerts/{uuid.uuid4()}/deliver-telegram"),
    # Admin, billing, users, worker, two-factor, audit, usage
    ("GET", "/billing/status"),
    ("POST", "/billing/checkout"),
    ("GET", "/organizations/invitations"),
    ("POST", "/organizations/invitations"),
    ("POST", "/worker/pause"),
    ("GET", "/worker/health"),
    ("GET", "/auth/two-factor"),
    ("POST", "/auth/two-factor/disable"),
    ("GET", "/audit/events"),
    ("GET", "/usage/summary"),
    # Paid or outward-facing surfaces
    ("POST", "/agent/voice/transcribe"),
    ("POST", "/agent/screenshots/analyze"),
    ("GET", "/market/ticker"),
    ("POST", "/tools/execute"),
    ("POST", "/demo/seed"),
    # The autonomous bot is shown read-only
    ("PATCH", "/autonomous/settings"),
    ("POST", "/risk/kill-switch/activate"),
    ("POST", "/risk/kill-switch/deactivate"),
    ("POST", "/strategy-brain/templates/nested"),
]


@pytest.mark.parametrize(("method", "path"), BLOCKED_REQUESTS)
def test_guest_is_refused_server_side(env: Env, method: str, path: str) -> None:
    headers = env.headers(env.start_guest())
    response = env.client.request(method, path, headers=headers, json={})
    assert response.status_code == 403, (method, path, response.status_code, response.text)
    assert response.json()["error"]["code"] == "guest_sandbox_blocked"


def test_blocked_matrix_does_not_hit_any_exchange(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused guest request never constructs a BloFin client."""
    calls: list[str] = []

    import app.providers.exchange.blofin_client as blofin_client

    original = blofin_client.BloFinClient.request

    def spy(self: Any, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        calls.append(path)
        return original(self, method, path, *args, **kwargs)

    monkeypatch.setattr(blofin_client.BloFinClient, "request", spy)
    headers = env.headers(env.start_guest())
    for method, path in BLOCKED_REQUESTS:
        env.client.request(method, path, headers=headers, json={})
    assert calls == []


def test_sofien_is_not_blocked_by_the_guest_gate(env: Env) -> None:
    headers = env.sofien_headers()
    response = env.client.get("/exchange/status", headers=headers)
    assert response.status_code != 403 or (
        response.json()["error"]["code"] != "guest_sandbox_blocked"
    )


def test_the_guest_gate_runs_on_websockets_and_refuses_a_guest_token(env: Env) -> None:
    """The app-wide gate also runs for WebSocket routes (it used to raise a TypeError there,
    which broke every WebSocket). A guest token is refused before the route accepts; an
    ordinary user passes the gate and reaches the route."""
    from starlette.testclient import WebSocketDenialResponse

    origin = {"origin": env.settings.cors_origins[0]}
    with env.client.websocket_connect(
        "/agent/voice/realtime", headers={**origin, **env.sofien_headers()}
    ) as websocket:
        websocket.send_json({"type": "session.start", "access_token": "x", "conversation_id": "x"})
        assert websocket.receive_json()["type"] == "session.error"
    guest = env.headers(env.start_guest())
    with (
        pytest.raises(WebSocketDenialResponse) as refused,
        env.client.websocket_connect("/agent/voice/realtime", headers={**origin, **guest}),
    ):
        pass
    assert refused.value.status_code == 403
    assert refused.value.json()["error"]["code"] == "guest_sandbox_blocked"


def test_the_guest_gate_keeps_the_http_bearer_security_scheme(env: Env) -> None:
    schemes = env.app.openapi()["components"]["securitySchemes"]
    assert schemes["HTTPBearer"] == {"type": "http", "scheme": "bearer"}


@pytest.mark.parametrize("transport", ["live", "realtime"])
@pytest.mark.parametrize("guest", [True, False], ids=["guest", "member"])
def test_voice_websocket_admits_only_members_from_start_message(
    env: Env,
    monkeypatch: pytest.MonkeyPatch,
    live_limits: LiveLimits,
    voice_limits: VoiceLimits,
    transport: str,
    guest: bool,
) -> None:
    if guest:
        body = env.start_guest()
        token = body["tokens"]["access_token"]
        organization_id = uuid.UUID(body["organization"]["id"])
        user_id = uuid.UUID(body["user"]["id"])
    else:
        token = env.sofien_headers()["Authorization"].split()[1]
        organization_id, user_id = SOFIEN_ORG, SOFIEN_USER

    with env.factory.begin() as session:
        if guest:
            quota = session.scalar(
                select(OrganizationQuota).where(
                    OrganizationQuota.organization_id == organization_id
                )
            )
            assert quota is not None
            quota.monthly_token_limit = 1_000_000
        conversation = Conversation(organization_id=organization_id, user_id=user_id)
        session.add(conversation)
        session.flush()
        conversation_id = str(conversation.id)

    # Give either tenant a matching voice budget so configuration cannot decide admission.
    settings = env.settings.model_copy(update={"agent_live_enabled": True})
    route: ModuleType
    limits: LiveLimits | VoiceLimits
    if transport == "live":
        route = live_socket
        limits = live_limits.model_copy(update={"organization_id": str(organization_id)})
        monkeypatch.setattr(route, "load_live_limits", lambda _: limits)
    else:
        route = agent_voice
        limits = voice_limits.model_copy(update={"organization_id": str(organization_id)})
        monkeypatch.setattr(route, "load_limits", lambda _: limits)

    provider_attempts: list[None] = []

    def stop_before_provider(**_: object) -> None:
        provider_attempts.append(None)
        raise VoiceUnavailableError("test_voice_admitted")

    monkeypatch.setattr(route, "get_settings", lambda: settings)
    monkeypatch.setattr(route, "get_session_factory", lambda: env.factory)
    monkeypatch.setattr(route, "AsyncOpenAI", stop_before_provider)

    with env.client.websocket_connect(
        f"/agent/voice/{transport}", headers={"origin": settings.cors_origins[0]}
    ) as websocket:
        websocket.send_json(
            {
                "type": "session.start",
                "access_token": token,
                "conversation_id": conversation_id,
            }
        )
        event = websocket.receive_json()

    assert len(provider_attempts) == (0 if guest else 1)
    assert event == {
        "type": "session.error",
        "reason": "voice_session_unavailable" if guest else "test_voice_admitted",
    }


def test_every_registered_route_has_a_reviewed_guest_decision(env: Env) -> None:
    """New routers are closed to guests until reviewed (allowed prefixes are a frozen list)."""
    from fastapi.routing import APIRoute

    allowed_segments: set[str] = set()
    for route in env.app.routes:
        if not isinstance(route, APIRoute):
            continue
        sample = route.path
        for method in route.methods - {"HEAD", "OPTIONS"}:
            if not guest_path_blocked(method, sample):
                allowed_segments.add("/" + sample.strip("/").split("/")[0])
    assert allowed_segments <= {
        "/auth",
        "/health",
        "/dashboard",
        "/journal",
        "/analytics",
        "/performance",
        "/strategies",
        "/strategy-analytics",
        "/strategy-quality",
        "/strategy-brain",
        "/agent",
        "/chat",
        "/conversations",
        "/knowledge",
        "/risk",
        "/autonomous",
        "/alerts",
        "/notifications",
        "/human-vs-system",
        "/learning-analytics",
        "/validation-priority",
        "/coaching",
        "/lessons",
        "/manual-levels",
        "/positions",
        "/research",
    }
    assert "/exchange" not in allowed_segments
    assert "/execution" not in allowed_segments
    assert "/telegram-paper" not in allowed_segments
    assert "/billing" not in allowed_segments
    assert all(not guest_path_blocked("GET", prefix) for prefix in GUEST_ALLOWED_PREFIXES)


def test_exchange_routers_also_refuse_by_the_tenant_flag(env: Env) -> None:
    """Second layer: even with the gate bypassed, the router dependency refuses a guest."""
    from fastapi.routing import APIRoute

    guarded = ("/exchange", "/execution", "/telegram-paper", "/worker", "/organizations")
    for route in env.app.routes:
        if isinstance(route, APIRoute) and route.path.startswith(guarded):
            names = {getattr(dep.call, "__name__", "") for dep in route.dependant.dependencies}
            assert "forbid_guest_sandbox" in names, route.path


def test_demo_account_organization_refuses_guest_even_when_unpinned(env: Env) -> None:
    """Local/unpinned environments tolerate the shared demo account; a guest never gets it."""
    assert env.settings.governed_blofin_demo_organization_id == ""
    ensure_demo_account_organization(env.settings, uuid.uuid4())  # unpinned local: allowed
    with pytest.raises(GuestSandboxBlockedError):
        ensure_demo_account_organization(env.settings, uuid.uuid4(), is_guest_sandbox=True)


def test_exchange_services_refuse_a_guest_organization(env: Env) -> None:
    from app.security.tenant import TenantContext
    from app.services.blofin_demo_manual_mirror import DEMO_ACCOUNT, BloFinDemoManualMirror
    from app.services.blofin_sync_service import BloFinSyncService
    from app.services.manual_demo_service import ManualDemoService

    body = env.start_guest()
    org = uuid.UUID(body["organization"]["id"])
    user = uuid.UUID(body["user"]["id"])
    with env.factory() as session:
        with pytest.raises(GuestSandboxBlockedError):
            BloFinSyncService(session, env.settings).sync(organization_id=org, user_id=user)
        mirror = BloFinDemoManualMirror(object(), now=datetime.now(UTC), account=DEMO_ACCOUNT)  # type: ignore[arg-type]
        with pytest.raises(GuestSandboxBlockedError):
            mirror.apply(session, organization_id=org, user_id=user, settings=env.settings)
        tenant = TenantContext(
            user_id=user,
            organization_id=org,
            email=body["user"]["email"],
            membership_role=MembershipRole.OWNER,
            is_guest_sandbox=True,
        )
        with pytest.raises(GuestSandboxBlockedError):
            ManualDemoService(session, env.settings)._scope(tenant)
        ensure_not_guest_organization(session, SOFIEN_ORG)  # a real org is not refused


def test_worker_never_scans_a_guest_organization(env: Env) -> None:
    """Even an enabled strategy in a guest org yields no scan target (and Sofien's still does)."""
    from app.workers.watcher_paper_targets import list_watchlist_scan_targets

    body = env.start_guest()
    org = uuid.UUID(body["organization"]["id"])
    user = uuid.UUID(body["user"]["id"])
    with env.factory() as session:
        session.add(
            UserStrategy(
                id=uuid.uuid4(),
                organization_id=org,
                user_id=user,
                name="Guest enabled strategy",
                setup_type=StrategyId.D_LINE,
                enabled=True,
            )
        )
        session.commit()
        from app.db.models import UserStrategy as Strategy

        guest_enabled = session.scalars(
            select(Strategy.id).where(
                Strategy.enabled.is_(True), not_guest_organization(Strategy.organization_id)
            )
        ).all()
        assert all(
            session.get(Strategy, sid).organization_id == SOFIEN_ORG  # type: ignore[union-attr]
            for sid in guest_enabled
        )
        targets = list_watchlist_scan_targets(
            session, symbols=["BTCUSDT"], organization_id=org, limit=10
        )
        assert targets == ()


def test_watcher_organization_selection_excludes_guests(env: Env) -> None:
    """The worker's round-robin query (unpinned) skips a guest org with scan authority."""
    from app.workers.watcher_paper import _has_scan_authority

    body = env.start_guest()
    org = uuid.UUID(body["organization"]["id"])
    user = uuid.UUID(body["user"]["id"])
    with env.factory() as session:
        session.add(
            UserStrategy(
                id=uuid.uuid4(),
                organization_id=org,
                user_id=user,
                name="g",
                setup_type=StrategyId.D_LINE,
                enabled=True,
            )
        )
        session.commit()
        picked = set(
            session.scalars(
                select(Organization.id)
                .where(Organization.is_guest_sandbox.is_(False))
                .where(_has_scan_authority(Organization.id))
            )
        )
        assert org not in picked and SOFIEN_ORG in picked


# --------------------------------------------------------------------------- #
# Guardrail 4: isolation
# --------------------------------------------------------------------------- #


def _journal_trade_for(session: Session, body: dict[str, Any]) -> uuid.UUID:
    trade_id = uuid.uuid4()
    session.add(
        JournalTrade(
            id=trade_id,
            organization_id=uuid.UUID(body["organization"]["id"]),
            user_id=uuid.UUID(body["user"]["id"]),
            source=JournalTradeSource.MANUAL,
            status=JournalTradeStatus.CLOSED,
            symbol="ETHUSDT",
            timeframe="1h",
            direction=TradeDirection.SHORT,
            thesis="GUEST-B-PRIVATE-THESIS",
            net_pnl=Decimal("-12.5"),
            result=TradeResult.LOSS,
        )
    )
    session.commit()
    return trade_id


READ_ROUTES = [
    "/journal/trades",
    "/journal/trades?account=real_money",
    "/journal/entries",
    "/journal/statistics",
    "/journal/statistics/calendar",
    "/journal/statistics?account=real_money",
    "/dashboard/summary",
    "/agent/memory",
    "/agent/trading-profile",
    "/conversations",
    "/knowledge/documents",
    "/knowledge/chunks",
    "/strategies",
    "/risk/settings",
    "/autonomous/settings",
    "/analytics/dashboard",
]


def test_guest_cannot_read_sofiens_organization_data(env: Env) -> None:
    headers = env.headers(env.start_guest())
    for path in READ_ROUTES:
        response = env.client.get(path, headers=headers)
        text = response.text
        assert response.status_code in {200, 404, 422}, (path, response.status_code, text[:200])
        for secret in (SECRET_NOTE, SECRET_TITLE, SECRET_STRATEGY, "987654", str(SOFIEN_TRADE_ID)):
            assert secret not in text, (path, secret)
    for path in (
        f"/journal/trades/{SOFIEN_TRADE_ID}",
        f"/journal/trades/{SOFIEN_TRADE_ID}/attachments",
    ):
        assert env.client.get(path, headers=headers).status_code == 404, path
    patch = env.client.patch(
        f"/journal/trades/{SOFIEN_TRADE_ID}", headers=headers, json={"notes": "x"}
    )
    assert patch.status_code in {403, 404}
    delete = env.client.delete(f"/journal/trades/{SOFIEN_TRADE_ID}", headers=headers)
    assert delete.status_code in {403, 404}
    with env.factory() as session:
        row = session.get(JournalTrade, SOFIEN_TRADE_ID)
        assert row is not None and row.notes == SECRET_NOTE


def test_guest_search_and_agent_never_surface_sofiens_knowledge(env: Env) -> None:
    headers = env.headers(env.start_guest())
    found = env.client.post(
        "/knowledge/search", headers=headers, json={"query": "SOFIEN PRIVATE PLAYBOOK"}
    )
    assert SECRET_TITLE not in found.text
    docs = env.client.get("/knowledge/documents", headers=headers)
    assert SECRET_TITLE not in docs.text


def test_one_guest_cannot_see_another_guest(env: Env) -> None:
    first = env.start_guest()
    second = env.start_guest()
    assert first["organization"]["id"] != second["organization"]["id"]
    with env.factory() as session:
        trade_id = _journal_trade_for(session, second)
    h1 = env.headers(first)
    assert env.client.get(f"/journal/trades/{trade_id}", headers=h1).status_code == 404
    for path in READ_ROUTES:
        assert "GUEST-B-PRIVATE-THESIS" not in env.client.get(path, headers=h1).text, path
    # ...and the owner of the trade does see it.
    seen = env.client.get(f"/journal/trades/{trade_id}", headers=env.headers(second))
    assert seen.status_code == 200


def test_sofien_does_not_see_guest_rows(env: Env) -> None:
    guest = env.start_guest()
    with env.factory() as session:
        _journal_trade_for(session, guest)
    text = env.client.get("/journal/trades", headers=env.sofien_headers()).text
    assert "GUEST-B-PRIVATE-THESIS" not in text


# --------------------------------------------------------------------------- #
# Guardrail 3: AI cost cap, rate limits, upload limits
# --------------------------------------------------------------------------- #


def test_guest_message_quota_blocks_with_the_demo_limit_message(env: Env) -> None:
    from app.schemas.usage import UsageEventCreate
    from app.services.quota_service import QuotaService
    from app.services.usage_service import UsageService

    body = env.start_guest()
    org = uuid.UUID(body["organization"]["id"])
    with env.factory() as session:
        quota = session.scalar(
            select(OrganizationQuota).where(OrganizationQuota.organization_id == org)
        )
        assert quota is not None
        quota.limit_agent_chat = 2
        session.commit()
        usage = UsageService(session)
        for _ in range(2):
            usage.record(
                UsageEventCreate(
                    request_id=str(uuid.uuid4()),
                    organization_id=org,
                    user_id=uuid.UUID(body["user"]["id"]),
                    feature="agent_chat",
                    input_tokens=10,
                    output_tokens=10,
                )
            )
        session.commit()
        result = QuotaService(session).check_feature(org, "agent_chat")
        assert result.hard_blocked is True
        assert result.message == GUEST_DEMO_LIMIT_MESSAGE


def test_guest_token_cap_blocks_with_the_demo_limit_message(env: Env) -> None:
    from app.schemas.usage import UsageEventCreate
    from app.services.quota_service import QuotaService
    from app.services.usage_service import UsageService

    body = env.start_guest()
    org = uuid.UUID(body["organization"]["id"])
    cap = env.settings.guest_demo_daily_token_cap
    with env.factory() as session:
        UsageService(session).record(
            UsageEventCreate(
                request_id=str(uuid.uuid4()),
                organization_id=org,
                user_id=uuid.UUID(body["user"]["id"]),
                feature="agent_chat",
                input_tokens=cap,
                output_tokens=0,
            )
        )
        session.commit()
        result = QuotaService(session).check_feature(org, "agent_chat")
        assert result.hard_blocked is True
        assert result.message == GUEST_DEMO_LIMIT_MESSAGE


def test_real_org_quota_message_is_unchanged(env: Env) -> None:
    from app.services.quota_service import QuotaService

    with env.factory() as session:
        quota = QuotaService(session).get_or_create_quota(SOFIEN_ORG)
        assert quota.plan_id != "guest_demo"


def test_guest_chat_rate_limit_is_per_sandbox(env: Env) -> None:
    from fastapi import Depends

    from app.security.guest import guest_rate_limit
    from app.security.tenant import TenantContext

    dep = guest_rate_limit("t-chat", limit_attr="guest_demo_chat_per_minute", window_seconds=60)
    call = dep.dependency  # type: ignore[attr-defined]
    assert isinstance(dep, type(Depends(lambda: None)))
    settings = Settings(**{**_BASE, "guest_demo_chat_per_minute": 2})

    def tenant(org: uuid.UUID, guest: bool = True) -> TenantContext:
        return TenantContext(
            user_id=uuid.uuid4(),
            organization_id=org,
            email="g@guest-demo.example",
            membership_role=MembershipRole.OWNER,
            is_guest_sandbox=guest,
        )

    a, b = uuid.uuid4(), uuid.uuid4()
    call(tenant(a), settings)
    call(tenant(a), settings)
    from app.core.guest_sandbox import GuestDemoLimitError

    with pytest.raises(GuestDemoLimitError):
        call(tenant(a), settings)
    call(tenant(b), settings)  # another sandbox has its own budget
    for _ in range(5):  # ordinary tenants are never limited by the guest limiter
        call(tenant(a, guest=False), settings)


def test_chat_and_agent_turn_routes_carry_the_guest_rate_limit() -> None:
    from app.security.guest import GUEST_CHAT_RATE_LIMIT
    from app.services.turn_policy import TURN_DEPENDENCIES

    assert GUEST_CHAT_RATE_LIMIT in TURN_DEPENDENCIES


def test_guest_upload_size_and_count_caps() -> None:
    for e in _make_env(guest_demo_upload_max_bytes=2048, guest_demo_upload_max_count=2):
        headers = e.headers(e.start_guest())
        big = e.client.post(
            "/knowledge/ingest",
            headers=headers,
            json={"source_type": "general_note", "title": "big", "text": "x" * 4096},
        )
        assert big.status_code == 429
        assert big.json()["error"]["code"] == "guest_demo_limit_reached"
        ok_statuses = []
        for i in range(3):
            response = e.client.post(
                "/knowledge/ingest",
                headers=headers,
                json={
                    "source_type": "general_note",
                    "title": f"small {i}",
                    "text": f"note {i} body",
                },
            )
            ok_statuses.append(response.status_code)
        assert ok_statuses[:2] == [200, 200] or ok_statuses[:2] == [201, 201], ok_statuses
        assert ok_statuses[2] == 429  # third upload: count cap
        reserved = e.client.post(
            "/knowledge/ingest",
            headers=headers,
            json={
                "source_type": "general_note",
                "title": "sneaky",
                "text": "x",
                "source_uri": f"{GUEST_SEED_SOURCE}://fake",
            },
        )
        assert reserved.status_code == 429


def test_guest_upload_requires_content_length(env: Env) -> None:
    headers = env.headers(env.start_guest())

    def chunks() -> Iterator[bytes]:
        yield b'{"source_type":"general_note","title":"t","text":"x"}'

    response = env.client.post(
        "/knowledge/ingest",
        headers={**headers, "Content-Type": "application/json"},
        content=chunks(),
    )
    assert response.status_code == 429


def test_real_org_uploads_are_not_capped_by_guest_limits(env: Env) -> None:
    response = env.client.post(
        "/knowledge/ingest",
        headers=env.sofien_headers(),
        json={"source_type": "general_note", "title": "real", "text": "x" * 400_000},
    )
    assert response.status_code != 429


def test_knowledge_search_has_a_per_guest_rate_limit() -> None:
    for e in _make_env(guest_demo_search_per_minute=2):
        headers = e.headers(e.start_guest())
        codes = [
            e.client.post("/knowledge/search", headers=headers, json={"query": "risk"}).status_code
            for _ in range(4)
        ]
        assert codes[:2] == [200, 200], codes
        assert codes[2] == 429


# --------------------------------------------------------------------------- #
# Guardrail 5: abuse limits and cleanup
# --------------------------------------------------------------------------- #


def test_creation_is_limited_per_ip_per_hour() -> None:
    for e in _make_env(guest_demo_creations_per_ip_per_hour=2):
        assert e.client.post("/auth/guest-demo").status_code == 201
        assert e.client.post("/auth/guest-demo").status_code == 201
        limited = e.client.post("/auth/guest-demo")
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"


def test_total_live_sandboxes_are_capped_with_a_friendly_message() -> None:
    for e in _make_env(guest_demo_max_live_sandboxes=2):
        e.start_guest()
        e.start_guest()
        full = e.client.post("/auth/guest-demo")
        assert full.status_code == 503
        assert full.json()["error"]["message"] == SANDBOX_FULL_MESSAGE


def test_expired_sandboxes_free_capacity_and_cannot_sign_in() -> None:
    for e in _make_env(guest_demo_max_live_sandboxes=1):
        first = e.start_guest()
        with e.factory() as session:
            org = session.get(Organization, uuid.UUID(first["organization"]["id"]))
            assert org is not None
            org.guest_expires_at = datetime.now(UTC) - timedelta(minutes=1)
            session.commit()
        # An expired sandbox's token is refused before the cleanup job even runs.
        assert e.client.get("/auth/me", headers=e.headers(first)).status_code == 401
        refresh = e.client.post(
            "/auth/refresh", json={"refresh_token": first["tokens"]["refresh_token"]}
        )
        assert refresh.status_code == 401
        # Creating a new sandbox succeeds: the cap counts live sandboxes only.
        second = e.start_guest()
        assert second["organization"]["id"] != first["organization"]["id"]


def _rows_for_org(session: Session, org_id: uuid.UUID) -> int:
    total = 0
    for table in Base.metadata.sorted_tables:
        if "organization_id" in table.c:
            total += int(
                session.scalar(
                    select(func.count()).select_from(table).where(table.c.organization_id == org_id)
                )
                or 0
            )
    return total


class RecordingStore(InMemoryVectorStore):
    def __init__(self) -> None:
        super().__init__()
        self.deleted: list[tuple[uuid.UUID, uuid.UUID | None]] = []

    def delete_document_points(self, collection: str, **kwargs: Any) -> None:
        self.deleted.append((kwargs["document_id"], kwargs["organization_id"]))
        super().delete_document_points(collection, **kwargs)


def test_cleanup_deletes_expired_sandboxes_rows_vectors_and_keeps_everything_else(
    env: Env,
) -> None:
    keep = env.start_guest()  # still live
    gone = env.start_guest()
    gone_org = uuid.UUID(gone["organization"]["id"])
    keep_org = uuid.UUID(keep["organization"]["id"])
    h = env.headers(gone)
    ingested = env.client.post(
        "/knowledge/ingest",
        headers=h,
        json={
            "source_type": "general_note",
            "title": "guest doc",
            "text": "Risk rule: size small.",
        },
    )
    assert ingested.status_code in {200, 201}, ingested.text
    env.client.post(
        "/journal/entries",
        headers=h,
        json={
            "symbol": "BTCUSDT",
            "timeframe": "4h",
            "direction": "long",
            "entry_rationale": "guest entry",
        },
    )
    with env.factory() as session:
        _journal_trade_for(session, gone)
        assert _rows_for_org(session, gone_org) > 5
        doc_ids = list(
            session.scalars(select(Document.id).where(Document.organization_id == gone_org))
        )
        assert doc_ids
        org = session.get(Organization, gone_org)
        assert org is not None
        org.guest_expires_at = datetime.now(UTC) - timedelta(hours=1)
        session.commit()

    store = RecordingStore()
    with env.factory() as session:
        sofien_rows = _rows_for_org(session, SOFIEN_ORG)
        keep_rows = _rows_for_org(session, keep_org)
        report = sweep_expired(session, env.settings, store=store)
        session.commit()
    assert report.organizations_deleted == 1
    assert report.vector_documents_purged >= 1
    assert {doc for doc, _ in store.deleted} >= set(doc_ids)

    with env.factory() as session:
        assert session.get(Organization, gone_org) is None
        assert _rows_for_org(session, gone_org) == 0
        assert (
            session.scalar(
                select(func.count()).select_from(User).where(User.email == gone["user"]["email"])
            )
            == 0
        )
        # Nothing else was touched.
        assert session.get(Organization, SOFIEN_ORG) is not None
        assert _rows_for_org(session, SOFIEN_ORG) == sofien_rows
        assert session.get(Organization, keep_org) is not None
        assert _rows_for_org(session, keep_org) == keep_rows
    assert env.client.get("/auth/me", headers=env.headers(keep)).status_code == 200


def test_cleanup_never_deletes_a_real_organization(env: Env) -> None:
    with env.factory() as session:
        report = delete_sandboxes(session, [SOFIEN_ORG])
        session.commit()
        assert report.organizations_deleted == 0
        assert session.get(Organization, SOFIEN_ORG) is not None
        assert session.get(JournalTrade, SOFIEN_TRADE_ID) is not None


def test_vector_failure_keeps_the_sandbox_for_a_retry(env: Env) -> None:
    gone = env.start_guest()
    gone_org = uuid.UUID(gone["organization"]["id"])
    env.client.post(
        "/knowledge/ingest",
        headers=env.headers(gone),
        json={"source_type": "general_note", "title": "doc", "text": "body text"},
    )
    with env.factory() as session:
        org = session.get(Organization, gone_org)
        assert org is not None
        org.guest_expires_at = datetime.now(UTC) - timedelta(hours=1)
        session.commit()

    class FailingStore(InMemoryVectorStore):
        def delete_document_points(self, collection: str, **kwargs: Any) -> None:
            raise RuntimeError("qdrant down")

    with env.factory() as session:
        with pytest.raises(RuntimeError):
            sweep_expired(session, env.settings, store=FailingStore())
        session.rollback()
    with env.factory() as session:
        assert session.get(Organization, gone_org) is not None  # retried next pass


def test_cleanup_cycle_reports_outcome_and_respects_the_flag(env: Env) -> None:
    from app.workers.guest_demo_cleanup import GuestDemoCleanupCycle

    gone = env.start_guest()
    with env.factory() as session:
        org = session.get(Organization, uuid.UUID(gone["organization"]["id"]))
        assert org is not None
        org.guest_expires_at = datetime.now(UTC) - timedelta(minutes=5)
        session.commit()
    off = Settings(**{**_BASE, "guest_demo_enabled": False})
    assert GuestDemoCleanupCycle(off, session_factory=env.factory)().status == "disabled"
    outcome = GuestDemoCleanupCycle(
        env.settings, session_factory=env.factory, store=InMemoryVectorStore()
    )()
    assert outcome.status == "ok"
    with env.factory() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(Organization)
                .where(Organization.is_guest_sandbox.is_(True))
            )
            == 0
        )


def test_purge_helper_ignores_other_organizations(env: Env) -> None:
    store = RecordingStore()
    with env.factory() as session:
        purged = purge_guest_vectors(session, [uuid.uuid4()], store=store)
    assert purged == 0 and store.deleted == []


def test_expired_check_raises_auth_error_type() -> None:
    from app.services.auth_service import AuthService

    org = Organization(
        id=uuid.uuid4(),
        name="x",
        is_guest_sandbox=True,
        guest_expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    with pytest.raises(AuthError):
        AuthService._ensure_guest_sandbox_live(org)
    org.guest_expires_at = datetime.now(UTC) + timedelta(hours=1)
    AuthService._ensure_guest_sandbox_live(org)
