"""Limits in percent of live demo equity: overview API and unchanged enforcement."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.dependencies import get_session
from app.db.base import Base
from app.db.models import (
    AccountRiskAccountingState,
    BotRiskSettings,
    ExecutionAccount,
    Membership,
    Organization,
    User,
)
from app.main import create_app
from app.schemas.common import MembershipRole
from app.security.passwords import hash_password
from app.services.demo_risk_v2 import demo_v2_claim_refusal
from app.services.risk_policy.equity_stop import evaluate_equity_stop
from app.services.trading_limits_overview import build_trading_limits_overview

ORG = uuid.UUID("00000000-0000-0000-0000-000000000661")
OTHER_ORG = uuid.UUID("00000000-0000-0000-0000-000000000662")
OWNER = uuid.UUID("00000000-0000-0000-0000-000000000663")
ACCOUNT = uuid.UUID("00000000-0000-0000-0000-000000000664")
NOW = datetime(2026, 12, 6, 14, 30, tzinfo=UTC)
TODAY = date(2026, 12, 6)
D = Decimal


def _settings(**update: object) -> Settings:
    base: dict[str, object] = {
        "environment": "local",
        "log_json": False,
        "execution_mode": "paper",
        "enable_real_trading": False,
        "database_url": "sqlite+pysqlite:///:memory:",
        "jwt_secret": "limits-percent-test-secret-key-32chars",
        "rate_limit_use_redis": False,
        "access_token_denylist_use_redis": False,
        "provider_mode": "mock",
        "market_data_provider": "mock",
        "risk_model_v2_enabled": True,
        "governed_blofin_demo_organization_id": str(ORG),
        "governed_blofin_demo_user_id": str(OWNER),
        "governed_blofin_demo_account_id": str(ACCOUNT),
    }
    base.update(update)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.fixture
def world() -> Iterator[tuple[sessionmaker[Session], Settings]]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = _settings()
    with factory() as session:
        session.add(Organization(id=ORG, name="Demo org"))
        session.add(Organization(id=OTHER_ORG, name="Other org"))
        session.add(
            User(
                id=OWNER,
                email="owner-661@test.example",
                hashed_password=hash_password("TestPassword123!", settings),
                timezone="UTC",
            )
        )
        session.flush()
        session.add(Membership(user_id=OWNER, organization_id=ORG, role=MembershipRole.OWNER))
        session.add(ExecutionAccount(id=ACCOUNT, organization_id=ORG, user_id=OWNER, name="demo"))
        session.add(
            BotRiskSettings(
                id=1,
                risk_per_trade_pct=D("1"),
                daily_stop_pct=D("5"),
                leverage=10,
                margin_mode="isolated",
                grade_risk_overrides={},
                grades_gate_entries=False,
            )
        )
        session.commit()
    yield factory, settings
    engine.dispose()


def _ledger(session: Session, **update: object) -> AccountRiskAccountingState:
    values: dict[str, object] = {
        "organization_id": ORG,
        "account_id": ACCOUNT,
        "reserved_notional": D("0"),
        "reserved_daily_loss": D("254.30"),
        "reserved_trade_slots": 0,
        "actual_notional": D("0"),
        "actual_daily_loss": D("1000"),
        "actual_trade_count": 0,
        "symbol_reserved": {},
        "symbol_actual": {},
        "max_notional": D("100000"),
        "max_daily_loss": D("100000"),
        "max_trade_slots": 50,
        "max_symbol_notional": D("100000"),
        "demo_reserved_daily_loss": D("254.30"),
        "demo_equity_baseline": D("126702"),
        "demo_equity_baseline_date": TODAY,
        "demo_equity_last": D("125430"),
        "demo_equity_last_at": NOW - timedelta(minutes=2),
        "demo_loss_utc_date": TODAY,
    }
    values.update(update)
    row = AccountRiskAccountingState(**values)
    session.add(row)
    session.flush()
    return row


def _overview(session: Session, settings: Settings, **kwargs: Any) -> Any:
    return build_trading_limits_overview(
        session, settings, organization_id=kwargs.pop("organization_id", ORG), now=NOW, **kwargs
    )


def test_overview_is_in_percent_of_live_demo_equity(world) -> None:
    factory, settings = world
    with factory() as session:
        _ledger(session)
        view = _overview(session, settings, worker_v2_enabled=True)
    assert view.risk_model == "demo_v2" and view.is_sample is False
    assert view.equity == D("125430") and view.equity_source == "blofin_demo"
    assert view.equity_as_of == NOW - timedelta(minutes=2) and view.equity_stale is False
    assert view.pnl_today == D("-1272") and view.pnl_today_percent == D("-1.00")
    assert view.daily_loss_used == D("1254.30") and view.daily_loss_used_percent == D("1.00")
    assert view.daily_budget_reached is False
    # 1,254.30 used + one 1% trade (1,254.30) fits in 6,271.50.
    assert view.room_for_full_trade is True
    assert view.practice_account_linked is True and view.can_edit_risk is False
    # Values and units: 1% / 5%, written without trailing zeros.
    assert str(view.risk_per_trade_percent) == "1"
    assert str(view.daily_loss_budget_percent) == "5"
    # Risk model v2 runs the demo equity stop at the daily stop percent.
    assert str(view.kill_switch_threshold_percent) == "5"
    assert view.kill_switch_basis == "demo_equity"
    assert str(view.simulator_equity_stop_percent) == "10"
    assert view.limitations == []


def test_overview_never_shows_a_number_it_does_not_have(world) -> None:
    factory, settings = world
    with factory() as session:
        empty = _overview(session, settings, worker_v2_enabled=True)
        assert empty.equity is None and empty.daily_loss_used is None
        assert empty.pnl_today is None and empty.daily_budget_reached is None
        assert str(empty.daily_loss_budget_percent) == "5"
        # Yesterday's baseline and loss stamp are not today's figures; an old reading is stale.
        _ledger(
            session,
            demo_equity_baseline_date=TODAY - timedelta(days=1),
            demo_loss_utc_date=TODAY - timedelta(days=1),
            demo_equity_last_at=NOW - timedelta(hours=2),
        )
        old = _overview(session, settings, worker_v2_enabled=True)
        assert old.pnl_today is None and old.pnl_today_percent is None
        assert old.equity_stale is True
        # Yesterday's reservation is not today's: with no demo trade still open, 0 is used.
        assert old.daily_loss_used == D("0")
        legacy = _overview(session, settings, worker_v2_enabled=False)
        assert legacy.risk_model == "legacy" and legacy.equity is None
        assert legacy.daily_loss_budget_percent is None
        assert str(legacy.kill_switch_threshold_percent) == "10"
        assert legacy.kill_switch_basis == "simulator_books"
        assert legacy.practice_account_linked is True
        other = _overview(session, settings, organization_id=OTHER_ORG, worker_v2_enabled=True)
        assert other.risk_model == "legacy" and other.practice_account_linked is False
        assert other.limitations == ["No practice account is linked to this workspace."]


def test_budget_reached_and_guest_sample(world) -> None:
    factory, settings = world
    with factory() as session:
        _ledger(session, actual_daily_loss=D("6017.20"))
        full = _overview(session, settings, worker_v2_enabled=True)
        assert full.daily_loss_used == D("6271.50") and full.daily_budget_reached is True
        assert full.room_for_full_trade is False
        sample = _overview(session, settings, is_guest_sandbox=True)
    assert sample.is_sample is True and sample.equity_source == "sample"
    assert sample.equity == D("125430.00") and sample.pnl_today_percent == D("-1.00")
    assert sample.daily_loss_used_percent == D("1.00")
    assert (str(sample.risk_per_trade_percent), str(sample.daily_loss_budget_percent)) == ("1", "5")
    assert sample.can_edit_risk is False


def test_no_room_for_a_full_trade_before_the_budget_is_used_up(world) -> None:
    """The warning follows the claim check: used + one trade's risk > budget."""

    factory, settings = world
    with factory() as session:
        # 5,017.21 + 1,254.30 = 6,271.51 > 6,271.50: a full trade would be refused.
        _ledger(session, actual_daily_loss=D("4762.91"))
        near = _overview(session, settings, worker_v2_enabled=True)
    assert near.daily_budget_reached is False and near.room_for_full_trade is False
    # Rounded down: 4.0000079...% of equity reads 4%, never more than is used.
    assert near.daily_loss_used_percent == D("4.00")


def test_limits_api_for_the_demo_owner(world) -> None:
    factory, settings = world
    with factory() as session:
        _ledger(session, demo_equity_last_at=datetime.now(UTC), demo_loss_utc_date=None)
        session.commit()
    settings = settings.model_copy(update={"risk_policy_owner_user_id": str(OWNER)})
    app = create_app(settings)

    def _override_session() -> Iterator[Session]:
        with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app)
    assert client.get("/autonomous/limits").status_code == 401
    login = client.post(
        "/auth/login", json={"email": "owner-661@test.example", "password": "TestPassword123!"}
    )
    headers = {"Authorization": f"Bearer {login.json()['tokens']['access_token']}"}
    body = client.get("/autonomous/limits", headers=headers).json()
    assert body["risk_model"] == "demo_v2" and body["is_sample"] is False
    assert body["risk_per_trade_percent"] == "1" and body["daily_loss_budget_percent"] == "5"
    assert body["kill_switch_threshold_percent"] == "5"
    assert body["simulator_equity_stop_percent"] == "10"
    assert D(body["equity"]) == D("125430")
    # The configured risk owner is the one person offered the risk input.
    assert body["can_edit_risk"] is True and body["practice_account_linked"] is True
    # The worker has not reported its risk model in this test.
    assert len(body["limitations"]) == 1


def _plan(risk: str) -> Any:
    return SimpleNamespace(
        risk_and_exits=SimpleNamespace(
            margin_assumption_version="2", leverage=10, risk_budget=SimpleNamespace(value=D(risk))
        ),
        margin_mode=SimpleNamespace(value="ISOLATED"),
        calculation_inputs=(),
    )


def test_enforcement_is_unchanged_one_percent_risk_and_five_percent_budget(world) -> None:
    factory = world[0]
    equity = D("125430")
    with factory() as session:
        ledger = _ledger(session, actual_daily_loss=D("0"), demo_reserved_daily_loss=D("0"))
        check = demo_v2_claim_refusal
        # Risk per trade: 1% of equity is allowed, a cent more is refused.
        assert check(session, ledger, _plan("1254.30"), equity) is None
        assert check(session, ledger, _plan("1254.31"), equity) == "demo_depth_exceeds_risk_limit"
        # Daily budget: losses + reserved + this trade may reach 5% exactly, not pass it.
        ledger.actual_daily_loss = D("4017.20")
        ledger.demo_reserved_daily_loss = D("1000")
        assert check(session, ledger, _plan("1254.30"), equity) is None
        ledger.actual_daily_loss += D("0.01")
        assert check(session, ledger, _plan("1254.30"), equity) == (
            "insufficient_daily_loss_allocation"
        )


def test_simulator_equity_stop_default_is_ten_percent() -> None:
    settings = _settings()
    assert settings.account_equity_stop_threshold_percent == D("10")

    def verdict(equity: str) -> bool:
        return evaluate_equity_stop(
            threshold_percent=settings.account_equity_stop_threshold_percent,
            grace=timedelta(seconds=900),
            baseline=D("10000"),
            baseline_day=TODAY,
            equity=D(equity),
            now=NOW,
        ).trip

    assert verdict("9000.00") is False
    assert verdict("8999.99") is True


def test_demo_equity_stop_trips_at_the_daily_stop_percent() -> None:
    """Risk model v2 passes ``daily_stop_pct`` (5%) to the demo equity stop."""

    def verdict(equity: str) -> bool:
        return evaluate_equity_stop(
            threshold_percent=D("5"),
            grace=timedelta(seconds=900),
            baseline=D("126702"),
            baseline_day=TODAY,
            equity=D(equity),
            now=NOW,
            trip_at_threshold=True,
        ).trip

    assert verdict("125430") is False
    assert verdict("120366.91") is False
    assert verdict("120366.90") is True
