"""A late first check of a UTC day must not trip the account equity stop.

On 2026-12-05 the demo account's first check came at 00:17 UTC, 2.4 minutes
past the grace window, and armed the kill switch with no loss. The day's
baseline is now carried from the last reading before 00:00 UTC when that
reading is recent. A real drawdown, unreadable equity and a long outage
still arm it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AccountRiskAccountingState, AuditLog
from app.schemas.risk import KillSwitchMutationRequest
from app.services.audit_service import AuditService
from app.services.demo_risk_v2 import enforce_demo_equity_stop
from app.services.risk.kill_switch import KillSwitchService
from app.services.risk_policy.equity_stop import evaluate_equity_stop
from tests.test_account_equity_stop import (
    _active,
    _book,
    _enforce,
    _position,
    _row,
    _settings,
    _sweep,
    _trips,
)
from tests.test_account_equity_stop import world as world

BEFORE = datetime(2026, 12, 4, 23, 49, tzinfo=UTC)
LATE = datetime(2026, 12, 5, 0, 17, 24, tzinfo=UTC)
TODAY = date(2026, 12, 5)
EQUITY = Decimal("125574.62")
FIVE = Decimal("5")


def _accounting(session: Session, org: UUID, account: UUID) -> AccountRiskAccountingState:
    row = AccountRiskAccountingState(
        organization_id=org,
        account_id=account,
        reserved_notional=Decimal("0"),
        reserved_daily_loss=Decimal("0"),
        reserved_trade_slots=0,
        actual_notional=Decimal("0"),
        actual_daily_loss=Decimal("0"),
        actual_trade_count=0,
        symbol_reserved={},
        symbol_actual={},
        max_notional=Decimal("100000"),
        max_daily_loss=Decimal("100000"),
        max_trade_slots=3,
        max_symbol_notional=Decimal("100000"),
        demo_equity_baseline=Decimal("125000"),
        demo_equity_baseline_date=TODAY - timedelta(days=1),
    )
    session.add(row)
    session.flush()
    return row


def _demo(session: Session, row: AccountRiskAccountingState, user: UUID, equity, now) -> bool:
    return enforce_demo_equity_stop(
        session,
        accounting=row,
        user_id=user,
        equity=equity,
        threshold=FIVE,
        now=now,
        settings=_settings(),
    )


def _trip(session: Session, org: UUID) -> AuditLog:
    (trip,) = _trips(session, org)
    return trip


def test_first_check_at_0017_carries_the_2349_reading_and_does_not_trip(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    assert _demo(session, row, user, EQUITY, BEFORE) is False
    assert (row.demo_equity_last, row.demo_equity_last_at) == (EQUITY, BEFORE)

    assert _demo(session, row, user, Decimal("125600.00"), LATE) is False
    assert _active(session, org) is False
    assert _trips(session, org) == []
    # Today's baseline is the reading from before midnight, not the 00:17 one.
    assert (row.demo_equity_baseline, row.demo_equity_baseline_date) == (EQUITY, TODAY)
    assert (row.demo_equity_last, row.demo_equity_last_at) == (Decimal("125600.00"), LATE)


def test_real_drawdown_against_the_carried_baseline_still_trips(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    # 5% below the 23:49 reading at the late first check itself.
    assert _demo(session, row, user, EQUITY * Decimal("0.95"), LATE) is True
    assert _active(session, org) is True
    assert _trip(session, org).redacted_metadata["cause"] == "breach"
    assert _trip(session, org).redacted_metadata["baseline"] == "125574.62"
    assert row.demo_equity_baseline == EQUITY


def test_drawdown_later_in_the_day_is_judged_against_the_carried_baseline(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    assert _demo(session, row, user, EQUITY, LATE) is False
    assert _demo(session, row, user, EQUITY * Decimal("0.951"), LATE.replace(hour=9)) is False
    assert _demo(session, row, user, EQUITY * Decimal("0.949"), LATE.replace(hour=10)) is True
    assert _trip(session, org).redacted_metadata["cause"] == "breach"


@pytest.mark.parametrize(
    "read_at",
    [
        None,  # never read
        datetime(2026, 12, 4, 21, 0, tzinfo=UTC),  # worker down for more than 2 hours
        datetime(2026, 12, 3, 23, 59, tzinfo=UTC),
    ],
)
def test_no_recent_reading_still_fails_closed_as_a_missed_snapshot(world, read_at) -> None:
    from app.db.runtime_status import ControlledRuntimeStatusRow

    session, org, user, account = world
    row = _accounting(session, org, account)
    if read_at is not None:
        _demo(session, row, user, EQUITY, read_at)
    assert _demo(session, row, user, EQUITY, LATE) is True
    assert _active(session, org) is True
    assert _trip(session, org).redacted_metadata["cause"] == "baseline_stale"
    # The stored reason and the page say it was a missed snapshot, not a loss.
    from app.db.models import KillSwitchState

    assert "not a measured loss" in session.scalar(select(KillSwitchState)).reason
    sources = [r.last_scan_reason for r in session.scalars(select(ControlledRuntimeStatusRow))]
    assert sources == ["account_equity_stop_missed_snapshot"]
    # The trip seeds the baseline, so the rest of the day is still guarded.
    assert (row.demo_equity_baseline, row.demo_equity_baseline_date) == (EQUITY, TODAY)


def test_a_worker_that_returns_long_after_midnight_does_not_carry(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, datetime(2026, 12, 4, 23, 59, tzinfo=UTC))
    assert _demo(session, row, user, EQUITY, datetime(2026, 12, 5, 2, 0, tzinfo=UTC)) is True
    assert _trip(session, org).redacted_metadata["cause"] == "baseline_stale"


def test_missed_snapshot_page_says_it_is_not_a_loss() -> None:
    from app.services.safety_alerts import _KILL_SWITCH_WHY, kill_switch_source

    token = "account_equity_stop_missed_snapshot"
    assert kill_switch_source(token) == token
    assert "missed snapshot, not a measured loss" in _KILL_SWITCH_WHY[token]
    assert _KILL_SWITCH_WHY["account_equity_stop"] == "The account equity stop was reached."


def test_owner_deactivation_is_not_undone_after_a_carried_baseline_trip(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    _demo(session, row, user, EQUITY, BEFORE)
    assert _demo(session, row, user, EQUITY * Decimal("0.94"), LATE) is True
    KillSwitchService(session, AuditService(session), _settings()).deactivate(
        organization_id=org,
        actor_user_id=user,
        payload=KillSwitchMutationRequest(confirm=True, reason="owner reviewed"),
    )
    for minutes in (1, 30, 600):
        later = LATE + timedelta(minutes=minutes)
        assert _demo(session, row, user, EQUITY * Decimal("0.93"), later) is False
    assert _active(session, org) is False
    assert len(_trips(session, org)) == 1


def test_owner_deactivation_is_not_undone_after_a_missed_snapshot_trip(world) -> None:
    session, org, user, account = world
    row = _accounting(session, org, account)
    assert _demo(session, row, user, EQUITY, LATE) is True
    KillSwitchService(session, AuditService(session), _settings()).deactivate(
        organization_id=org,
        actor_user_id=user,
        payload=KillSwitchMutationRequest(confirm=True, reason="owner reviewed"),
    )
    assert _demo(session, row, user, EQUITY, LATE + timedelta(minutes=5)) is False
    assert _active(session, org) is False


@pytest.mark.parametrize("equity", [None, Decimal("NaN"), Decimal("0"), Decimal("-5")])
def test_unreadable_equity_still_trips_with_a_recent_reading(world, equity: object) -> None:
    session, org, user, account = world
    row = _row(session, org, account, baseline=Decimal("10000"), day=TODAY - timedelta(days=1))
    row.last_equity, row.last_equity_at = Decimal("10000"), BEFORE
    assert _enforce(session, org, user, account, equity, now=LATE) is True
    assert _trip(session, org).redacted_metadata["cause"] == "equity_unreadable"
    # An unusable reading is never stored as the last one.
    assert (row.last_equity, row.last_equity_at.replace(tzinfo=UTC)) == (Decimal("10000"), BEFORE)


def test_carry_window_is_config_driven_and_zero_turns_it_off() -> None:
    def verdict(window: timedelta, read_at: datetime = BEFORE):
        return evaluate_equity_stop(
            threshold_percent=FIVE,
            grace=timedelta(minutes=15),
            baseline=Decimal("100"),
            baseline_day=TODAY - timedelta(days=1),
            equity=Decimal("99"),
            now=LATE,
            last_equity=Decimal("100"),
            last_equity_at=read_at,
            carry_window=window,
        )

    carried = verdict(timedelta(hours=2))
    assert (carried.trip, carried.carried, carried.new_baseline) == (False, True, Decimal("100"))
    assert carried.drawdown_percent == Decimal("1")
    assert verdict(timedelta(0)).cause == "baseline_stale"
    assert verdict(timedelta(minutes=28)).cause == "baseline_stale"
    # A reading from after midnight is not a start-of-day baseline.
    assert verdict(timedelta(hours=2), LATE - timedelta(minutes=1)).cause == "baseline_stale"
    assert verdict(timedelta(hours=2)).cause is None


def test_paper_sweep_carries_the_last_reading_across_a_late_midnight(world) -> None:
    session, org, user, account = world
    _book(session, org, user, account)
    row = _row(session, org, account, baseline=Decimal("10000"), day=TODAY - timedelta(days=1))
    _position(session, org, user, realized=Decimal("-200"), closed_at=BEFORE - timedelta(hours=1))
    assert _sweep(session, BEFORE) == 0
    assert (row.last_equity, row.last_equity_balance) == (Decimal("9800"), Decimal("10000"))

    assert _sweep(session, LATE) == 0
    assert _active(session, org) is False
    assert (row.day_start_equity, row.day_start_on) == (Decimal("9800"), TODAY)
    assert row.day_start_balance == Decimal("10000")
    # 10% below the carried 9800 baseline arms; 9% does not.
    _position(session, org, user, realized=Decimal("-880"), closed_at=LATE)
    assert _sweep(session, LATE + timedelta(minutes=1)) == 0
    _position(session, org, user, realized=Decimal("-110"), closed_at=LATE)
    assert _sweep(session, LATE + timedelta(minutes=2)) == 1
    assert _trip(session, org).redacted_metadata["cause"] == "breach"


def test_paper_sweep_real_loss_over_midnight_trips_on_the_carried_baseline(world) -> None:
    session, org, user, account = world
    _book(session, org, user, account)
    _row(session, org, account, baseline=Decimal("10000"), day=TODAY - timedelta(days=1))
    assert _sweep(session, BEFORE) == 0
    _position(session, org, user, realized=Decimal("-1100"), closed_at=LATE)
    assert _sweep(session, LATE) == 1
    assert _trip(session, org).redacted_metadata["cause"] == "breach"


def test_paper_sweep_does_not_carry_across_a_balance_edit(world) -> None:
    from app.db.models import UserRiskSettings

    session, org, user, account = world
    _book(session, org, user, account)
    _row(session, org, account, baseline=Decimal("10000"), day=TODAY - timedelta(days=1))
    assert _sweep(session, BEFORE) == 0
    session.scalar(select(UserRiskSettings)).default_account_balance = Decimal("20000")
    session.flush()
    assert _sweep(session, LATE) == 1
    assert _trip(session, org).redacted_metadata["cause"] == "baseline_stale"


def test_only_the_sweep_stores_the_last_reading(world) -> None:
    session, org, user, account = world
    row = _row(session, org, account, baseline=Decimal("10000"), day=TODAY - timedelta(days=1))
    # A profile close is enforced at its bar time; it must not plant a reading to carry.
    assert _enforce(session, org, user, account, Decimal("10000"), now=BEFORE) is False
    assert row.last_equity is None
    assert _enforce(session, org, user, account, Decimal("10000"), now=LATE) is True


def test_watcher_takes_the_demo_snapshot_when_midnight_passes_inside_a_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers import watcher_paper

    calls: list[datetime] = []
    clock = SimpleNamespace(now=lambda: moment)
    runtime = SimpleNamespace(
        _enabled=True,
        _session_factory=object(),
        _settings=object(),
        _clock=clock,
        _canonical_runtime=None,
        _demo_equity_day=BEFORE.date(),
    )
    monkeypatch.setattr(
        watcher_paper, "sweep_governed_demo_equity_once", lambda *a, **k: calls.append(moment)
    )
    sweep = watcher_paper.WatcherPaperRuntime._sweep_demo_equity_on_new_utc_day
    moment = BEFORE
    sweep(runtime)  # type: ignore[arg-type]
    assert calls == []
    moment = datetime(2026, 12, 5, 0, 3, tzinfo=UTC)
    sweep(runtime)  # type: ignore[arg-type]
    sweep(runtime)  # type: ignore[arg-type]
    assert calls == [moment]  # once, at the first scan that ends after midnight

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("venue unavailable")

    monkeypatch.setattr(watcher_paper, "sweep_governed_demo_equity_once", boom)
    runtime._demo_equity_day = BEFORE.date()
    sweep(runtime)  # type: ignore[arg-type]  # scanning goes on


def test_last_reading_migration_is_additive_on_the_single_head() -> None:
    from tests.support.alembic_heads import (
        alembic_ancestry,
        alembic_script_directory,
        single_alembic_head,
    )

    script = alembic_script_directory()
    # One head, whatever it is called today, with this migration behind it.
    assert "c3equitystoplast001" in alembic_ancestry(single_alembic_head(script))
    assert script.get_revision("c3equitystoplast001").down_revision == "c2guestcleanup001"
