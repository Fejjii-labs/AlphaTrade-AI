"""Research -> Day review API: owner-only, tenant-scoped, guest sample and refused writes."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes import research_day_review as routes
from app.core.config import Settings
from app.core.guest_sandbox import GuestSandboxBlockedError, guest_path_blocked
from app.db.base import Base
from app.db.models import Membership, Organization, User
from app.db.research_day_review import ResearchDayReviewRow, ResearchSetupFeedbackRow
from app.db.session import get_session
from app.main import create_app
from app.schemas.common import MembershipRole
from app.schemas.day_review import DayReviewFeedbackWrite
from app.security.passwords import hash_password
from app.security.rate_limit import reset_rate_limiter
from app.security.tenant import TenantContext
from app.services.day_review_sample import SAMPLE_DAY, sample_review
from app.services.day_review_sim import Candle

PASSWORD = "SecurePass123!"
DAY = date(2026, 11, 30)
KEY = "a" * 32
_BASE: dict[str, Any] = {
    "environment": "local",
    "log_json": False,
    "execution_mode": "paper",
    "enable_real_trading": False,
    "database_url": "sqlite+pysqlite:///:memory:",
    "jwt_secret": "day-review-test-secret-with-32-chars!",
    "rate_limit_use_redis": False,
    "access_token_denylist_use_redis": False,
    "provider_mode": "mock",
    "market_data_provider": "mock",
    "alert_delivery_enabled": False,
    "telegram_alerts_enabled": False,
    "worker_enabled": False,
    "market_watcher_enabled": False,
    "guest_demo_enabled": True,
}


def _stored_setup(key: str = KEY) -> dict[str, Any]:
    return {
        "key": key,
        "symbol": "BTCUSDT",
        "timeframe": "30m",
        "direction": "long",
        "family": "nested",
        "stage": "N2",
        "observed_at": "2026-11-30T10:00:00+00:00",
        "state": "BLOCKED_BY_RISK",
        "outcome": "turned_down",
        "reached_final_check": True,
        "skip_reason": "nested_against_4h_trend",
        "gate": "trend_4h",
        "duplicates": 2,
        "plan": {
            "confirmed_at": "2026-11-30T10:00:00+00:00",
            "entry": "100",
            "stop": "98",
            "targets": ["104"],
        },
        "markers": [{"kind": "confirmation", "time": "2026-11-30T09:30:00+00:00", "price": None}],
        "real": None,
        "sim": {
            "status": "closed",
            "reason": None,
            "entry": "100",
            "entry_time": "2026-11-30T10:00:00+00:00",
            "stop": "98",
            "targets": [{"label": "TP1", "price": "101.5", "fraction": "0.15"}],
            "runner_fraction": "0.15",
            "ladder_rule": "first_level",
            "r": -1.0,
            "exit_time": "2026-11-30T10:05:00+00:00",
            "last_price": "97.9",
            "events": [
                {
                    "kind": "entry",
                    "time": "2026-11-30T10:00:00+00:00",
                    "price": "100",
                    "fraction": "1",
                }
            ],
        },
        "fingerprint": "x",
    }


@pytest.fixture
def env() -> Iterator[SimpleNamespace]:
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
    settings = Settings(**_BASE)
    w = SimpleNamespace(factory=factory, org=uuid.uuid4(), other=uuid.uuid4())
    with factory() as session:
        session.add(Organization(id=w.org, name="Bot org"))
        session.add(Organization(id=w.other, name="Other org"))
        for email, org, role in (
            ("owner@test.example", w.org, MembershipRole.OWNER),
            ("trader@test.example", w.org, MembershipRole.TRADER),
            ("other@test.example", w.other, MembershipRole.OWNER),
        ):
            user = User(
                email=email, hashed_password=hash_password(PASSWORD, settings), email_verified=True
            )
            session.add(user)
            session.flush()
            session.add(Membership(user_id=user.id, organization_id=org, role=role))
        session.add(
            ResearchDayReviewRow(
                organization_id=w.org,
                day=DAY,
                computed_at=datetime(2026, 12, 1, 1, tzinfo=UTC),
                final=True,
                sim_version="day-review-sim/v1",
                candle_source="binance_usdm_public",
                setup_count=1,
                ladder={
                    "ladder_families": ["nested"],
                    "tp1_r": "0.75",
                    "nested_targets": "first_level",
                    "breakeven": False,
                    "runner_lookback_bars": 5,
                },
                summary={
                    "setups": 1,
                    "reached_final_check": 1,
                    "traded": 0,
                    "turned_down": 1,
                    "never_confirmed": 0,
                    "all_eligible_simulated": 1,
                    "all_eligible_r": -1.0,
                    "all_eligible_open": 0,
                    "coins": ["BTCUSDT"],
                },
                setups=[_stored_setup()],
                what_if=[],
            )
        )
        session.commit()
    app = create_app(settings=settings)

    def _override_session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app)

    def login(email: str) -> dict[str, str]:
        response = client.post("/auth/login", json={"email": email, "password": PASSWORD})
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['tokens']['access_token']}"}

    def guest() -> dict[str, str]:
        response = client.post("/auth/guest-demo")
        assert response.status_code == 201, response.text
        return {"Authorization": f"Bearer {response.json()['tokens']['access_token']}"}

    w.client, w.login, w.guest = client, login, guest
    try:
        with client:
            yield w
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        reset_rate_limiter()


def test_owner_reads_the_stored_review_with_feedback(env: SimpleNamespace) -> None:
    owner = env.login("owner@test.example")
    response = env.client.get("/research/day-review", params={"day": "2026-11-30"}, headers=owner)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True and body["sample"] is False
    assert body["summary"]["turned_down"] == 1
    # A review stored before the row-cap notice existed reads as complete.
    assert body["summary"]["truncated"] is False and body["summary"]["setup_row_limit"] is None
    assert body["setups"][0]["skip_reason"] == "nested_against_4h_trend"
    assert body["setups"][0]["feedback"] is None
    assert "fingerprint" not in body["setups"][0]

    put = env.client.put(
        f"/research/day-review/feedback/{KEY}",
        json={"day": "2026-11-30", "verdict": "bot_wrong", "note": "  trend was flat  "},
        headers=owner,
    )
    assert put.status_code == 200, put.text
    assert put.json()["verdict"] == "bot_wrong" and put.json()["note"] == "trend was flat"
    again = env.client.put(
        f"/research/day-review/feedback/{KEY}",
        json={"day": "2026-11-30", "verdict": "good_call"},
        headers=owner,
    )
    assert again.status_code == 200
    with env.factory() as session:
        assert session.scalar(select(func.count()).select_from(ResearchSetupFeedbackRow)) == 1
    feedback = env.client.get("/research/day-review", params={"day": "2026-11-30"}, headers=owner)
    assert feedback.json()["setups"][0]["feedback"]["verdict"] == "good_call"
    assert (
        env.client.delete(f"/research/day-review/feedback/{KEY}", headers=owner).status_code == 204
    )
    cleared = env.client.get("/research/day-review", params={"day": "2026-11-30"}, headers=owner)
    assert cleared.json()["setups"][0]["feedback"] is None


def test_a_truncated_day_says_so(env: SimpleNamespace) -> None:
    with env.factory() as session:
        row = session.scalars(select(ResearchDayReviewRow)).one()
        row.summary = {**row.summary, "truncated": True, "setup_row_limit": 4000}
        session.commit()
    owner = env.login("owner@test.example")
    body = env.client.get("/research/day-review", params={"day": "2026-11-30"}, headers=owner)
    summary = body.json()["summary"]
    assert summary["truncated"] is True and summary["setup_row_limit"] == 4000


def test_feedback_needs_a_setup_of_that_day_and_a_short_note(env: SimpleNamespace) -> None:
    owner = env.login("owner@test.example")
    unknown = env.client.put(
        f"/research/day-review/feedback/{'b' * 32}",
        json={"day": "2026-11-30", "verdict": "good_call"},
        headers=owner,
    )
    assert unknown.status_code == 404
    long_note = env.client.put(
        f"/research/day-review/feedback/{KEY}",
        json={"day": "2026-11-30", "verdict": "good_call", "note": "x" * 281},
        headers=owner,
    )
    assert long_note.status_code == 422
    bad_key = env.client.put(
        "/research/day-review/feedback/not-a-key",
        json={"day": "2026-11-30", "verdict": "good_call"},
        headers=owner,
    )
    assert bad_key.status_code == 422


def test_a_day_not_computed_yet_reads_as_unavailable(env: SimpleNamespace) -> None:
    owner = env.login("owner@test.example")
    body = env.client.get(
        "/research/day-review", params={"day": "2026-11-29"}, headers=owner
    ).json()
    assert (body["available"], body["setups"], body["summary"]) == (False, [], None)


def test_owner_only_and_tenant_scoped(env: SimpleNamespace) -> None:
    trader = env.login("trader@test.example")
    for method, path, kwargs in (
        ("GET", "/research/day-review", {"params": {"day": "2026-11-30"}}),
        (
            "PUT",
            f"/research/day-review/feedback/{KEY}",
            {"json": {"day": "2026-11-30", "verdict": "good_call"}},
        ),
        ("DELETE", f"/research/day-review/feedback/{KEY}", {}),
        (
            "GET",
            "/research/day-review/candles",
            {
                "params": {
                    "symbol": "BTCUSDT",
                    "timeframe": "1h",
                    "start": "2026-11-30T00:00:00Z",
                    "end": "2026-12-01T00:00:00Z",
                }
            },
        ),
    ):
        response = env.client.request(method, path, headers=trader, **kwargs)
        assert response.status_code == 403, (method, path, response.text)
    assert env.client.get("/research/day-review").status_code == 401
    other = env.login("other@test.example")
    body = env.client.get(
        "/research/day-review", params={"day": "2026-11-30"}, headers=other
    ).json()
    assert body["available"] is False and body["setups"] == []
    refused = env.client.put(
        f"/research/day-review/feedback/{KEY}",
        json={"day": "2026-11-30", "verdict": "good_call"},
        headers=other,
    )
    assert refused.status_code == 404


def test_candles_read_through_the_reader_and_validate_the_window(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str]] = []

    def reader(_settings: Settings) -> Any:
        def read(symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
            calls.append((symbol, interval))
            return [
                Candle(
                    start,
                    start + timedelta(hours=1),
                    Decimal("1"),
                    Decimal("2"),
                    Decimal("0.5"),
                    Decimal("1.5"),
                )
            ]

        return read

    monkeypatch.setattr(routes, "binance_candle_reader", reader)
    owner = env.login("owner@test.example")
    params = {
        "symbol": "ETHUSDT",
        "timeframe": "1h",
        "start": "2026-11-20T00:00:00Z",
        "end": "2026-11-21T00:00:00Z",
    }
    response = env.client.get("/research/day-review/candles", params=params, headers=owner)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "binance_usdm_public" and body["sample"] is False
    assert body["candles"][0] == {
        "time": int(datetime(2026, 11, 20, tzinfo=UTC).timestamp()),
        "open": 1.0,
        "high": 2.0,
        "low": 0.5,
        "close": 1.5,
    }
    assert calls == [("ETHUSDT", "1h")]
    # A window that runs past "now" ends at the last closed candle, so repeated chart reads
    # ask for the same window (one cached upstream read).
    ends: list[datetime] = []

    def end_reader(_settings: Settings) -> Any:
        def read(symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
            ends.append(end)
            return []

        return read

    monkeypatch.setattr(routes, "binance_candle_reader", end_reader)
    now = datetime.now(UTC)
    live = {
        **params,
        "symbol": "SOLUSDT",
        "timeframe": "4h",
        "start": (now - timedelta(days=5)).isoformat(),
        "end": (now + timedelta(days=1)).isoformat(),
    }
    assert (
        env.client.get("/research/day-review/candles", params=live, headers=owner).status_code
        == 200
    )
    assert len(ends) == 1 and ends[0] <= now
    assert ends[0].timestamp() % (4 * 3600) == 0 and now - ends[0] < timedelta(hours=4, seconds=5)
    too_long = {**params, "timeframe": "15m", "end": "2026-11-30T00:00:00Z"}
    assert (
        env.client.get("/research/day-review/candles", params=too_long, headers=owner).status_code
        == 422
    )
    bad_symbol = {**params, "symbol": "eth/usdt"}
    assert (
        env.client.get("/research/day-review/candles", params=bad_symbol, headers=owner).status_code
        == 422
    )


def test_guest_sees_the_sample_day_and_cannot_write(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network(_settings: Settings) -> Any:
        raise AssertionError("a guest must never read real candles")

    monkeypatch.setattr(routes, "binance_candle_reader", no_network)
    guest = env.guest()
    body = env.client.get(
        "/research/day-review", params={"day": "2026-11-30"}, headers=guest
    ).json()
    assert body["sample"] is True and body["available"] is True
    assert body["day"] == SAMPLE_DAY.isoformat()
    assert body["candle_source"] == "synthetic_sample"
    assert {s["symbol"] for s in body["setups"]} == {"BTCUSDT", "ETHUSDT", "SOLUSDT"}
    assert body["summary"]["setups"] == len(body["setups"])
    # Nothing of the owner's organization reaches a guest.
    assert KEY not in {s["key"] for s in body["setups"]}
    candles = env.client.get(
        "/research/day-review/candles",
        params={
            "symbol": "BTCUSDT",
            "timeframe": "1h",
            "start": "2026-11-30T00:00:00Z",
            "end": "2026-12-01T00:00:00Z",
        },
        headers=guest,
    ).json()
    assert candles["sample"] is True and len(candles["candles"]) == 24
    key = body["setups"][0]["key"]
    for method in ("PUT", "DELETE"):
        response = env.client.request(
            method,
            f"/research/day-review/feedback/{key}",
            json={"day": SAMPLE_DAY.isoformat(), "verdict": "good_call"},
            headers=guest,
        )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "guest_sandbox_blocked"
    with env.factory() as session:
        assert session.scalar(select(func.count()).select_from(ResearchSetupFeedbackRow)) == 0


def test_guest_gate_rules_and_the_route_refuse_by_the_tenant_flag(env: SimpleNamespace) -> None:
    assert not guest_path_blocked("GET", "/research/day-review")
    assert not guest_path_blocked("GET", "/research/day-review/candles")
    assert guest_path_blocked("PUT", f"/research/day-review/feedback/{KEY}")
    assert guest_path_blocked("DELETE", f"/research/day-review/feedback/{KEY}")
    assert guest_path_blocked("GET", "/research-validation/runs")
    tenant = TenantContext(
        user_id=uuid.uuid4(),
        organization_id=env.org,
        email="guest@test.example",
        membership_role=MembershipRole.OWNER,
        is_guest_sandbox=True,
    )
    with env.factory() as session, pytest.raises(GuestSandboxBlockedError):
        routes.put_day_review_feedback(
            DayReviewFeedbackWrite(day=DAY, verdict="good_call"), tenant, session, KEY
        )


def test_sample_is_deterministic_and_synthetic() -> None:
    one, two = sample_review(), sample_review()
    assert one == two
    assert one["candle_source"] == "synthetic_sample"
    outcomes = {s["outcome"] for s in one["setups"]}
    assert outcomes == {"traded", "turned_down", "never_confirmed"}
    assert all(s["sim"] is None for s in one["setups"] if s["outcome"] == "never_confirmed")
    gates = {g["gate"]: g["refused"] for g in one["what_if"]}
    assert all(gates[g] >= 1 for g in gates)


def test_candles_allow_5m_and_1d_and_refuse_other_intervals(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, datetime, datetime]] = []

    def reader(_settings: Settings) -> Any:
        def read(symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
            calls.append((interval, start, end))
            return []

        return read

    monkeypatch.setattr(routes, "binance_candle_reader", reader)
    owner = env.login("owner@test.example")

    def get(timeframe: str, start: str, end: str) -> int:
        params = {"symbol": "BTCUSDT", "timeframe": timeframe, "start": start, "end": end}
        return env.client.get(
            "/research/day-review/candles", params=params, headers=owner
        ).status_code

    # 5m: up to 500 candles (41 h 40 min); one more candle is refused.
    assert get("5m", "2026-11-20T00:00:00Z", "2026-11-21T12:00:00Z") == 200
    assert get("5m", "2026-11-20T00:00:00Z", "2026-11-21T17:40:00Z") == 200
    assert get("5m", "2026-11-20T00:00:00Z", "2026-11-21T17:45:00Z") == 422
    # 1d: up to 500 daily candles, read from the same client.
    assert get("1d", "2025-08-01T00:00:00Z", "2026-11-20T00:00:00Z") == 200
    assert get("1d", "2024-01-01T00:00:00Z", "2026-11-20T00:00:00Z") == 422
    assert [c[0] for c in calls] == ["5m", "5m", "1d"]
    # Anything else (2h, 1w, junk) stays refused at the allowlist.
    for other in ("2h", "1w", "1m", "3d", "1"):
        assert get(other, "2026-11-20T00:00:00Z", "2026-11-21T00:00:00Z") == 422, other
    assert len(calls) == 3


def test_guest_sample_candles_cover_5m_and_1d() -> None:
    from app.services.day_review_sample import sample_candles

    start = datetime(2026, 11, 20, tzinfo=UTC)
    five = sample_candles("BTCUSDT", "5m", start, start + timedelta(hours=2))
    assert len(five) == 24 and five[1].interval_start - five[0].interval_start == timedelta(
        minutes=5
    )
    daily = sample_candles("BTCUSDT", "1d", start, start + timedelta(days=5))
    assert len(daily) == 5 and all(c.interval_start.hour == 0 for c in daily)
    assert daily[0].open == five[0].open  # the day opens where its first 5-minute candle did
    assert sample_candles("BTCUSDT", "2h", start, start + timedelta(days=1)) == []


def test_the_binance_reader_reads_daily_candles_in_one_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import day_review

    asked: list[dict[str, Any]] = []

    class FakeClient:
        def __init__(self, **_kw: Any) -> None:
            pass

        def get_json(self, _path: str, params: dict[str, Any]) -> list[list[Any]]:
            asked.append(params)
            day = 86_400_000
            first = int(params["startTime"])
            return [[first + i * day, "1", "2", "0.5", "1.5"] for i in range(3)]

        def close(self) -> None:
            pass

    import app.market_contracts.adapters.http as http

    monkeypatch.setattr(http, "ReadOnlyHttpGetClient", FakeClient)
    reader = day_review.binance_candle_reader(Settings(**_BASE))
    start = datetime(2026, 11, 1, tzinfo=UTC)
    got = reader("BTCUSDT", "1d", start, start + timedelta(days=3))
    assert [c.interval_start for c in got] == [start + timedelta(days=i) for i in range(3)]
    assert asked[0]["interval"] == "1d" and asked[0]["limit"] <= 500
