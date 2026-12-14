"""scripts/fresh_start_purge.py against a disposable PostgreSQL (the test seam).

``purge_transaction`` is the same code path ``--execute`` runs on staging, minus the
host guard. Every test seeds a fresh full schema, runs the real reset, then reads
the result with the code that enforces it.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    AccountRiskAccountingState,
    AccountSafetyEpoch,
    BotRiskSettings,
    DailyRiskState,
    ExecutionAccount,
    Organization,
    Position,
    User,
)
from app.db.risk_policy import RiskPolicyBreakerInterval, RiskPolicyBreakerState
from app.schemas.common import PositionStatus, TradeDirection
from app.services.demo_risk_v2 import demo_v2_claim_refusal
from app.services.risk_policy.equity_stop import evaluate_equity_stop
from tests.support.postgres_persistence import phase7_plan_session_factory, requires_postgres

pytestmark = requires_postgres

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fresh_start_purge.py"
_spec = importlib.util.spec_from_file_location("fresh_start_purge_pg", SCRIPT)
assert _spec and _spec.loader
purge = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = purge  # dataclasses resolve annotations through it
_spec.loader.exec_module(purge)


def _today() -> date:
    return datetime.now(UTC).date()


class World:
    def __init__(self) -> None:
        self.factory: sessionmaker[Session] = phase7_plan_session_factory()
        bind = self.factory.kw["bind"]
        assert isinstance(bind, Engine)
        self.engine = bind
        self.org = uuid4()
        self.user = uuid4()
        self.account = uuid4()
        with self.factory() as session:
            self.add_tenant(session, self.org, self.user, self.account, guest=False)
            session.commit()

    @staticmethod
    def add_tenant(session: Session, org: UUID, user: UUID, account: UUID, *, guest: bool) -> None:
        session.add(Organization(id=org, name=f"org {org}", is_guest_sandbox=guest))
        session.add(User(id=user, email=f"{user}@example.com", hashed_password="x"))
        session.flush()
        session.add(ExecutionAccount(id=account, organization_id=org, user_id=user, name="demo"))
        session.flush()

    def purge(self, **options: Any) -> tuple[Any, list[str]]:
        lines: list[str] = []
        with self.engine.connect() as conn:
            outcome = purge.purge_transaction(
                conn, purge.PurgeOptions(execute=True, **options), out=lines.append
            )
        return outcome, lines

    def dry_run(self) -> tuple[Any, list[str]]:
        lines: list[str] = []
        with self.engine.connect() as conn:
            outcome = purge.purge_transaction(conn, purge.PurgeOptions(), out=lines.append)
        return outcome, lines

    def count(self, table: str) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(text(f'SELECT count(*) FROM "{table}"')).scalar_one())


@pytest.fixture
def world() -> World:
    return World()


def _ledger(world: World, **fields: Any) -> None:
    values: dict[str, Any] = {
        "organization_id": world.org,
        "account_id": world.account,
        "max_notional": Decimal("10000"),
        "max_daily_loss": Decimal("100"),
        "max_trade_slots": 10,
        "max_symbol_notional": Decimal("5000"),
    }
    values.update(fields)
    with world.factory() as session:
        session.add(AccountRiskAccountingState(**values))
        session.add(AccountSafetyEpoch(organization_id=world.org, account_id=world.account))
        session.add(
            BotRiskSettings(
                id=1,
                risk_per_trade_pct=Decimal("2"),
                daily_stop_pct=Decimal("3"),
                leverage=5,
                margin_mode="isolated",
            )
        )
        session.commit()


def _plan(risk: str) -> Any:
    """The fields ``demo_v2_claim_refusal`` reads from a TradePlanRevision."""

    return SimpleNamespace(
        risk_and_exits=SimpleNamespace(
            margin_assumption_version="2",
            leverage=5,
            risk_budget=SimpleNamespace(value=Decimal(risk)),
        ),
        margin_mode=SimpleNamespace(value="ISOLATED"),
        calculation_inputs=[],
    )


def _carried(world: World) -> AccountRiskAccountingState:
    with world.factory() as session:
        row = session.query(AccountRiskAccountingState).one()
        session.expunge(row)
        return row


# ---------------------------------------------------------------- part 1: risk carry-over


def test_same_day_demo_loss_survives_the_purge_and_still_blocks_the_next_trade(
    world: World,
) -> None:
    today = _today()
    _ledger(
        world,
        actual_daily_loss=Decimal("25"),
        demo_loss_utc_date=today,
        reserved_notional=Decimal("400"),
        reserved_daily_loss=Decimal("10"),
        reserved_trade_slots=1,
        demo_reserved_daily_loss=Decimal("10"),
        symbol_reserved={"ETH-USDT": "400"},
        demo_equity_baseline=Decimal("1000"),
        demo_equity_baseline_date=today,
        demo_equity_last=Decimal("975"),
        demo_equity_last_at=datetime.now(UTC),
        actual_trade_count=3,
        trade_slot_business_date=today,
    )
    outcome, lines = world.purge()
    assert outcome.code == 0, lines

    row = _carried(world)
    # Today's realised loss, baseline and slot count are carried; wiped reservations freed.
    assert row.actual_daily_loss == Decimal("25") and row.demo_loss_utc_date == today
    assert row.demo_equity_baseline == Decimal("1000")
    assert row.demo_equity_baseline_date == today
    assert row.actual_trade_count == 3
    assert (row.reserved_notional, row.reserved_daily_loss, row.reserved_trade_slots) == (0, 0, 0)
    assert row.demo_reserved_daily_loss == 0 and row.symbol_reserved == {}
    assert world.count("account_safety_epochs") == 1

    # The enforcing gate reads the carried row: 25 lost + 10 risk > 3% of 1000.
    with world.factory() as session:
        accounting = session.get(AccountRiskAccountingState, row.id)
        assert accounting is not None
        refusal = demo_v2_claim_refusal(session, accounting, _plan("10"), Decimal("1000"))
        assert refusal == "insufficient_daily_loss_allocation"
        # A trade that still fits the remaining allowance is allowed (limited, not frozen).
        assert demo_v2_claim_refusal(session, accounting, _plan("4"), Decimal("1000")) is None

    # The equity stop keeps today's baseline: a 10% drop from it still trips, instead of
    # the purge's "first sight" seeding a new baseline at the lower equity.
    verdict = evaluate_equity_stop(
        threshold_percent=Decimal("10"),
        grace=timedelta(minutes=5),
        baseline=row.demo_equity_baseline,
        baseline_day=row.demo_equity_baseline_date,
        first_sight=row.demo_equity_baseline_date is None,
        trip_at_threshold=True,
        equity=Decimal("900"),
        now=datetime.now(UTC),
    )
    assert verdict.trip is True


def test_without_the_carry_the_same_trade_would_have_been_allowed(world: World) -> None:
    """Control for the test above: a fresh ledger row has the whole allowance."""

    _ledger(world)
    with world.factory() as session:
        accounting = session.query(AccountRiskAccountingState).one()
        assert demo_v2_claim_refusal(session, accounting, _plan("10"), Decimal("1000")) is None


def test_open_position_override_keeps_exposure_charged(world: World) -> None:
    _ledger(
        world,
        actual_notional=Decimal("700"),
        symbol_actual={"BTC-USDT": "700"},
    )
    with world.factory() as session:
        session.add(
            Position(
                organization_id=world.org,
                user_id=world.user,
                symbol="BTC-USDT",
                direction=TradeDirection.LONG,
                size=Decimal("1"),
                entry_price=Decimal("100"),
                leverage=Decimal("1"),
                status=PositionStatus.OPEN,
                opened_at=datetime.now(UTC),
            )
        )
        session.commit()
    refused, _ = world.purge()
    assert refused.code == 2
    outcome, lines = world.purge(allow_open_positions=True)
    assert outcome.code == 0, lines
    assert _carried(world).actual_notional == Decimal("700")
    assert any("exposure charged" in line for line in lines)


def test_no_loss_day_purges_cleanly(world: World) -> None:
    _ledger(world, demo_loss_utc_date=_today())
    with world.factory() as session:
        session.add(
            DailyRiskState(
                organization_id=world.org,
                user_id=world.user,
                day=_today(),
                realized_pnl=Decimal("12.5"),
            )
        )
        session.commit()
    outcome, lines = world.purge()
    assert outcome.code == 0, lines
    assert world.count("daily_risk_states") == 0
    assert world.count("account_risk_accounting_states") == 1


@pytest.mark.parametrize(
    "seed",
    ["daily_loss", "daily_lock", "breaker_tripped", "breaker_drop", "breaker_open_window"],
)
def test_same_day_paper_loss_refuses_unless_the_flag_is_given(world: World, seed: str) -> None:
    today = _today()
    now = datetime.now(UTC)
    with world.factory() as session:
        if seed in {"daily_loss", "daily_lock"}:
            session.add(
                DailyRiskState(
                    organization_id=world.org,
                    user_id=world.user,
                    day=today,
                    realized_pnl=Decimal("-40") if seed == "daily_loss" else Decimal("0"),
                    locked=seed == "daily_lock",
                )
            )
        elif seed == "breaker_open_window":
            session.add(
                RiskPolicyBreakerInterval(
                    organization_id=world.org,
                    account_id=world.account,
                    kind="daily",
                    phase="open",
                    occurred_at=now - timedelta(hours=1),
                )
            )
        else:
            session.add(
                RiskPolicyBreakerState(
                    organization_id=world.org,
                    account_id=world.account,
                    equity_peak=Decimal("10000"),
                    day_start_equity=Decimal("10000"),
                    day_start_on=today,
                    last_equity=Decimal("9500") if seed == "breaker_drop" else Decimal("10000"),
                    equity_stop_tripped_on=today if seed == "breaker_tripped" else None,
                    updated_at=now,
                )
            )
        session.commit()

    _, dry_lines = world.dry_run()
    assert any(line.startswith("same-day risk state not carried:") for line in dry_lines)

    refused, lines = world.purge()
    assert refused.code == 2
    assert any("--allow-same-day-risk-reset" in line for line in lines)
    assert sum(refused.guards["same_day_risk"].values()) == 1
    # Refused means rolled back: the state is still there.
    table = {
        "daily_loss": "daily_risk_states",
        "daily_lock": "daily_risk_states",
        "breaker_open_window": "risk_policy_breaker_intervals",
    }.get(seed, "risk_policy_breaker_states")
    assert world.count(table) == 1

    outcome, lines = world.purge(allow_same_day_risk_reset=True)
    assert outcome.code == 0, lines
    assert purge.SAME_DAY_RESET_BANNER in lines
    assert world.count(table) == 0


def test_a_closed_breaker_window_and_yesterdays_loss_do_not_refuse(world: World) -> None:
    now = datetime.now(UTC)
    with world.factory() as session:
        session.add(
            DailyRiskState(
                organization_id=world.org,
                user_id=world.user,
                day=_today() - timedelta(days=3),
                realized_pnl=Decimal("-40"),
                locked=True,
            )
        )
        for phase, at in (("open", now - timedelta(hours=5)), ("close", now - timedelta(hours=2))):
            session.add(
                RiskPolicyBreakerInterval(
                    organization_id=world.org,
                    account_id=world.account,
                    kind="daily",
                    phase=phase,
                    occurred_at=at,
                )
            )
        session.commit()
    outcome, lines = world.purge()
    assert outcome.code == 0, lines


def test_guest_sandbox_losses_never_block(world: World) -> None:
    org, user, account = uuid4(), uuid4(), uuid4()
    with world.factory() as session:
        World.add_tenant(session, org, user, account, guest=True)
        session.add(
            DailyRiskState(
                organization_id=org, user_id=user, day=_today(), realized_pnl=Decimal("-99")
            )
        )
        session.commit()
    outcome, lines = world.purge()
    assert outcome.code == 0, lines
