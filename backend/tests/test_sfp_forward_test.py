"""SFP forward test on BloFin DEMO: per-family risk and the stop rules (28 Nov 2026)."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.core.config import ExchangeMode, Settings
from app.db import models
from app.providers.alert_delivery.base import AlertDeliveryResult
from app.providers.alert_delivery.telegram import TelegramAlertDeliveryProvider
from app.schemas import common
from app.services import sfp_forward_test as ft
from app.services.demo_risk_v2 import (
    FAMILY_RISK_INPUT,
    demo_family_risk,
    demo_v2_claim_refusal,
    plan_family_risk_percent,
)
from app.services.demo_trade_telegram import format_demo_trade_opened_text
from app.services.safety_alerts import reset_safety_alert_dedup, safety_alert_telegram_allowed

D = Decimal
START = date(2026, 12, 1)

# ------------------------------------------------------------------- settings


def test_sfp_risk_setting_default_and_bounds() -> None:
    settings = Settings(_env_file=None)
    assert settings.governed_demo_sfp_risk_percent == D("0.25")
    assert settings.governed_demo_sfp_forward_test_start is None
    assert (
        Settings(
            _env_file=None, governed_demo_sfp_forward_test_start=""
        ).governed_demo_sfp_forward_test_start
        is None
    )
    assert (
        Settings(
            _env_file=None, governed_demo_sfp_forward_test_start="2026-12-01"
        ).governed_demo_sfp_forward_test_start
        == START
    )
    for bad in ("0", "-0.1", "5.01"):
        with pytest.raises(ValueError):
            Settings(_env_file=None, governed_demo_sfp_risk_percent=D(bad))


# ------------------------------------------------------------- family sizing


def test_family_risk_is_never_above_the_normal_risk() -> None:
    assert demo_family_risk(D("1"), D("0.25")) == D("0.25")
    assert demo_family_risk(D("0.1"), D("0.25")) == D("0.1")  # normal lower: it wins
    assert demo_family_risk(D("1"), None) == D("1")  # D-line / Nested: unchanged
    assert demo_family_risk(None, D("0.25")) is None  # a blocked grade stays blocked
    assert demo_family_risk(D("1"), D("0")) is None


def _v2_sfp_loop(**changes: Any) -> tuple[Any, dict[str, Any]]:
    from tests.test_governed_sfp_planning import planning

    loop, kwargs = planning()
    settings = Settings(
        _env_file=None,
        risk_model_v2_enabled=True,
        governed_demo_sfp_enabled=True,
        governed_demo_sfp_forward_test_start=START,
        sfp_min_stop_atr_multiple=D("0"),  # as planning() builds it
        **changes,
    ).model_copy(update={"exchange_mode": ExchangeMode.PAPER_EXCHANGE_DEMO})
    loop._settings = settings
    loop._snapshot = replace(
        loop._snapshot,
        venue_equity=D("10000"),
        account_leverage=D("10"),
        margin_mode="isolated",
        maintenance_tiers=((D("0"), D("0.004")),),
    )
    loop._demo_risk_config = SimpleNamespace(
        grades_gate_entries=False,
        grade_risk_overrides={},
        risk_per_trade_pct=D("1"),
        daily_stop_pct=D("5"),
    )
    loop._leverage_config = SimpleNamespace(leverage_decimal=D("10"), margin_mode="isolated")
    loop._leverage_write_pending = True
    return loop, kwargs


def _stop_cash(terms: Any) -> Decimal:
    return terms.quantity.value * abs(  # type: ignore[no-any-return]
        terms.basis_policy.execution_price.value - terms.risk_and_exits.stop.value
    )


@pytest.mark.parametrize(("percent", "expected"), [(None, D("0.25")), (D("0.5"), D("0.5"))])
def test_v2_sfp_plan_is_sized_at_the_family_risk(
    percent: Decimal | None, expected: Decimal
) -> None:
    loop, kwargs = _v2_sfp_loop(
        **({} if percent is None else {"governed_demo_sfp_risk_percent": percent})
    )
    terms = loop._plan_terms(**kwargs)
    assert not isinstance(terms, str), terms
    budget = D("10000") * expected / 100
    assert budget * D("0.8") < _stop_cash(terms) <= budget
    assert plan_family_risk_percent(terms) == expected
    assert terms.presentation_metadata.notes == (
        f"SFP forward test: risk {format(expected.normalize(), 'f')}% of demo equity."
    )


def test_v2_sfp_family_risk_is_capped_by_a_lower_normal_risk() -> None:
    loop, kwargs = _v2_sfp_loop()
    loop._demo_risk_config.risk_per_trade_pct = D("0.1")
    terms = loop._plan_terms(**kwargs)
    assert not isinstance(terms, str), terms
    assert _stop_cash(terms) <= D("10")
    assert plan_family_risk_percent(terms) == D("0.1")


def test_dline_plan_keeps_the_normal_risk() -> None:
    from tests.test_dline_live_wiring import demo_loop, demo_settings, live_spec

    loop, kwargs = demo_loop(demo_settings())
    kwargs["policy"].authored_spec = live_spec(entry_mode="breakout")
    terms = loop._plan_terms(**kwargs)
    assert not isinstance(terms, str), terms
    assert D("90") < _stop_cash(terms) <= D("100")  # 1% of 10,000, not 0.25%
    assert plan_family_risk_percent(terms) is None
    assert FAMILY_RISK_INPUT not in {i.name for i in terms.calculation_inputs}


def test_claim_rechecks_an_sfp_plan_at_its_family_risk() -> None:
    family = SimpleNamespace(name=FAMILY_RISK_INPUT, result_value=D("0.25"))
    config = SimpleNamespace(
        leverage=D("10"),
        margin_mode="isolated",
        grades_gate_entries=False,
        grade_risk_overrides={},
        risk_per_trade_pct=D("1"),
        daily_stop_pct=D("5"),
    )
    session = SimpleNamespace(get=lambda *a, **k: config)
    accounting = SimpleNamespace(actual_daily_loss=D("0"), demo_reserved_daily_loss=D("0"))

    def plan(risk: str, inputs: tuple[object, ...]) -> Any:
        return SimpleNamespace(
            risk_and_exits=SimpleNamespace(
                margin_assumption_version="2",
                leverage=D("10"),
                risk_budget=SimpleNamespace(value=D(risk)),
            ),
            margin_mode=SimpleNamespace(value="ISOLATED"),
            calculation_inputs=inputs,
        )

    equity = D("10000")
    check = demo_v2_claim_refusal
    assert check(session, accounting, plan("25", (family,)), equity) is None  # type: ignore[arg-type]
    assert (
        check(session, accounting, plan("30", (family,)), equity)  # type: ignore[arg-type]
        == "demo_depth_exceeds_risk_limit"
    )
    assert check(session, accounting, plan("30", ()), equity) is None  # type: ignore[arg-type]


def test_open_page_shows_the_family_risk_percent() -> None:
    text = format_demo_trade_opened_text(
        symbol="BTC-USDT",
        strategy="Swing Failure Pattern",
        timeframe="1h",
        direction=common.TradeDirection.LONG,
        entry_price=D("100"),
        stop_price=D("98"),
        targets=[{"label": "TP1", "price": "104"}],
        quantity=D("12.5"),
        risk_percent=D("0.25"),
    )
    assert "Stop: 98 (risk $25.00, 0.25% of equity)" in text
    plain = format_demo_trade_opened_text(
        symbol="BTC-USDT",
        strategy="D-line",
        timeframe="1h",
        direction=common.TradeDirection.LONG,
        entry_price=D("100"),
        stop_price=D("98"),
        targets=[{"label": "TP1", "price": "104"}],
        quantity=D("12.5"),
    )
    assert "Stop: 98 (risk $25.00)" in plain


# ------------------------------------------------------------------ stop rules


def test_running_test_is_not_stopped() -> None:
    status = ft.evaluate_rules(START, [D("-1"), D("2"), None, D("-3")])
    assert (status.stopped, status.trades, status.total_r) == (False, 4, D("-2"))


def test_stops_at_minus_eight_r() -> None:
    status = ft.evaluate_rules(START, [D("-1")] * 7 + [D("-1.5")])
    assert (status.stopped, status.rule, status.stopped_after) == (True, "loss_limit", 8)
    assert ft.evaluate_rules(START, [D("-1")] * 7).stopped is False


def test_stops_at_fifty_trades_when_negative() -> None:
    results = [D("1"), D("-1.1")] * 25  # -2.5R after 50, never near -8R
    status = ft.evaluate_rules(START, results)
    assert (status.stopped, status.rule, status.stopped_after) == (True, "negative_after_50", 50)
    assert ft.evaluate_rules(START, results[:49]).stopped is False
    positive = [D("1.1"), D("-1")] * 25
    assert ft.evaluate_rules(START, positive).stopped is False
    # Above zero at 50, negative at 51: stopped then.
    late = [*positive, D("-6")]
    assert ft.evaluate_rules(START, late).stopped_after == 51


def test_stops_at_one_hundred_trades_whatever_the_result() -> None:
    results = [D("1"), D("-0.9")] * 50  # +5R
    status = ft.evaluate_rules(START, results)
    assert (status.stopped, status.rule, status.stopped_after) == (True, "end_of_test", 100)
    assert status.total_r == D("5.0")
    assert ft.evaluate_rules(START, results[:99]).stopped is False


def test_stays_stopped_when_a_later_close_recovers() -> None:
    status = ft.evaluate_rules(START, [D("-1")] * 8 + [D("5")])
    assert status.stopped and status.rule == "loss_limit"
    assert status.total_r == D("-3") and status.stopped_total_r == D("-8")


def test_stop_page_text_is_plain() -> None:
    status = ft.evaluate_rules(START, [D("-1")] * 8)
    text = ft.format_stop_page(status)
    assert text.startswith("🛑 SFP forward test stopped")
    assert "-8.00R over 8 trades since 2026-12-01" in text
    assert "D-line and Nested continue" in text
    assert "sfp_forward_test_stopped" not in text


def test_stop_page_is_a_default_safety_code() -> None:
    assert safety_alert_telegram_allowed(Settings(environment="local"), ft.SFP_FORWARD_TEST_STOPPED)


def test_missing_start_refuses_without_reading() -> None:
    session = SimpleNamespace(scalars=lambda *a: pytest.fail("read the journal"))
    refusal = ft.sfp_entry_refusal(
        session,  # type: ignore[arg-type]
        Settings(_env_file=None, governed_demo_sfp_enabled=True),
        organization_id=uuid4(),
        account_id=uuid4(),
        now=datetime(2026, 12, 2, tzinfo=UTC),
    )
    assert refusal == ft.SFP_FORWARD_TEST_START_MISSING


# ----------------------------------------------------------- journal (postgres)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    url = os.getenv("PHASE1_POSTGRES_URL") or os.getenv("AT028_POSTGRES_URL")
    if not url:
        pytest.skip("Requires a disposable PHASE1_POSTGRES_URL or AT028_POSTGRES_URL")
    from tests.support.postgres_template import clone_database, drop_clone

    engine = clone_database(url)
    w = SimpleNamespace(factory=sessionmaker(bind=engine), org=uuid4(), user=uuid4(), sent=[])
    w.account, w.delivered = uuid4(), threading.Event()
    with w.factory() as session:
        session.add(models.Organization(id=w.org, name="Synthetic demo org"))
        session.add(models.User(id=w.user, email=f"{w.user.hex}@example.com", hashed_password="x"))
        w.versions = {}
        for setup in (common.StrategyId.SFP, common.StrategyId.D_LINE):
            strategy = models.UserStrategy(
                organization_id=w.org, user_id=w.user, name=setup.value, setup_type=setup
            )
            session.add(strategy)
            session.flush()
            version = models.UserStrategyVersion(strategy_id=strategy.id, version=1, card={})
            version.content_hash = "a" * 64
            session.add(version)
            session.flush()
            w.versions[setup] = version.id
        session.commit()

    def _deliver(_self: Any, payload: Any, **_kwargs: Any) -> AlertDeliveryResult:
        w.sent.append(payload.message)
        w.delivered.set()
        return AlertDeliveryResult(success=True, channel=common.AlertDeliveryChannel.TELEGRAM)

    monkeypatch.setattr(TelegramAlertDeliveryProvider, "deliver", _deliver)
    reset_safety_alert_dedup()
    yield w
    reset_safety_alert_dedup()
    drop_clone(engine)


def _settings(start: date | None = START) -> Settings:
    return Settings(
        environment="local",
        telegram_bot_token="123:abc",
        telegram_chat_id="42",
        governed_demo_sfp_enabled=True,
        governed_demo_sfp_forward_test_start=start,
    )


def _closed(
    w: SimpleNamespace,
    n: int,
    *,
    net: str = "-10",
    setup: common.StrategyId = common.StrategyId.SFP,
    opened: datetime = datetime(2026, 12, 2, tzinfo=UTC),
    account: UUID | None = None,
) -> None:
    with w.factory() as session:
        for i in range(n):
            session.add(
                models.JournalTrade(
                    organization_id=w.org,
                    user_id=w.user,
                    source=common.JournalTradeSource.PAPER_EXECUTION,
                    status=common.JournalTradeStatus.CLOSED,
                    symbol="BTCUSDT",
                    timeframe="1h",
                    direction=common.TradeDirection.LONG,
                    execution_lifecycle_id=uuid4(),
                    account_id=account or w.account,
                    strategy_version_id=w.versions[setup],
                    entry_time=opened + timedelta(hours=i),
                    exit_time=opened + timedelta(hours=i, minutes=30),
                    entry_price=D("100"),
                    exit_price=D("99"),
                    planned_stop_price=D("99"),
                    planned_risk_amount=D("10"),
                    net_pnl=D(net),
                )
            )
        session.commit()


def _refusal(w: SimpleNamespace, settings: Settings | None = None) -> str | None:
    with w.factory() as session:
        result = ft.sfp_entry_refusal(
            session,
            settings or _settings(),
            organization_id=w.org,
            account_id=w.account,
            now=datetime(2026, 12, 5, tzinfo=UTC),
        )
        session.commit()
        return result


def _claims(w: SimpleNamespace) -> int:
    with w.factory() as session:
        query = select(func.count()).where(models.AuditLog.resource_type == ft.AUDIT_RESOURCE)
        return int(session.scalar(query) or 0)


def test_counts_only_closed_bot_demo_sfp_trades_since_the_start(world: SimpleNamespace) -> None:
    w = world
    _closed(w, 7)  # -7R
    _closed(w, 3, setup=common.StrategyId.D_LINE)  # D-line never counts
    _closed(w, 3, opened=datetime(2026, 11, 20, tzinfo=UTC))  # before the start
    _closed(w, 3, account=uuid4())  # another account
    with w.factory() as session:
        status = ft.forward_test_status(
            session, organization_id=w.org, account_id=w.account, start=START
        )
    assert (status.trades, status.total_r, status.stopped) == (7, D("-7"), False)
    assert _refusal(w) is None
    assert w.sent == [] and _claims(w) == 0


def test_stop_refuses_and_pages_once(world: SimpleNamespace) -> None:
    w = world
    _closed(w, 8)  # -8R
    assert _refusal(w) == ft.SFP_FORWARD_TEST_STOPPED
    assert w.delivered.wait(timeout=5)
    assert len(w.sent) == 1 and "-8.00R over 8 trades" in w.sent[0]
    reset_safety_alert_dedup()  # a restart forgets in-process dedup; the claim remains
    assert _refusal(w) == ft.SFP_FORWARD_TEST_STOPPED
    later = datetime(2026, 12, 4, tzinfo=UTC)
    _closed(w, 1, net="50", opened=later)  # a later winner does not restart the test
    assert _refusal(w) == ft.SFP_FORWARD_TEST_STOPPED
    assert len(w.sent) == 1 and _claims(w) == 1
    # A new start date restarts the count.
    assert _refusal(w, _settings(date(2026, 12, 3))) is None
    assert len(w.sent) == 1


def test_governed_loop_refuses_sfp_with_the_forward_test_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_governed_sfp_planning import planning

    loop, kwargs = planning()
    seen: list[UUID] = []

    def _stopped(_session: Any, _settings: Any, **values: Any) -> str:
        seen.append(values["account_id"])
        return ft.SFP_FORWARD_TEST_STOPPED

    monkeypatch.setattr(ft, "sfp_entry_refusal", _stopped)
    account = SimpleNamespace(id=uuid4())
    proof = loop._bound(
        None,
        target=SimpleNamespace(organization_id=kwargs["candidate"].organization_id),
        candidate=kwargs["candidate"],
        assessment=None,
        window=None,
        assembled=kwargs["assembled"],
        policy=kwargs["policy"],
        account=account,
    )
    assert (proof.stage, proof.reason_code) == ("skipped", "sfp_forward_test_stopped")
    assert seen == [account.id]
