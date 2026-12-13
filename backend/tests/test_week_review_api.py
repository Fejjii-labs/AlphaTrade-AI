"""Research -> Week review API: trade selection, "what if" numbers, cache, notes, guest sample."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes import research_week_review as routes
from app.core.config import Settings
from app.core.guest_sandbox import guest_path_blocked
from app.db.base import Base
from app.db.models import JournalTrade, Membership, Organization, User
from app.db.research_week_review import ResearchWeekNoteRow
from app.db.session import get_session
from app.main import create_app
from app.schemas.common import (
    JournalTradeSource,
    JournalTradeStatus,
    MembershipRole,
    TradeDirection,
)
from app.security.passwords import hash_password
from app.security.rate_limit import reset_rate_limiter
from app.services import week_review
from app.services.day_review_sim import Candle

PASSWORD = "SecurePass123!"
BOT_ORG = uuid.UUID("0d9a3c1e-7b2f-4a58-9c61-3e5f8a7b1c42")
WEEK = "2026-12-07"
MONDAY = datetime(2026, 12, 7, tzinfo=UTC)
_BASE: dict[str, Any] = {
    "environment": "local",
    "log_json": False,
    "execution_mode": "paper",
    "enable_real_trading": False,
    "database_url": "sqlite+pysqlite:///:memory:",
    "jwt_secret": "week-review-test-secret-with-32-chars!",
    "rate_limit_use_redis": False,
    "access_token_denylist_use_redis": False,
    "provider_mode": "mock",
    "market_data_provider": "mock",
    "alert_delivery_enabled": False,
    "telegram_alerts_enabled": False,
    "worker_enabled": False,
    "market_watcher_enabled": False,
    "guest_demo_enabled": True,
    "governed_blofin_demo_organization_id": str(BOT_ORG),
}
STEP = timedelta(minutes=5)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return MONDAY + timedelta(days=day, hours=hour, minutes=minute)


# Scripted 5-minute candles: flat at the base price unless a candle is overridden.
BASE = {"BTCUSDT": Decimal("100"), "ETHUSDT": Decimal("200")}
SCRIPT: dict[str, dict[datetime, tuple[str, str, str, str]]] = {
    "BTCUSDT": {
        at(1, 10, 5): ("100", "100.5", "97.8", "98"),  # the 98 stop is touched
        at(1, 10, 30): ("99", "99.5", "97", "98.5"),  # a deeper dip, 1.5 R against
        at(1, 10, 50): ("99", "103.5", "98.5", "103"),  # TP1 reached, after the exit
    },
    "ETHUSDT": {
        at(2, 11, 0): ("203", "206.5", "202", "205"),  # TP1 (206) reached during the trade
        at(2, 13, 0): ("208", "216", "207", "215"),  # TP2 (212) reached after the exit
    },
}


class Reader:
    """A fake candle reader that records every read."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, datetime, datetime]] = []
        self.fail = False

    def __call__(self, symbol: str, interval: str, start: datetime, end: datetime) -> list[Candle]:
        self.calls.append((symbol, interval, start, end))
        if self.fail:
            raise RuntimeError("binance is down")
        out: list[Candle] = []
        t = start
        while t + STEP <= end:
            base = BASE[symbol]
            o, h, low, c = SCRIPT[symbol].get(
                t, (str(base), str(base + Decimal("0.4")), str(base - Decimal("0.4")), str(base))
            )
            out.append(Candle(t, t + STEP, Decimal(o), Decimal(h), Decimal(low), Decimal(c)))
            t += STEP
        return out


def add_trade(session: Session, w: SimpleNamespace, **over: Any) -> JournalTrade:
    values: dict[str, Any] = {
        "organization_id": w.org,
        "user_id": w.owner_id,
        "source": JournalTradeSource.PAPER_EXECUTION,
        "execution_lifecycle_id": uuid.uuid4(),
        "exchange": "BLOFIN_DEMO",
        "status": JournalTradeStatus.CLOSED,
        "symbol": "BTCUSDT",
        "timeframe": "15m",
        "direction": TradeDirection.LONG,
        "strategy_label": "Nested BTCUSDT long 15m",
        "entry_price": Decimal("100"),
        "entry_time": at(1, 10),
        "planned_stop_price": Decimal("98"),
        "planned_targets": [{"price": "103", "size_fraction": "0.5", "label": "TP1"}],
        "exit_price": Decimal("98"),
        "exit_time": at(1, 10, 12),
        "exit_reason": "stop_loss",
        "net_pnl": Decimal("-10"),
        "planned_risk_amount": Decimal("10"),
    }
    values.update(over)
    trade = JournalTrade(**values)
    session.add(trade)
    session.flush()
    return trade


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    reset_rate_limiter()
    week_review.clear_cache()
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
    other = uuid.uuid4()
    w = SimpleNamespace(factory=factory, org=BOT_ORG, other=other, reader=Reader())
    with factory() as session:
        session.add(Organization(id=BOT_ORG, name="Bot org"))
        session.add(Organization(id=other, name="Other org"))
        for email, org, role in (
            ("owner@test.example", BOT_ORG, MembershipRole.OWNER),
            ("trader@test.example", BOT_ORG, MembershipRole.TRADER),
            ("other@test.example", other, MembershipRole.OWNER),
        ):
            user = User(
                email=email, hashed_password=hash_password(PASSWORD, settings), email_verified=True
            )
            session.add(user)
            session.flush()
            session.add(Membership(user_id=user.id, organization_id=org, role=role))
            if email == "owner@test.example":
                w.owner_id = user.id
        session.commit()
    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    monkeypatch.setattr(routes, "binance_candle_reader", lambda _settings: w.reader)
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
        week_review.clear_cache()


def seed_week(w: SimpleNamespace) -> None:
    with w.factory() as session:
        add_trade(session, w)  # BTC bot loser, stopped
        add_trade(
            session,
            w,
            symbol="ETHUSDT",
            direction=TradeDirection.LONG,
            strategy_label="SFP ETHUSDT long 1h",
            timeframe="1h",
            entry_price=Decimal("200"),
            entry_time=at(2, 10),
            planned_stop_price=Decimal("196"),
            planned_targets=[
                {"price": "206", "size_fraction": "0.5", "label": "TP1"},
                {"price": "212", "size_fraction": "0.5", "label": "TP2"},
            ],
            exit_price=Decimal("208"),
            exit_time=at(2, 12),
            exit_reason="take_profit",
            net_pnl=Decimal("30"),
        )
        # Not in the list: other week, other org, the real-money mirror, an unfilled order,
        # a paper row with no execution lifecycle, a planned trade.
        add_trade(session, w, entry_time=at(-3, 10), exit_time=at(-3, 11))
        add_trade(session, w, organization_id=w.other, user_id=w.owner_id)
        add_trade(
            session, w, source=JournalTradeSource.BLOFIN_LIVE_MANUAL, execution_lifecycle_id=None
        )
        add_trade(session, w, exit_reason="cancelled by exchange")
        add_trade(session, w, execution_lifecycle_id=None)
        add_trade(session, w, status=JournalTradeStatus.PLANNED, entry_price=None, entry_time=None)
        # A hand-placed demo trade: only with the toggle.
        add_trade(
            session,
            w,
            source=JournalTradeSource.MANUAL_DEMO_TEST,
            execution_lifecycle_id=None,
            strategy_label=None,
            entry_time=at(3, 9),
            exit_time=at(3, 9, 12),
        )
        session.commit()


def get_week(w: SimpleNamespace, who: dict[str, str], **params: Any) -> dict[str, Any]:
    response = w.client.get(
        "/research/week-review", params={"week_start": WEEK, **params}, headers=who
    )
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def test_the_week_lists_the_bots_demo_trades_with_what_if_numbers(env: SimpleNamespace) -> None:
    seed_week(env)
    body = get_week(env, env.login("owner@test.example"), week_start="2026-12-10")  # any day
    assert body["available"] is True and body["sample"] is False
    assert (body["week_start"], body["week_end"]) == ("2026-12-07", "2026-12-13")
    assert body["after_exit_candles"] == 48 and body["include_hand"] is False
    btc, eth = body["trades"]  # by entry time; hand trade, other week/org/mirror/etc. are out
    assert (btc["symbol"], btc["kind"], btc["strategy"], btc["status"]) == (
        "BTCUSDT",
        "bot",
        "Nested",
        "closed",
    )
    assert btc["r"] == -1.0
    assert Decimal(btc["net_pnl"]) == Decimal("-10") and Decimal(btc["stop"]) == Decimal("98")
    assert [t["label"] for t in btc["targets"]] == ["TP1"]
    wi = btc["what_if"]
    assert wi["status"] == "ok" and wi["mae_r"] == -1.1  # the exit candle; the 97 dip is later
    assert wi["targets"][0]["reached"] == "after_exit"
    # The worst touch before TP1 is 97 (1.5 R); the stop must sit just beyond: 1.51 R.
    assert wi["wider_stop"]["status"] == "found" and wi["wider_stop"]["stop_r"] == 1.51
    assert (eth["strategy"], eth["r"]) == ("SFP", 3.0)
    ewi = eth["what_if"]
    assert ewi["targets"][0]["reached"] == "during" and ewi["targets"][1]["reached"] == "after_exit"
    assert ewi["ran_further_r"] == 2.0 and ewi["wider_stop"] is None
    summary = body["summary"]
    assert (summary["trades"], summary["wins"], summary["losses"]) == (2, 1, 1)
    assert summary["total_r"] == 2.0
    assert {g["name"] for g in summary["by_strategy"]} == {"Nested", "SFP"}
    assert summary["losers_analysed"] == 1
    # No id of a trade, strategy or organization is part of what the page shows, and the
    # numbers' windows were read once per coin.
    assert sorted(c[0] for c in env.reader.calls) == ["BTCUSDT", "ETHUSDT"]
    assert all(c[1] == "5m" for c in env.reader.calls)


def test_hand_placed_demo_trades_only_with_the_toggle(env: SimpleNamespace) -> None:
    seed_week(env)
    owner = env.login("owner@test.example")
    hand = get_week(env, owner, include_hand=True)
    kinds = [(t["kind"], t["strategy"]) for t in hand["trades"]]
    assert ("hand", "Hand-placed") in kinds and len(kinds) == 3
    assert hand["include_hand"] is True


def test_a_week_is_cached_and_a_failed_candle_read_leaves_the_trade_listed(
    env: SimpleNamespace,
) -> None:
    seed_week(env)
    owner = env.login("owner@test.example")
    get_week(env, owner)
    reads = len(env.reader.calls)
    get_week(env, owner)
    assert len(env.reader.calls) == reads  # served from the cache
    week_review.clear_cache()
    env.reader.fail = True
    body = get_week(env, owner)
    assert len(body["trades"]) == 2
    assert body["trades"][0]["what_if"] == {
        "status": "unavailable",
        "reason": "candles_unavailable",
        "mfe_r": None,
        "mae_r": None,
        "targets": [],
        "after_exit": None,
        "wider_stop": None,
        "ran_further_r": None,
    }
    assert body["summary"]["analysed"] == 0 and body["summary"]["trades"] == 2


def test_an_empty_week_and_another_organization_read_as_nothing(env: SimpleNamespace) -> None:
    owner = env.login("owner@test.example")
    empty = get_week(env, owner)
    assert empty["available"] is True and empty["trades"] == []
    assert empty["summary"]["trades"] == 0 and env.reader.calls == []
    seed_week(env)
    other = get_week(env, env.login("other@test.example"))
    assert other["available"] is False and other["trades"] == [] and other["summary"] is None


def test_owner_only_and_a_signed_out_caller_is_refused(env: SimpleNamespace) -> None:
    trader = env.login("trader@test.example")
    assert env.client.get("/research/week-review", headers=trader).status_code == 403
    put = env.client.put(
        "/research/week-review/note", json={"week_start": WEEK, "text": "x"}, headers=trader
    )
    assert put.status_code == 403
    assert env.client.get("/research/week-review").status_code == 401


def test_the_note_is_saved_per_week_updated_and_never_deleted(env: SimpleNamespace) -> None:
    owner = env.login("owner@test.example")
    assert get_week(env, owner)["note"] == {"text": "", "updated_at": None}
    saved = env.client.put(
        "/research/week-review/note",
        json={"week_start": "2026-12-09", "text": "  Stops were tight on BTC.  "},
        headers=owner,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["text"] == "Stops were tight on BTC."
    again = env.client.put(
        "/research/week-review/note",
        json={"week_start": WEEK, "text": "Wider stop on BTC."},
        headers=owner,
    )
    assert again.status_code == 200
    with env.factory() as session:
        rows = session.scalars(select(ResearchWeekNoteRow)).all()
        assert len(rows) == 1 and rows[0].week_start.isoformat() == WEEK  # snapped to the Monday
        assert rows[0].text == "Wider stop on BTC."
    assert get_week(env, owner)["note"]["text"] == "Wider stop on BTC."
    assert get_week(env, owner, week_start="2026-12-14")["note"]["text"] == ""
    # Another organization never sees it, and clearing keeps the row (no delete route).
    assert get_week(env, env.login("other@test.example"))["note"]["text"] == ""
    cleared = env.client.put(
        "/research/week-review/note", json={"week_start": WEEK, "text": ""}, headers=owner
    )
    assert cleared.status_code == 200
    with env.factory() as session:
        assert session.scalar(select(func.count()).select_from(ResearchWeekNoteRow)) == 1
    assert env.client.delete("/research/week-review/note", headers=owner).status_code == 405
    too_long = env.client.put(
        "/research/week-review/note", json={"week_start": WEEK, "text": "x" * 4001}, headers=owner
    )
    assert too_long.status_code == 422


def test_guest_sandbox_reads_a_sample_week_and_cannot_write(env: SimpleNamespace) -> None:
    guest = env.guest()
    body = env.client.get("/research/week-review", headers=guest).json()
    assert body["sample"] is True and body["available"] is True
    assert body["candle_source"] == "synthetic_sample"
    assert {t["kind"] for t in body["trades"]} == {"bot"}
    assert all(t["what_if"]["status"] == "ok" for t in body["trades"])
    assert body["summary"]["trades"] == len(body["trades"])
    assert body["note"]["text"]
    with_hand = env.client.get(
        "/research/week-review", params={"include_hand": True}, headers=guest
    ).json()
    assert {t["kind"] for t in with_hand["trades"]} == {"bot", "hand"}
    refused = env.client.put(
        "/research/week-review/note", json={"week_start": WEEK, "text": "x"}, headers=guest
    )
    assert refused.status_code == 403
    assert env.reader.calls == []  # a guest never reaches Binance
    assert guest_path_blocked("PUT", "/research/week-review/note") is True
    assert guest_path_blocked("GET", "/research/week-review") is False
    # Chart candles for the sample coins come from the same synthetic source as Day review.
    sample = body["trades"][0]
    candles = env.client.get(
        "/research/day-review/candles",
        params={
            "symbol": sample["symbol"],
            "timeframe": "1h",
            "start": "2026-11-15T00:00:00Z",
            "end": "2026-11-20T00:00:00Z",
        },
        headers=guest,
    ).json()
    assert candles["sample"] is True and candles["candles"]


def test_the_sample_week_is_stable_and_has_a_wider_stop_case() -> None:
    from app.services.week_review_sample import sample_week

    assert sample_week(False) == sample_week(False)
    trades = sample_week(True)["trades"]
    assert any((t["what_if"]["wider_stop"] or {}).get("status") == "found" for t in trades)
    assert any(t["what_if"]["ran_further_r"] for t in trades)
