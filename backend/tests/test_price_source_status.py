"""Bot page "Price source": the worker's report, its switch history, staleness, and the API."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.dependencies import get_session
from app.db.base import Base
from app.db.models import Membership, Organization, User
from app.db.runtime_status import ControlledRuntimeStatusRow
from app.main import create_app
from app.market_contracts.adapters.failover import FailoverVenueState
from app.schemas.common import MembershipRole
from app.security.passwords import hash_password
from app.services.price_source_status import (
    PRICE_SOURCE_COMPONENT,
    SWITCH_SLOTS,
    PriceSourcePublisher,
    load_price_source_rows,
    project_price_source,
    summarize_price_source,
)
from tests.support.postgres_persistence import phase7_plan_session_factory, postgres_available

# The night of 7 Dec 2026: Binance blocked the server from 00:30 to 02:34 UTC.
BAN = datetime(2026, 12, 7, 0, 30, 12, tzinfo=UTC)
BACK = datetime(2026, 12, 7, 2, 34, 5, tzinfo=UTC)
STALE = 300


def _venue(symbol: str, *, backup: bool, reason: str = "", since: datetime | None = None):
    return FailoverVenueState(
        symbol=symbol, on_secondary=backup, reason=reason if backup else "", since=since
    )


# --------------------------------------------------------------------------- summary


def test_all_coins_on_binance_reads_binance() -> None:
    states = [_venue("BTCUSDT", backup=False), _venue("ETHUSDT", backup=False)]
    snapshot = summarize_price_source(states, gate_kind=None, backup_configured=True)
    assert (snapshot.state, snapshot.reason, snapshot.backup_coins) == ("binance", "", ())


def test_all_coins_on_bybit_say_why() -> None:
    states = [
        _venue("BTCUSDT", backup=True, reason="rate_limited"),
        _venue("ETHUSDT", backup=True, reason="rate_limited"),
    ]
    limited = summarize_price_source(states, gate_kind=None, backup_configured=True)
    assert (limited.state, limited.reason) == ("bybit", "rate_limited")
    # A ban that follows the 429 is the current reason.
    banned = summarize_price_source(states, gate_kind="ban", backup_configured=True)
    assert (banned.state, banned.reason) == ("bybit", "banned")


def test_some_coins_on_bybit_list_those_coins() -> None:
    states = [
        _venue("BTCUSDT", backup=True, reason="banned"),
        _venue("ETHUSDT", backup=False),
        _venue("SOLUSDT", backup=True, reason="rate_limited"),
    ]
    snapshot = summarize_price_source(states, gate_kind=None, backup_configured=True)
    assert (snapshot.state, snapshot.reason, snapshot.backup_coins) == (
        "mixed",
        "banned",
        ("BTC", "SOL"),
    )


def test_a_ban_with_no_backup_reads_paused() -> None:
    snapshot = summarize_price_source([], gate_kind="ban", backup_configured=False)
    assert (snapshot.state, snapshot.reason) == ("paused", "banned")
    # With the backup configured the next read switches; until then it is not green Binance.
    waiting = summarize_price_source([], gate_kind="ban", backup_configured=True)
    assert (waiting.state, waiting.reason, waiting.refused) == ("switching", "banned", True)


def test_a_closed_gate_says_why_and_pauses_the_coins_still_on_binance() -> None:
    states = [
        _venue("BTCUSDT", backup=True, reason="rate_limited"),
        _venue("ETHUSDT", backup=False),
    ]
    limited = summarize_price_source(
        states, gate_kind="rate_limit", backup_configured=True, last_status_code=429
    )
    assert (limited.state, limited.reason, limited.refused) == ("mixed", "rate_limited", True)
    # The startup standby closes the gate with no 429 behind it.
    hold = summarize_price_source([], gate_kind="rate_limit", backup_configured=True)
    assert (hold.state, hold.reason) == ("switching", "on_hold")
    short = summarize_price_source(
        [], gate_kind="rate_limit", backup_configured=False, last_status_code=429
    )
    assert (short.state, short.reason, short.recorded) == ("paused", "rate_limited", False)


# --------------------------------------------------------------------------- publisher


def _sqlite_factory() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


class _World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, factory: sessionmaker[Session]) -> None:
        self.factory = factory
        self.gate = SimpleNamespace(closed_kind=None)
        self.states: list[FailoverVenueState] = []
        monkeypatch.setattr(
            "app.market_contracts.adapters.binance_rest_gate.process_binance_rest_gate_state",
            lambda: self.gate,
        )
        monkeypatch.setattr(
            "app.market_contracts.adapters.failover.failover_venue_states",
            lambda: tuple(self.states),
        )

    def publisher(self) -> PriceSourcePublisher:
        settings = SimpleNamespace(
            watcher_paper_worker_id="worker-1",
            perpetual_evidence_secondary_source="bybit_usdt_perpetual",
        )
        return PriceSourcePublisher(settings, self.factory)  # type: ignore[arg-type]

    def ban(self, at: datetime) -> None:
        self.gate.closed_kind = "ban"
        self.states = [
            _venue("BTCUSDT", backup=True, reason="banned", since=at),
            _venue("ETHUSDT", backup=True, reason="banned", since=at + timedelta(seconds=4)),
        ]

    def unban(self) -> None:
        self.gate.closed_kind = None
        self.states = [_venue("BTCUSDT", backup=False), _venue("ETHUSDT", backup=False)]

    def view(self, now: datetime):
        with self.factory() as session:
            rows = load_price_source_rows(session)
        return project_price_source(rows, now=now, stale_after_seconds=STALE)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    factory = _sqlite_factory()
    yield _World(monkeypatch, factory)
    factory.kw["bind"].dispose()


def test_last_night_reads_binance_now_with_the_switch_there_and_back(world: _World) -> None:
    publisher = world.publisher()
    world.unban()
    publisher.observe(now=BAN - timedelta(hours=1))
    world.ban(BAN)
    publisher.observe(now=BAN + timedelta(seconds=15))

    during = world.view(BAN + timedelta(minutes=1))
    assert (during.state, during.reason, during.since) == ("bybit", "banned", BAN)
    assert [(s.from_source, s.to_source, s.reason) for s in during.switches] == [
        ("binance", "bybit", "banned")
    ]

    world.unban()
    publisher.observe(now=BACK)
    after = world.view(BACK + timedelta(minutes=1))
    assert (after.state, after.reason, after.since, after.backup_coins) == (
        "binance",
        None,
        BACK,
        [],
    )
    assert [(s.at, s.from_source, s.to_source, s.reason) for s in after.switches] == [
        (BACK, "bybit", "binance", "recovered"),
        (BAN, "binance", "bybit", "banned"),
    ]


def test_the_report_is_refreshed_once_a_minute_and_goes_unknown_when_old(world: _World) -> None:
    publisher = world.publisher()
    world.unban()
    publisher.observe(now=BAN)
    publisher.observe(now=BAN + timedelta(seconds=30))
    assert world.view(BAN + timedelta(seconds=30)).checked_at == BAN  # not rewritten yet
    publisher.observe(now=BAN + timedelta(seconds=61))
    assert world.view(BAN + timedelta(seconds=61)).checked_at == BAN + timedelta(seconds=61)

    stale = world.view(BAN + timedelta(seconds=61 + STALE + 1))
    assert (stale.state, stale.since, stale.reason) == ("unknown", None, None)
    assert stale.checked_at == BAN + timedelta(seconds=61)


def test_a_missing_report_is_unknown_and_a_future_one_is_not_trusted(world: _World) -> None:
    assert world.view(BAN).state == "unknown"
    world.unban()
    world.publisher().observe(now=BAN + timedelta(hours=1))
    assert world.view(BAN).state == "unknown"  # a clock far behind the report


def test_some_coins_on_bybit_are_named(world: _World) -> None:
    publisher = world.publisher()
    world.unban()
    publisher.observe(now=BAN)
    world.states = [
        _venue("BTCUSDT", backup=True, reason="rate_limited", since=BAN),
        _venue("ETHUSDT", backup=False),
    ]
    publisher.observe(now=BAN + timedelta(seconds=20))
    view = world.view(BAN + timedelta(seconds=30))
    assert (view.state, view.reason, view.backup_coins) == ("mixed", "rate_limited", ["BTC"])
    assert view.switches[0].coins == ["BTC"]


def test_a_restart_keeps_since_and_records_the_return_to_binance(world: _World) -> None:
    world.ban(BAN)
    world.publisher().observe(now=BAN + timedelta(seconds=10))

    world.ban(BAN)  # restarted inside the ban, already back on Bybit
    world.publisher().observe(now=BAN + timedelta(minutes=30))
    same = world.view(BAN + timedelta(minutes=30))
    assert (same.state, same.since, len(same.switches)) == ("bybit", BAN, 0)

    world.unban()  # restarted after the ban: its sources start on Binance
    world.publisher().observe(now=BACK)
    view = world.view(BACK)
    assert view.state == "binance"
    assert [(s.from_source, s.to_source, s.reason) for s in view.switches] == [
        ("bybit", "binance", "restart")
    ]


def test_a_restart_inside_a_ban_shows_switching_and_records_no_pair(world: _World) -> None:
    world.ban(BAN)
    world.publisher().observe(now=BAN + timedelta(seconds=10))

    restarted = world.publisher()
    world.states = []  # restarted inside the ban: no coin has moved to Bybit yet
    restarted.observe(now=BAN + timedelta(minutes=30))
    switching = world.view(BAN + timedelta(minutes=30))
    assert (switching.state, switching.reason, switching.switches) == ("switching", "banned", [])

    world.ban(BAN + timedelta(minutes=30))
    restarted.observe(now=BAN + timedelta(minutes=31))
    back = world.view(BAN + timedelta(minutes=31))
    assert (back.state, back.since, back.switches) == ("bybit", BAN, [])


def test_coins_still_on_a_closed_binance_are_paused_and_many_coins_are_counted(
    world: _World,
) -> None:
    publisher = world.publisher()
    world.unban()
    publisher.observe(now=BAN)
    coins = [f"COIN{index:02d}USDT" for index in range(14)]
    world.gate.closed_kind = "ban"
    world.states = [_venue(symbol, backup=True, reason="banned", since=BAN) for symbol in coins]
    world.states.append(_venue("ETHUSDT", backup=False))
    publisher.observe(now=BAN + timedelta(seconds=20))
    view = world.view(BAN + timedelta(seconds=30))
    assert (view.state, view.reason, view.others_paused) == ("mixed", "banned", True)
    assert view.backup_coin_count == 14 and 0 < len(view.backup_coins) < 14
    assert view.switches[0].coin_count == 14


def test_the_history_keeps_the_last_few_switches_newest_first(world: _World) -> None:
    publisher = world.publisher()
    world.unban()
    publisher.observe(now=BAN)
    for hour in range(1, 8):
        at = BAN + timedelta(hours=hour)
        if hour % 2:
            world.ban(at)
        else:
            world.unban()
        publisher.observe(now=at)
    view = world.view(BAN + timedelta(hours=7))
    assert len(view.switches) == SWITCH_SLOTS
    times = [switch.at for switch in view.switches]
    assert times == sorted(times, reverse=True)
    assert times[0] == BAN + timedelta(hours=7)
    # A new publisher continues the ring instead of overwriting the newest slot.
    world.unban()
    world.publisher().observe(now=BAN + timedelta(hours=8))
    assert world.view(BAN + timedelta(hours=8)).switches[0].to_source == "binance"
    assert world.view(BAN + timedelta(hours=8)).switches[1].at == BAN + timedelta(hours=7)


def test_observe_never_raises_and_writes_nothing_without_a_gate(world: _World) -> None:
    world.gate = None  # type: ignore[assignment]
    world.publisher().observe(now=BAN)
    assert world.view(BAN).state == "unknown"

    broken = PriceSourcePublisher(
        SimpleNamespace(watcher_paper_worker_id="w"),  # type: ignore[arg-type]
        lambda: (_ for _ in ()).throw(RuntimeError("database down")),  # type: ignore[arg-type]
    )
    world.gate = SimpleNamespace(closed_kind=None)
    broken.observe(now=BAN)  # logged, not raised


def test_unknown_values_in_the_rows_are_not_shown() -> None:
    rows = {
        PRICE_SOURCE_COMPONENT: SimpleNamespace(
            heartbeat_at=BAN, activation_state="elsewhere", last_scan_at=BAN
        ),
        "market_source_switch_1": SimpleNamespace(
            heartbeat_at=BAN, market_source="binance", activation_state="moon", lease_epoch=1
        ),
    }
    view = project_price_source(rows, now=BAN, stale_after_seconds=STALE)
    assert (view.state, view.switches) == ("unknown", [])


# --------------------------------------------------------------------------- API

ORG = uuid.UUID("00000000-0000-0000-0000-0000000005c1")
OWNER = uuid.UUID("00000000-0000-0000-0000-0000000005d1")
TRADER = uuid.UUID("00000000-0000-0000-0000-0000000005d2")
EMAILS = {OWNER: "owner-ps@test.example", TRADER: "trader-ps@test.example"}


@pytest.fixture(
    params=[
        "sqlite",
        pytest.param(
            "postgres",
            marks=pytest.mark.skipif(
                not postgres_available(), reason="PostgreSQL fixture database not reachable"
            ),
        ),
    ]
)
def api(request: pytest.FixtureRequest) -> Iterator[tuple[TestClient, sessionmaker[Session]]]:
    factory = _sqlite_factory() if request.param == "sqlite" else phase7_plan_session_factory()
    settings = Settings(
        environment="local",
        log_json=False,
        execution_mode="paper",
        enable_real_trading=False,
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="price-source-status-test-secret-32chars",
        rate_limit_use_redis=False,
        access_token_denylist_use_redis=False,
        provider_mode="mock",
        market_data_provider="mock",
        alert_delivery_enabled=False,
        telegram_alerts_enabled=False,
        worker_enabled=False,
        market_watcher_enabled=False,
        guest_demo_enabled=True,
    )
    with factory() as session:
        session.add(Organization(id=ORG, name="Owner Org"))
        for user_id, email in EMAILS.items():
            session.add(
                User(
                    id=user_id,
                    email=email,
                    hashed_password=hash_password("TestPassword123!", settings),
                    timezone="UTC",
                )
            )
        session.flush()
        session.add(Membership(user_id=OWNER, organization_id=ORG, role=MembershipRole.OWNER))
        session.add(Membership(user_id=TRADER, organization_id=ORG, role=MembershipRole.TRADER))
        session.commit()
    app = create_app(settings)

    def _override_session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_session
    yield TestClient(app), factory
    factory.kw["bind"].dispose()


def _headers(client: TestClient, user: uuid.UUID) -> dict[str, str]:
    login = client.post("/auth/login", json={"email": EMAILS[user], "password": "TestPassword123!"})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['tokens']['access_token']}"}


def _report(factory: sessionmaker[Session], *, checked: datetime) -> None:
    with factory() as session:
        session.add(
            ControlledRuntimeStatusRow(
                component=PRICE_SOURCE_COMPONENT,
                worker_id="worker-1",
                heartbeat_at=checked,
                activation_state="bybit",
                last_scan_at=BAN,
                last_error_code="banned",
                market_source="bybit_usdt_perpetual",
            )
        )
        session.add(
            ControlledRuntimeStatusRow(
                component="market_source_switch_1",
                worker_id="worker-1",
                heartbeat_at=BAN,
                activation_state="bybit",
                market_source="binance",
                last_error_code="banned",
                lease_epoch=1,
            )
        )
        session.commit()


def test_the_owner_sees_the_workers_report(api) -> None:
    client, factory = api
    _report(factory, checked=datetime.now(UTC) - timedelta(seconds=20))
    resp = client.get("/autonomous/price-source", headers=_headers(client, OWNER))
    assert resp.status_code == 200
    body = resp.json()
    assert (body["state"], body["reason"], body["simulation"]) == ("bybit", "banned", False)
    assert datetime.fromisoformat(body["since"]).replace(tzinfo=UTC) == BAN
    assert [(s["from_source"], s["to_source"], s["reason"]) for s in body["switches"]] == [
        ("binance", "bybit", "banned")
    ]


def test_a_stale_report_reads_unknown_but_keeps_the_history(api) -> None:
    client, factory = api
    _report(factory, checked=datetime.now(UTC) - timedelta(hours=2))
    body = client.get("/autonomous/price-source", headers=_headers(client, OWNER)).json()
    assert (body["state"], body["since"], body["reason"]) == ("unknown", None, None)
    assert body["checked_at"] is not None and len(body["switches"]) == 1


def test_no_report_reads_unknown(api) -> None:
    client, _factory = api
    body = client.get("/autonomous/price-source", headers=_headers(client, OWNER)).json()
    assert (body["state"], body["checked_at"], body["switches"]) == ("unknown", None, [])


def test_only_the_owner_may_read_it(api) -> None:
    client, _factory = api
    assert client.get("/autonomous/price-source").status_code == 401
    trader = client.get("/autonomous/price-source", headers=_headers(client, TRADER))
    assert trader.status_code == 403
    assert client.post("/autonomous/price-source", headers=_headers(client, OWNER)).status_code == (
        405
    )


def test_a_guest_sees_a_labelled_sample_never_the_real_report(api) -> None:
    client, factory = api
    _report(factory, checked=datetime.now(UTC) - timedelta(seconds=20))
    start = client.post("/auth/guest-demo")  # the real "Try the demo" sandbox
    assert start.status_code == 201, start.text
    guest = {"Authorization": f"Bearer {start.json()['tokens']['access_token']}"}
    resp = client.get("/autonomous/price-source", headers=guest)
    assert resp.status_code == 200
    body = resp.json()
    assert (body["simulation"], body["state"], body["reason"]) == (True, "binance", None)
    assert [(s["from_source"], s["to_source"], s["reason"]) for s in body["switches"]] == [
        ("bybit", "binance", "recovered"),
        ("binance", "bybit", "banned"),
    ]
    assert body["since"] != BAN.isoformat()
