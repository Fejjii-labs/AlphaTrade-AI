"""Audit T2-01: the account daily trade cap holds under demo risk model v2.

The account cap (risk settings ``max_trades_per_day``, system default 20) is read
from the account ledger at the claim, on the same trading day roll every venue
uses. With ``RISK_MODEL_V2_ENABLED`` on, the BloFin demo claim used to skip it,
so demo entries were held only by the bot cap, and only once the owner had saved
autonomous settings. Both the autonomous governed demo loop and Telegram owner
instructions go through that one claim. The bot cap is unchanged.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app.db.autonomous_trading_settings import AutonomousTradingSettingsRow
from app.db.models import (
    AccountRiskAccountingState,
    BotRiskSettings,
    ExecutionAccount,
    ExecutionCommand,
    ExecutionReceipt,
    ExecutionTransition,
    UserRiskSettings,
)
from app.providers.exchange.blofin_client import BloFinClient
from app.providers.exchange.governed_blofin import GovernedBloFinDemoProvider
from app.schemas.execution_protocol import ExecutionCommandOutcome
from app.services.governed_blofin_demo import GovernedBloFinDemoLoop
from app.services.risk.limits import RiskLimits
from app.services.risk.settings_service import SYSTEM_RISK_DEFAULTS
from app.telegram_trade_instructions.executor import refusal_words
from app.telegram_trade_instructions.inbound import StageClock
from tests.support.governed_demo_target import wide_first_slice_target
from tests.support.phase5_market import EVALUATED_AT
from tests.support.postgres_persistence import phase7_plan_session_factory, requires_postgres
from tests.test_automated_paper_loop import _live_source, _monitor, _runtime_for, _seed
from tests.test_governed_blofin_demo import Venue, demo_settings, seed_band_ledger_headroom
from tests.test_telegram_trade_instructions_execution import _armed
from tests.test_telegram_trade_instructions_execution import _world as _telegram_world
from tests.test_watcher_paper_runtime import ORG, USER

pytestmark = requires_postgres

CAP_REFUSAL = "insufficient_daily_trade_allocation"
TODAY = EVALUATED_AT.date()
DEFAULT_ACCOUNT_CAP = 20


def test_documented_account_cap_default_is_twenty() -> None:
    # One default for the account cap: risk limits, risk settings and the column.
    assert RiskLimits().max_trades_per_day == DEFAULT_ACCOUNT_CAP
    assert SYSTEM_RISK_DEFAULTS.max_trades_per_day == DEFAULT_ACCOUNT_CAP


def test_cap_refusal_has_plain_words() -> None:
    from app.services import sfp_spotter

    assert refusal_words(CAP_REFUSAL) == "the account's daily trade limit is reached"
    text = sfp_spotter.format_with_choice(_spotter_row(CAP_REFUSAL))
    assert "Bot is not taking it: the account's daily trade limit is reached." in text


# ----------------------------------------------------------------- Telegram path


def _set_ledger(
    factory,
    *,
    actual: int,
    stamped: date | None,
    max_slots: int = 999,
    saved_cap: int | None = None,
) -> None:
    """Today's completed trades on the shared demo ledger, and the saved account cap."""

    with factory() as session:
        ledger = session.scalar(select(AccountRiskAccountingState))
        assert ledger is not None
        ledger.actual_trade_count = actual
        ledger.trade_slot_business_date = stamped
        # A stale stored cap: the day roll must replace it with the account cap.
        ledger.max_trade_slots = max_slots
        if saved_cap is not None:
            session.add(
                UserRiskSettings(
                    organization_id=ORG,
                    user_id=USER,
                    max_trades_per_day=saved_cap,
                    timezone="UTC",
                )
            )
        session.commit()


def _telegram_entry(executor):
    return executor.arm(
        _armed("long BTC now sl 59400"),
        instruction_id=uuid4(),
        risk_usd=Decimal("100"),
        stages=StageClock(),
    )


def _assert_cap_refusal_recorded(factory) -> None:
    """Recorded like the other claim refusals: a BLOCKED command and receipt transition."""

    with factory() as session:
        command = session.scalar(select(ExecutionCommand))
        assert command is not None
        assert command.outcome is ExecutionCommandOutcome.BLOCKED
        assert command.blocked_reason_code == CAP_REFUSAL
        receipt = session.scalar(
            select(ExecutionReceipt).where(ExecutionReceipt.command_id == command.id)
        )
        assert receipt is not None
        transition = session.scalar(
            select(ExecutionTransition).where(ExecutionTransition.receipt_id == receipt.id)
        )
        assert transition is not None
        assert transition.source_fact == "claim_predicate_block"
        assert transition.source_identity == CAP_REFUSAL


def test_telegram_v2_entry_past_the_default_account_cap_is_refused() -> None:
    factory, settings, venue, _provider, executor = _telegram_world()
    assert settings.risk_model_v2_enabled is True
    # Nothing saved: no risk settings row and no autonomous settings row.
    _set_ledger(factory, actual=DEFAULT_ACCOUNT_CAP, stamped=None)
    with factory() as session:
        assert session.scalar(select(UserRiskSettings)) is None
        assert session.scalar(select(AutonomousTradingSettingsRow)) is None

    result = _telegram_entry(executor)

    assert (result.state, result.reason) == ("refused", CAP_REFUSAL)
    assert result.message == "Not sent: the account's daily trade limit is reached."
    assert venue.post_count == 0
    _assert_cap_refusal_recorded(factory)
    with factory() as session:
        ledger = session.scalar(select(AccountRiskAccountingState))
        assert ledger.max_trade_slots == DEFAULT_ACCOUNT_CAP
        assert ledger.reserved_trade_slots == 0


def test_telegram_v2_entry_below_the_default_account_cap_is_sent() -> None:
    factory, _settings, venue, _provider, executor = _telegram_world()
    _set_ledger(factory, actual=DEFAULT_ACCOUNT_CAP - 1, stamped=None)

    result = _telegram_entry(executor)

    assert result.state == "entered", result
    assert venue.post_count == 1
    with factory() as session:
        ledger = session.scalar(select(AccountRiskAccountingState))
        assert ledger.reserved_trade_slots == 1


def test_telegram_v2_stricter_saved_account_cap_applies() -> None:
    factory, _settings, venue, _provider, executor = _telegram_world()
    _set_ledger(factory, actual=3, stamped=None, saved_cap=3)

    result = _telegram_entry(executor)

    assert (result.state, result.reason) == ("refused", CAP_REFUSAL)
    assert venue.post_count == 0


def test_telegram_v2_looser_saved_account_cap_applies() -> None:
    factory, _settings, venue, _provider, executor = _telegram_world()
    # Past the default 20, inside a saved 30.
    _set_ledger(factory, actual=DEFAULT_ACCOUNT_CAP, stamped=None, saved_cap=30)

    result = _telegram_entry(executor)

    assert result.state == "entered", result
    assert venue.post_count == 1


def test_telegram_v2_cap_counts_per_trading_day_like_the_existing_roll() -> None:
    # Yesterday's (UTC, the default day) trades do not count today.
    factory, _settings, venue, _provider, executor = _telegram_world()
    _set_ledger(factory, actual=DEFAULT_ACCOUNT_CAP, stamped=TODAY - timedelta(days=1))

    result = _telegram_entry(executor)

    assert result.state == "entered", result
    assert venue.post_count == 1
    with factory() as session:
        ledger = session.scalar(select(AccountRiskAccountingState))
        assert ledger.actual_trade_count == 0
        assert ledger.trade_slot_business_date == TODAY
        assert ledger.max_trade_slots == DEFAULT_ACCOUNT_CAP


def test_telegram_v2_cap_holds_within_the_same_trading_day() -> None:
    factory, _settings, venue, _provider, executor = _telegram_world()
    _set_ledger(factory, actual=DEFAULT_ACCOUNT_CAP, stamped=TODAY, max_slots=DEFAULT_ACCOUNT_CAP)

    result = _telegram_entry(executor)

    assert (result.state, result.reason) == ("refused", CAP_REFUSAL)
    assert venue.post_count == 0


# ------------------------------------------------- autonomous governed demo path


def _governed_cycle(monkeypatch, *, risk_v2: bool, actual: int, saved_cap: int | None = None):
    """One governed demo worker cycle on a ledger holding ``actual`` trades today."""

    wide_first_slice_target(monkeypatch)
    if risk_v2:
        # A stop wide enough for the v2 fee check, as the v2 lifecycle tests use.
        from tests.test_governed_demo_lifecycle import _v2_wider_stop_grade_c

        _v2_wider_stop_grade_c(monkeypatch)
    factory = phase7_plan_session_factory()
    with factory() as session:
        _seed(session)
        account = session.scalar(select(ExecutionAccount))
        assert account is not None
        settings = demo_settings(str(account.id)).model_copy(
            update={"risk_model_v2_enabled": risk_v2}
        )
        if risk_v2:
            session.add(
                BotRiskSettings(
                    id=1,
                    risk_per_trade_pct=Decimal("1"),
                    daily_stop_pct=Decimal("5"),
                    leverage=10,
                    margin_mode="isolated",
                )
            )
        seed_band_ledger_headroom(session, account.id)
        session.commit()
    _set_ledger(factory, actual=actual, stamped=None, saved_cap=saved_cap)
    from tests.support.phase6_evaluator import build_pattern_15m_bars, build_slice_trades

    source = _live_source()
    price = build_slice_trades(build_pattern_15m_bars())[-1].price
    venue = Venue(price, "success", leverage="10")
    client = BloFinClient(
        base_url=settings.blofin_demo_rest_base_url,
        api_key="simulated-key",
        api_secret="simulated-secret",
        api_passphrase="simulated-pass",
        transport=httpx.MockTransport(venue.handle),
        sleeper=lambda _: None,
    )
    provider = GovernedBloFinDemoProvider(client, clock=lambda: EVALUATED_AT + timedelta(seconds=2))
    monkeypatch.setattr(GovernedBloFinDemoLoop, "_get_provider", lambda _: provider)
    monitor = _monitor(source, replay=False, clock=lambda: EVALUATED_AT)
    runtime = _runtime_for(factory, source, monitor, replay=False, held=[])
    runtime._settings = settings
    cycle = runtime.run_cycle()
    assert cycle.scans
    return factory, venue, cycle.scans[0]


def test_autonomous_v2_entry_past_the_default_account_cap_is_refused(monkeypatch) -> None:
    factory, venue, scan = _governed_cycle(monkeypatch, risk_v2=True, actual=DEFAULT_ACCOUNT_CAP)

    with factory() as session:
        assert session.scalar(select(AutonomousTradingSettingsRow)) is None
    assert scan.paper_loop_reason == CAP_REFUSAL
    assert venue.post_count == 0
    _assert_cap_refusal_recorded(factory)


def test_autonomous_v2_entry_below_the_default_account_cap_is_sent(monkeypatch) -> None:
    _factory, venue, scan = _governed_cycle(
        monkeypatch, risk_v2=True, actual=DEFAULT_ACCOUNT_CAP - 1
    )

    assert venue.post_count == 1, scan.paper_loop_reason


def test_autonomous_v2_stricter_saved_account_cap_applies(monkeypatch) -> None:
    _factory, venue, scan = _governed_cycle(monkeypatch, risk_v2=True, actual=2, saved_cap=2)

    assert scan.paper_loop_reason == CAP_REFUSAL
    assert venue.post_count == 0


def test_autonomous_v2_looser_saved_account_cap_applies(monkeypatch) -> None:
    _factory, venue, scan = _governed_cycle(
        monkeypatch, risk_v2=True, actual=DEFAULT_ACCOUNT_CAP, saved_cap=30
    )

    assert venue.post_count == 1, scan.paper_loop_reason


def test_legacy_demo_entry_past_the_account_cap_is_still_refused(monkeypatch) -> None:
    factory, venue, scan = _governed_cycle(monkeypatch, risk_v2=False, actual=DEFAULT_ACCOUNT_CAP)

    assert scan.paper_loop_reason == CAP_REFUSAL
    assert venue.post_count == 0
    _assert_cap_refusal_recorded(factory)


# ---------------------------------------------------------------- bot cap intact


@pytest.mark.parametrize("v2", [False, True])
def test_saved_bot_cap_still_refuses_below_the_account_cap(v2: bool) -> None:
    """The bot cap is checked before the claim and is never raised to the account cap."""

    from app.services.autonomous_trading_guard import autonomous_precheck_refusal
    from app.services.autonomous_trading_settings_service import ResolvedAutonomousSettings

    strategy_id = uuid4()
    settings = ResolvedAutonomousSettings(
        daily_loss_limit_percent=Decimal("3"),
        max_trades_per_day=2,
        risk_per_trade_percent=None,
        strategy_ids=frozenset({strategy_id}),
        strategy_scope="selected",
        symbol="BTCUSDT",
        using_defaults=False,
    )
    target = _target(strategy_id)
    status = _status(strategy_id)
    assert (
        autonomous_precheck_refusal(settings, target, _snapshot(1), strategy_status=status) is None
    )
    assert (
        autonomous_precheck_refusal(settings, target, _snapshot(2), strategy_status=status)
        == "autonomous_max_trades_per_day"
    )


# --------------------------------------------------------------------- helpers


def _spotter_row(reason: str):
    from tests.test_sfp_spotter import _row

    return _row(bot_action="not_taking", bot_reason=reason, bot_risk_percent=None)


def _target(strategy_id):
    from types import SimpleNamespace

    return SimpleNamespace(
        organization_id=ORG,
        user_id=USER,
        strategy_id=strategy_id,
        strategy_version_id=uuid4(),
        symbol="BTCUSDT",
    )


def _status(strategy_id):
    from app.services.autonomous_trading_guard import AutonomousStrategyStatus

    return AutonomousStrategyStatus(
        strategy_id=strategy_id, enabled=True, approved=True, paper_eligible=True
    )


def _snapshot(trades: int):
    from types import SimpleNamespace

    return SimpleNamespace(trade_count=trades)
