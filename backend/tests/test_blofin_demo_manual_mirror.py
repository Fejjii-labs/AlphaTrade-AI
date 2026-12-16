"""Hand-traded BloFin demo journal mirror. Fixture payloads only. No venue calls."""

from __future__ import annotations

import copy
import itertools
import json
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import ClassVar

import httpx
import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.blofin_readonly_access import BloFinReadOnlyClient
from app.core.config import ExecutionMode, Settings
from app.core.errors import ExchangeDemoInactiveError, ValidationAppError
from app.db.base import Base
from app.db.models import JournalTrade, Organization, PaperTrade, User, UserRiskSettings
from app.providers.exchange.errors import (
    ExchangeAuthError,
    ExchangeError,
    ExchangeRateLimitError,
    ExchangeRequestError,
    ExchangeUnavailableError,
)
from app.repositories.journal_trades import assert_stats_projection_excludes_annotation_grade
from app.schemas.common import (
    JournalTradeSource,
    JournalTradeStatus,
    MembershipRole,
    Timeframe,
    TradeDirection,
    TradeResult,
)
from app.schemas.dashboard_demo_account import DashboardDemoAccount
from app.schemas.journal_import import JournalImportMode, JournalImportRequest
from app.schemas.journal_statistics import JournalStatsFilters, JournalStatsGroupBy
from app.schemas.journal_trades import (
    JournalTradeAnnotation,
    JournalTradeCreate,
    JournalTradeUpdate,
)
from app.schemas.risk import RiskCheckRequest
from app.security.tenant import TenantContext
from app.services.audit_service import AuditService
from app.services.blofin_demo_manual_mirror import (
    METHOD,
    BloFinDemoManualMirror,
    MirrorReadError,
    _history_pages,
    _opening_side,
    _opening_side_reason,
    _PagePacer,
    _PageRetry,
    drafts_from_raw,
    publish_mirror_performance,
    record_mirror_cycle,
    strategy_group_key,
    without_annotation_grade,
)
from app.services.journal_import_service import JournalImportService
from app.services.journal_statistics_service import JournalStatisticsService
from app.services.journal_trade_service import JournalTradeService
from app.services.risk.daily_risk_accounting import (
    AuthoritativeDailySnapshot,
    DailyRiskAccounting,
)
from app.services.risk.limits import RiskLimits
from app.services.risk.mirror_economics import RECONCILED_TAG
from app.services.risk.paper_cooldown import paper_loss_cooldown_active
from app.services.risk.rules import RiskEvaluationContext, check_max_position_size
from app.services.risk.settings_service import RiskSettingsService

NOW = datetime(2026, 10, 18, tzinfo=UTC)
WINDOW_BEGIN = datetime(2026, 10, 11, 0, 0, 1, tzinfo=UTC)
STUCK = uuid.UUID("912f2bfd-9061-4196-82bd-a17a0650c14e")
ORG = uuid.UUID("00000000-0000-0000-0000-00000000b101")
USER = uuid.UUID("00000000-0000-0000-0000-00000000b111")
USER_B = uuid.UUID("00000000-0000-0000-0000-00000000b222")
_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "blofin_demo_manual_mirror.json").read_text()
)
_Q = Decimal("0.00000001")


def _settings(**updates: object) -> Settings:
    base: dict[str, object] = {
        "environment": "local",
        "execution_mode": "paper",
        "enable_real_trading": False,
        "exchange_mode": "paper_internal",
        "provider_mode": "mock",
        "blofin_demo_manual_mirror_enabled": True,
    }
    base.update(updates)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


_PIN_UID = "fixture-pinned-uid"


@pytest.fixture(autouse=True)
def _pinned_mirror_account(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every mirror read is pinned (#359); fixtures model the matching account."""
    from app.services.blofin_activity_config import BloFinActivitySettings

    monkeypatch.setattr(
        "app.services.blofin_sync_service.get_activity_settings",
        lambda: BloFinActivitySettings(_env_file=None, organization_id=ORG, expected_uid=_PIN_UID),
    )


class _Client:
    def __init__(self, bundle: dict[str, list[dict[str, object]]]) -> None:
        self.bundle = bundle
        self.calls: list[tuple[str, str]] = []

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        body: dict[str, object] | None = None,
        signed: bool = False,
        before_send: object = None,
    ) -> list[dict[str, object]]:
        del before_send
        assert method == "GET"
        assert body is None
        self.calls.append((method, path))
        if path == "/api/v1/user/query-apikey":
            assert signed is True
            return {"readOnly": 1, "uid": _PIN_UID}  # type: ignore[return-value]
        if path == "/api/v1/market/instruments":
            assert signed is False and not params
            override = self.bundle.get(path)
            return _FIXTURE["instruments"] if override is None else override
        if path == "/api/v1/account/positions":
            assert signed is True
            return self.bundle["positions"]
        assert signed is True
        assert params is not None
        if params.get("after"):
            return []
        return self.bundle[path]


def _paths(bundle: dict[str, list[dict[str, object]]]) -> dict[str, list[dict[str, object]]]:
    return {
        "positions": bundle["positions"],
        "/api/v1/account/positions-history": bundle["history"],
        "/api/v1/trade/fills-history": bundle["fills"],
        "/api/v1/account/funding-fees": bundle["funding"],
        "/api/v1/trade/orders-history": bundle["orders"],
    }


def _engine() -> sessionmaker[Session]:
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
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def session() -> Iterator[Session]:
    maker = _engine()
    with maker() as current:
        current.add(Organization(id=ORG, name="Mirror Org"))
        current.add(User(id=USER, email="mirror@test.example", hashed_password="not-a-real-hash"))
        current.commit()
        yield current


def _apply(session: Session, bundle: dict[str, object], **settings: object) -> object:
    client = _Client(_paths(bundle))  # type: ignore[arg-type]
    report = BloFinDemoManualMirror(client, now=NOW).apply(
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(**settings),
    )
    session.commit()
    return report


def _rows(session: Session) -> list[JournalTrade]:
    return [
        row
        for row in session.scalars(select(JournalTrade).order_by(JournalTrade.external_ref)).all()
        if row.external_ref != "blofin-demo-mirror-cycle"
    ]


def _money(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return value.quantize(_Q)


def _drafts(history: list[dict[str, object]], **extra: object) -> object:
    payload = {
        "instruments": _FIXTURE["instruments"],
        "positions": [],
        "history": history,
        "fills": [],
        "funding": [],
        "orders": [],
        "window_begin": WINDOW_BEGIN,
        "window_end": NOW,
    }
    payload.update(extra)
    return drafts_from_raw(**payload)  # type: ignore[arg-type]


def _five_closes() -> dict:
    """Synthetic demo-shaped reconciliation cases, not captured account evidence.

    BloFin's wire shape: ``fee`` is negative when paid and ``realizedPnl`` is the
    final result (price move + fee + fundingFee). Contract value is 1, so
    ``closePositions`` (coins) equals the contract count.
    """
    bundle = {key: [] for key in ("positions", "history", "fills", "funding", "orders")}
    opened = int((NOW - timedelta(days=2)).timestamp() * 1000)
    closed = opened + 86400000
    for index, (direction, prices) in enumerate(
        (
            ("long", (110,)),
            ("long", (90,)),
            ("short", (90,)),
            ("long", (105, 110)),
            ("long", (110,)),
        )
    ):
        inst = ("BTC", "ETH", "SOL", "XRP", "ADA")[index] + "-USDT"
        entry_side = "sell" if direction == "short" else "buy"
        close_side = "buy" if direction == "short" else "sell"
        # Only ADA pays funding (0.5, the bill below); every leg pays a 0.2 fee.
        funding = Decimal("0.5") if inst == "ADA-USDT" else Decimal(0)
        for leg, price in enumerate(prices):
            gross = Decimal(price - 100) * (-1 if direction == "short" else 1)
            net = gross - Decimal("0.2") - funding
            bundle["history"].append(
                {
                    "historyId": f"five-h{index}-{leg}",
                    "positionId": f"five-p{index}",
                    "instId": inst,
                    "positionSide": direction,
                    "side": entry_side,
                    "closePositions": "1",
                    "maxPositions": str(len(prices)),
                    "openAveragePrice": "100",
                    "closeAveragePrice": str(price),
                    "createTime": str(opened),
                    "updateTime": str(closed + leg * 1000),
                    "realizedPnl": str(net),
                    "fee": "-0.2",
                }
            )
            bundle["orders"].append(
                {
                    "orderId": f"five-close{index}-{leg}",
                    "positionId": f"five-p{index}",
                    "instId": inst,
                    "side": close_side,
                    "positionSide": direction,
                    "createTime": str(closed + leg * 1000),
                    "filledSize": "1",
                    "averagePrice": str(price),
                    "pnl": str(net),
                    "fee": "-0.1",
                }
            )
        bundle["orders"].append(
            {
                "orderId": f"five-open{index}",
                "positionId": f"five-p{index}",
                "instId": inst,
                "side": entry_side,
                "positionSide": direction,
                "createTime": str(opened),
                "filledSize": str(len(prices)),
                "averagePrice": "100",
                "pnl": "0",
                "fee": str(Decimal("-0.1") * len(prices)),
            }
        )
    bundle["funding"].append(
        {
            "billId": "five-funding",
            "instId": "ADA-USDT",
            "fundingFee": "-0.5",
            "fundingTime": str(opened + 1000),
        }
    )
    return bundle


def _apply_five(session: Session, bundle: dict) -> object:
    paths = _paths(bundle)
    paths["/api/v1/market/instruments"] = [
        {"instId": inst + "-USDT", "contractValue": "1", "settleCurrency": "USDT"}
        for inst in ("BTC", "ETH", "SOL", "XRP", "ADA")
    ]
    report = BloFinDemoManualMirror(_Client(paths), now=NOW).apply(
        session, organization_id=ORG, user_id=USER, settings=_settings()
    )
    session.commit()
    return report


def test_five_position_closes_reconcile_costs_partial_legs_and_all_dashboard_kpis(session):
    from app.services.journal_performance_dashboard_service import (
        JournalPerformanceDashboardService,
    )

    bundle = _five_closes()
    _apply_five(session, bundle)
    rows = _rows(session)
    assert len(rows) == 5  # two closing legs are one position/trade
    assert sorted(row.net_pnl for row in rows) == list(
        map(Decimal, ("-10.2", "9.3", "9.8", "9.8", "14.6"))
    )
    partial = next(row for row in rows if row.symbol == "XRPUSDT")
    assert partial.gross_pnl == Decimal("15") and partial.fees == Decimal("0.4")
    assert {tag for tag in partial.tags if tag.startswith("blofin-history:")} == {
        "blofin-history:five-h3-0",
        "blofin-history:five-h3-1",
    }
    again = _apply_five(session, bundle)
    assert again.created == 0 and len(_rows(session)) == 5
    dashboard = JournalPerformanceDashboardService(session, settings=_settings()).compute(
        organization_id=ORG, user_id=USER, timezone="UTC"
    )
    summary = dashboard.summary
    assert summary.net_pnl == Decimal("33.3") and summary.expectancy == Decimal("6.66")
    assert summary.win_rate == pytest.approx(0.8)
    assert summary.profit_factor == pytest.approx(43.5 / 10.2)
    assert summary.win_loss_ratio == pytest.approx((43.5 / 4) / 10.2)
    assert dashboard.risk.winning_days == 1 and dashboard.risk.losing_days == 0
    assert dashboard.days[0].net_pnl == Decimal("33.3")
    account = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(
        account,
        session=session,
        tenant=TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER),
        settings=_settings(),
    )
    assert account.performance.win_rate == Decimal("0.8")
    assert account.performance.realized_pnl == Decimal("33.3")


def test_resting_limit_entries_reconcile_by_position_id(session):
    bundle = _five_closes()
    for order in bundle["orders"]:
        if order["pnl"] == "0":
            order["createTime"] = str(int(order["createTime"]) - 60_000)
    _apply_five(session, bundle)
    rows = _rows(session)
    assert [row.exit_reason for row in rows if row.net_pnl is None] == []
    assert sorted(row.net_pnl for row in rows) == list(
        map(Decimal, ("-10.2", "9.3", "9.8", "9.8", "14.6"))
    )


def test_conflicting_order_ids_do_not_withhold_blofin_pnl(session):
    # Order history only links orders; BloFin positions-history owns P&L and fee.
    bundle = _five_closes()
    entries = [order for order in bundle["orders"] if order["pnl"] == "0"]
    entries[1]["orderId"] = entries[0]["orderId"]
    _apply_five(session, bundle)
    rows = _rows(session)
    assert sorted(row.net_pnl for row in rows) == list(
        map(Decimal, ("-10.2", "9.3", "9.8", "9.8", "14.6"))
    )


def test_only_position_missing_blofin_pnl_is_withheld_with_a_short_reason(session):
    bundle = _five_closes()
    del bundle["history"][-1]["realizedPnl"]  # BloFin omitted P&L for the funding position
    _apply_five(session, bundle)
    rows = _rows(session)
    bad = next(row for row in rows if row.symbol == "ADAUSDT")
    assert bad.net_pnl is None and bad.exit_reason == "unverified:missing_blofin_pnl"
    assert sum(row.net_pnl is not None for row in rows) == 4
    account = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(
        account,
        session=session,
        tenant=TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER),
        settings=_settings(),
    )
    assert account.performance.realized_pnl == Decimal("24")
    assert account.performance.trade_count == 4 and account.performance.unresolved_round_trips == 1
    assert account.performance.win_rate == Decimal("0.75")
    assert account.model_dump(mode="json")["performance"]["mirror_trade_coverage"] == (
        "4 of 5 trades verified"
    )
    from app.services.journal_performance_dashboard_service import (
        JournalPerformanceDashboardService,
    )

    dashboard = JournalPerformanceDashboardService(session, settings=_settings()).compute(
        organization_id=ORG, user_id=USER, timezone="UTC"
    )
    assert dashboard.model_dump(mode="json")["summary"]["pnl_trade_coverage"] == (
        "4 of 5 trades verified"
    )


def test_positions_history_fee_is_used_without_entry_order_history(session):
    bundle = _five_closes()
    bundle["orders"] = [row for row in bundle["orders"] if row["side"] == "sell"]
    _apply_five(session, bundle)
    rows = _rows(session)
    assert sorted(row.fees for row in rows) == list(map(Decimal, ("0.2",) * 4 + ("0.4",)))
    assert all(row.net_pnl is not None for row in rows)


def test_blofin_realized_pnl_is_stored_even_when_price_math_disagrees(session):
    bundle = _five_closes()
    for row in bundle["history"]:
        if row["positionId"] == "five-p3":
            row["realizedPnl"] = str(Decimal(row["realizedPnl"]) + Decimal("0.009"))
    for row in bundle["orders"]:
        if row["positionId"] == "five-p3" and row["side"] == "sell":
            row["pnl"] = str(Decimal(row["pnl"]) + Decimal("0.009"))
    _apply_five(session, bundle)
    row = next(row for row in _rows(session) if row.symbol == "XRPUSDT")
    assert row.gross_pnl == Decimal("15.018") and row.net_pnl == Decimal("14.618")
    assert row.exit_reason == "closed"


def test_recorded_venue_net_is_preserved_within_one_cent_rounding_tolerance(session):
    # Price move 10 plus fee -0.2 is 9.8; BloFin's 9.805 is stored as is.
    bundle = _five_closes()
    bundle["history"][0]["realizedPnl"] = bundle["orders"][0]["pnl"] = "9.805"
    _apply_five(session, bundle)
    row = next(row for row in _rows(session) if row.symbol == "BTCUSDT")
    assert row.net_pnl == Decimal("9.805") and row.fees == Decimal("0.2")
    assert row.gross_pnl == Decimal("10.005") and row.exit_reason == "closed"


def test_legacy_price_only_verification_does_not_claim_new_order_cost_proof(session):
    _apply(session, _FIXTURE["long"])
    row = _rows(session)[0]
    row.tags = ["blofin-history:h-long", "pnl-verified"]
    session.commit()
    account = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(
        account,
        session=session,
        tenant=TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER),
        settings=_settings(),
    )
    assert account.performance.realized_pnl is None


def test_reused_position_id_in_a_later_lifetime_remains_a_separate_trade(session):
    bundle = _five_closes()
    opened = int(bundle["history"][0]["createTime"])
    bundle["history"][0]["updateTime"] = bundle["orders"][0]["createTime"] = str(opened + 3600000)
    history = {**bundle["history"][0], "historyId": "reused-history"}
    offset = 7200000
    history["createTime"] = str(int(history["createTime"]) + offset)
    history["updateTime"] = str(int(history["updateTime"]) + offset)
    bundle["history"].append(history)
    for order in list(bundle["orders"]):
        if order["positionId"] == "five-p0":
            bundle["orders"].append(
                {
                    **order,
                    "orderId": "reused-" + order["orderId"],
                    "createTime": str(int(order["createTime"]) + offset),
                }
            )
    _apply_five(session, bundle)
    assert len(_rows(session)) == 6
    assert (
        sum(row.symbol == "BTCUSDT" and row.net_pnl == Decimal("9.8") for row in _rows(session))
        == 2
    )


@pytest.mark.parametrize("source", [JournalTradeSource.MANUAL, JournalTradeSource.MANUAL_DEMO_TEST])
def test_account_card_includes_a_verified_close_reconciled_into_an_existing_journal_row(
    session, source
):
    original = JournalTrade(
        organization_id=ORG,
        user_id=USER,
        source=source,
        status=JournalTradeStatus.OPEN,
        symbol="BTCUSDT",
        timeframe="manual",
        direction=TradeDirection.LONG,
        entry_price=Decimal("100"),
        size=Decimal("0.02"),
        result=TradeResult.OPEN,
    )
    session.add(original)
    session.commit()
    _apply(session, _FIXTURE["long"])
    assert _rows(session)[0].id == original.id and original.source is source
    account = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(
        account,
        session=session,
        tenant=TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER),
        settings=_settings(),
    )
    assert account.performance.trade_count == 1
    assert account.performance.win_rate == Decimal("1")
    assert account.performance.realized_pnl == Decimal("0.186")


def test_replayed_funding_bills_do_not_double_charge(session):
    bundle = _five_closes()
    bundle["funding"] *= 2
    _apply_five(session, bundle)
    row = next(row for row in _rows(session) if row.symbol == "ADAUSDT")
    assert row.funding == Decimal("0.5") and row.net_pnl == Decimal("9.3")


def test_funding_shared_with_an_open_position_is_not_assigned_to_the_closed_one(session):
    bundle = _five_closes()
    history = bundle["history"][-1]
    bundle["positions"] = [
        {
            "positionId": "another-ada",
            "instId": "ADA-USDT",
            "positionSide": "short",
            "positions": "1",
            "createTime": history["createTime"],
            "averagePrice": "100",
        }
    ]
    _apply_five(session, bundle)
    row = next(
        row
        for row in _rows(session)
        if row.symbol == "ADAUSDT" and row.status is JournalTradeStatus.CLOSED
    )
    # Funding is unknown (NULL). BloFin's realizedPnl already includes the
    # funding it charged, so net is still stored; gross is net plus fees only.
    assert row.funding is None and row.net_pnl == Decimal("9.3")
    assert row.fees == Decimal("0.2") and row.gross_pnl == Decimal("9.5")
    assert row.exit_reason == "closed"


def test_conflicting_duplicate_history_identity_cannot_verify_economics(session):
    bundle = _five_closes()
    duplicate = {**bundle["history"][0], "realizedPnl": "500"}
    bundle["history"].append(duplicate)
    _apply_five(session, bundle)
    row = next(row for row in _rows(session) if row.symbol == "BTCUSDT")
    assert row.net_pnl is None


def test_old_partial_slice_rows_are_consolidated_without_deleting_annotations(session):
    bundle = _five_closes()
    _apply_five(session, bundle)
    session.add(
        JournalTrade(
            organization_id=ORG,
            user_id=USER,
            source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
            status=JournalTradeStatus.CLOSED,
            symbol="XRPUSDT",
            timeframe="manual",
            direction=TradeDirection.LONG,
            external_ref="blofin-demo-history:five-h3-1",
            net_pnl=Decimal("9.8"),
            result=TradeResult.WIN,
            notes="keep legacy annotation",
            tags=["blofin-history:five-h3-1", "pnl-verified"],
        )
    )
    session.commit()
    _apply_five(session, bundle)
    rows = _rows(session)
    assert sum(row.status is JournalTradeStatus.CLOSED for row in rows) == 5
    legacy = next(row for row in rows if row.notes == "keep legacy annotation")
    assert legacy.status is JournalTradeStatus.CANCELLED and legacy.net_pnl is None


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("pnl", "500", "closing_pnl_mismatch"),
        ("fee", "8", "fee_mismatch"),
        ("filledSize", "2", "incomplete_position_history"),
    ],
)
def test_conflicting_order_evidence_does_not_override_blofin_pnl(session, field, value, reason):
    del reason  # the order-side check no longer gates BloFin's figures
    bundle = _five_closes()
    bundle["orders"][0][field] = value
    _apply_five(session, bundle)
    rows = _rows(session)
    btc = next(row for row in rows if row.symbol == "BTCUSDT")
    assert btc.gross_pnl == Decimal("10") and btc.fees == Decimal("0.2")
    assert btc.net_pnl == Decimal("9.8") and btc.exit_reason == "closed"
    assert sum(row.net_pnl is not None for row in rows) == 5


def test_long_matches_price_fee_and_paid_funding_and_ignores_fill_pnl(session: Session) -> None:
    report = _apply(session, _FIXTURE["long"])
    assert report.created == 1  # type: ignore[attr-defined]
    row = _rows(session)[0]
    assert row.source is JournalTradeSource.BLOFIN_DEMO_MANUAL
    assert row.symbol == "BTCUSDT"
    assert row.direction is TradeDirection.LONG
    assert row.status is JournalTradeStatus.CLOSED
    assert row.external_ref == "blofin-demo-history:h-long"
    assert _money(row.size) == Decimal("0.02000000")
    assert row.leverage == Decimal("5")
    assert _money(row.gross_pnl) == Decimal("0.20000000")
    assert _money(row.fees) == Decimal("0.01000000")
    assert _money(row.funding) == Decimal("0.00400000")
    assert _money(row.net_pnl) == Decimal("0.18600000")
    assert row.gross_pnl != Decimal("999")
    assert row.result is TradeResult.WIN
    assert row.planned_stop_price == Decimal("90")
    assert _money(row.planned_risk_amount) == Decimal("0.20000000")
    assert row.planned_targets[0]["price"] == "120"
    assert "pnl-verified" in row.tags
    assert "blofin-order:o-long" in row.tags
    assert row.exit_reason == "closed"


def test_short_stores_a_positive_blofin_fee_as_a_rebate_and_funding_received(
    session: Session,
) -> None:
    # BloFin reports a paid fee as negative, so a positive fee (0.003) is money
    # received: the journal cost is -0.003. fundingFee +0.005 is funding received.
    # realizedPnl 0.208 = price move 0.2 + fee 0.003 + funding 0.005.
    _apply(session, _FIXTURE["short"])
    row = _rows(session)[0]
    assert row.direction is TradeDirection.SHORT
    assert _money(row.gross_pnl) == Decimal("0.20000000")
    assert _money(row.fees) == Decimal("-0.00300000")
    assert _money(row.funding) == Decimal("-0.00500000")
    assert _money(row.net_pnl) == Decimal("0.20800000")
    assert row.planned_stop_price == Decimal("110")
    assert "pnl-verified" in row.tags


def test_partial_closes_update_one_position_row_and_cancel_the_open_tracker(
    session: Session,
) -> None:
    first = _apply(session, _FIXTURE["partial_open"])
    assert first.closed == 1 and first.opens == 1  # type: ignore[attr-defined]
    open_row = next(row for row in _rows(session) if row.status is JournalTradeStatus.OPEN)
    assert open_row.external_ref == "blofin-demo-open:p-part:1792195200000"
    assert _money(open_row.size) == Decimal("0.01000000")
    closed = next(row for row in _rows(session) if row.status is JournalTradeStatus.CLOSED)
    assert closed.exit_reason == "partially_closed"
    assert _money(closed.net_pnl) == Decimal("0.04900000")

    second = _apply(session, _FIXTURE["partial_flat"])
    assert second.created == 0  # type: ignore[attr-defined]
    rows = _rows(session)
    assert len(rows) == 2
    by_ref = {row.external_ref: row for row in rows}
    assert by_ref["blofin-demo-open:p-part:1792195200000"].status is JournalTradeStatus.CANCELLED
    assert by_ref["blofin-demo-open:p-part:1792195200000"].exit_reason == "flat_on_venue"
    assert by_ref["blofin-demo-open:p-part:1792195200000"].net_pnl is None
    later = by_ref["blofin-demo-history:h-part-1"]
    assert _money(later.gross_pnl) == Decimal("0.15000000")
    assert _money(later.funding) == Decimal("0.00200000")
    assert _money(later.net_pnl) == Decimal("0.14500000")
    again = _apply(session, _FIXTURE["partial_flat"])
    assert again.created == 0  # type: ignore[attr-defined]
    assert len(_rows(session)) == 2


def test_rerun_is_idempotent_and_keeps_strategy_grade_and_notes(session: Session) -> None:
    _apply(session, _FIXTURE["long"])
    row = _rows(session)[0]
    original = row.id
    service = JournalTradeService(session, AuditService(session))
    service.annotate(
        original,
        JournalTradeAnnotation(strategy_label="Breakout", grade="A-", notes="Held the plan"),
        organization_id=ORG,
    )
    session.commit()
    again = _apply(session, _FIXTURE["long"])
    assert again.created == 0 and again.updated == 1  # type: ignore[attr-defined]
    rows = _rows(session)
    assert len(rows) == 1
    assert rows[0].id == original
    assert rows[0].strategy_label == "Breakout"
    assert rows[0].notes == "Held the plan"
    assert rows[0].grade == "A-"
    assert _money(rows[0].net_pnl) == Decimal("0.18600000")
    assert func_count(session) == len(rows) + 1


def func_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(JournalTrade)) or 0)


def test_rerun_does_not_rewrite_a_row_whose_history_fell_out_of_the_window(
    session: Session,
) -> None:
    _apply(session, _FIXTURE["long"])
    row = _rows(session)[0]
    row.tags = [*row.tags, "blofin-history:older-than-window"]
    row.net_pnl = Decimal("9")
    session.commit()
    report = _apply(session, _FIXTURE["long"])
    assert report.updated == 0 and report.created == 0  # type: ignore[attr-defined]
    kept = _rows(session)[0]
    assert kept.net_pnl == Decimal("9")
    assert len(_rows(session)) == 1


def test_reconciles_the_stuck_open_manual_demo_row_in_place(session: Session) -> None:
    session.add(
        JournalTrade(
            id=STUCK,
            organization_id=ORG,
            user_id=USER,
            source=JournalTradeSource.MANUAL_DEMO_TEST,
            status=JournalTradeStatus.OPEN,
            symbol="BTCUSDT",
            exchange="BLOFIN_DEMO",
            timeframe="manual",
            direction=TradeDirection.LONG,
            entry_price=Decimal("100"),
            size=Decimal("0.02"),
            result=TradeResult.OPEN,
        )
    )
    session.commit()
    report = _apply(session, _FIXTURE["long"])
    assert report.reconciled == 1 and report.created == 0  # type: ignore[attr-defined]
    rows = _rows(session)
    assert len(rows) == 1
    row = rows[0]
    assert row.id == STUCK
    assert row.source is JournalTradeSource.MANUAL_DEMO_TEST
    assert row.status is JournalTradeStatus.CLOSED
    assert row.external_ref == "blofin-demo-history:h-long"
    assert _money(row.net_pnl) == Decimal("0.18600000")
    service = JournalTradeService(session, AuditService(session))
    tagged = service.annotate(
        STUCK,
        JournalTradeAnnotation(
            strategy_label="Manual catch-up",
            grade="B+",
            notes="Closed on venue",
        ),
        organization_id=ORG,
    )
    assert tagged.strategy_label == "Manual catch-up"
    assert tagged.grade == "B+"
    assert tagged.source is JournalTradeSource.MANUAL_DEMO_TEST


def _daily(session: Session, user_id: uuid.UUID = USER) -> AuthoritativeDailySnapshot:
    return DailyRiskAccounting(
        session,
        RiskSettingsService(session, AuditService(session)),
        clock=lambda: NOW,
    ).sync_from_portfolio(organization_id=ORG, user_id=user_id)


def _loss_limit(session: Session) -> None:
    session.add(
        UserRiskSettings(
            organization_id=ORG,
            user_id=USER,
            daily_loss_limit=Decimal("0.10"),
            timezone="UTC",
        )
    )
    session.commit()


def test_reconciled_close_does_not_move_the_paper_daily_lock(session: Session) -> None:
    """Venue net on a lifecycle row must not change the daily book or the lock."""
    lifecycle = uuid.uuid4()
    _loss_limit(session)
    session.add(
        JournalTrade(
            organization_id=ORG,
            user_id=USER,
            source=JournalTradeSource.MANUAL_DEMO_TEST,
            status=JournalTradeStatus.OPEN,
            symbol="BTCUSDT",
            exchange="BLOFIN_DEMO",
            timeframe="manual",
            direction=TradeDirection.LONG,
            entry_price=Decimal("100"),
            entry_time=NOW,
            size=Decimal("0.02"),
            result=TradeResult.OPEN,
            execution_lifecycle_id=lifecycle,
        )
    )
    session.commit()
    before = _daily(session)
    assert before.daily_locked is False
    assert before.realized_pnl == Decimal("0")
    assert before.trade_count == 1
    assert before.open_exposure_notional == Decimal("2")
    assert (
        paper_loss_cooldown_active(
            session, organization_id=ORG, user_id=USER, seconds=3600, now=NOW
        )
        is False
    )
    assert session.scalar(select(func.count()).select_from(PaperTrade)) == 0

    bundle = copy.deepcopy(_FIXTURE["long"])
    bundle["history"][0]["closeAveragePrice"] = "90"
    # Price move -0.2, fee -0.01 and funding -0.004: BloFin's final result.
    bundle["history"][0]["realizedPnl"] = "-0.214"
    bundle["orders"][-1]["pnl"] = "-0.214"
    bundle["history"][0]["updateTime"] = str(int(NOW.timestamp() * 1000))
    report = _apply(session, bundle)
    assert report.reconciled == 1 and report.created == 0  # type: ignore[attr-defined]

    row = session.get(
        JournalTrade,
        session.scalar(
            select(JournalTrade.id).where(JournalTrade.execution_lifecycle_id == lifecycle)
        ),
    )
    assert row is not None
    assert row.source is JournalTradeSource.MANUAL_DEMO_TEST
    assert row.status is JournalTradeStatus.CLOSED
    assert row.execution_lifecycle_id == lifecycle
    assert row.entry_time is not None
    assert row.entry_time.replace(tzinfo=UTC) == NOW
    assert _money(row.entry_price) == Decimal("100.00000000")
    assert _money(row.size) == Decimal("0.02000000")
    assert row.net_pnl is not None and row.net_pnl <= -before.daily_loss_limit  # type: ignore[operator]
    assert row.external_ref == "blofin-demo-history:h-long"
    assert RECONCILED_TAG in (row.tags or [])

    after = _daily(session)
    assert after.daily_locked is False
    assert after.realized_pnl == before.realized_pnl
    assert after.trade_count == before.trade_count
    assert after.open_exposure_notional == Decimal("0")
    assert after.daily_locked == before.daily_locked
    assert (
        paper_loss_cooldown_active(
            session, organization_id=ORG, user_id=USER, seconds=3600, now=NOW
        )
        is False
    )
    assert session.scalar(select(func.count()).select_from(PaperTrade)) == 0

    stats = JournalStatisticsService(session, max_rows=50).compute(
        organization_id=ORG,
        user_id=USER,
        group_by=JournalStatsGroupBy.EXECUTION_ACTOR,
        filters=JournalStatsFilters(),
    )
    assert stats.overall.trade_count == 1
    assert {bucket.key for bucket in stats.buckets} == {"human"}


def _closed_loss(
    *,
    source: JournalTradeSource,
    symbol: str,
    net: str,
    external_ref: str | None = None,
    tags: list[str] | None = None,
) -> JournalTrade:
    return JournalTrade(
        organization_id=ORG,
        user_id=USER,
        source=source,
        status=JournalTradeStatus.CLOSED,
        symbol=symbol,
        timeframe="manual",
        direction=TradeDirection.LONG,
        entry_time=NOW,
        exit_time=NOW,
        net_pnl=Decimal(net),
        result=TradeResult.LOSS,
        execution_lifecycle_id=uuid.uuid4(),
        external_ref=external_ref,
        tags=tags or [],
    )


def test_closed_reconciled_row_adds_no_open_exposure(session: Session) -> None:
    """A closed history-ref demo test adds nothing to open exposure."""
    closed = _closed_loss(
        source=JournalTradeSource.MANUAL_DEMO_TEST,
        symbol="BTCUSDT",
        net="-1",
        external_ref="blofin-demo-history:stuck",
        tags=[RECONCILED_TAG],
    )
    closed.entry_price = Decimal("100")
    closed.size = Decimal("100")
    session.add(closed)
    session.commit()

    snapshot = _daily(session)
    assert snapshot.open_exposure_notional == Decimal("0")
    assert snapshot.trade_count == 1
    assert (
        check_max_position_size(
            RiskCheckRequest(
                symbol="ETHUSDT",
                direction=TradeDirection.LONG,
                entry_price=Decimal("100"),
                stop_loss=Decimal("90"),
                position_size=Decimal("1"),
                leverage=Decimal("1"),
                account_equity=snapshot.account_equity,
            ),
            RiskLimits(),
            RiskEvaluationContext(open_exposure_notional=snapshot.open_exposure_notional),
        )
        is None
    )

    session.add(
        JournalTrade(
            organization_id=ORG,
            user_id=USER,
            source=JournalTradeSource.MANUAL_DEMO_TEST,
            status=JournalTradeStatus.OPEN,
            symbol="ETHUSDT",
            timeframe="manual",
            direction=TradeDirection.LONG,
            entry_price=Decimal("100"),
            entry_time=NOW,
            size=Decimal("0.02"),
            result=TradeResult.OPEN,
            execution_lifecycle_id=uuid.uuid4(),
        )
    )
    session.commit()
    with_open = _daily(session)
    assert with_open.open_exposure_notional == Decimal("2")
    assert with_open.trade_count == 2


def test_venue_correction_refuses_mirrored_rows(session: Session) -> None:
    """Mirrored rows and history-ref rows reject venue corrections."""
    mirrored = _closed_loss(
        source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
        symbol="BTCUSDT",
        net="1",
        external_ref="blofin-demo-history:mirror",
    )
    reconciled = _closed_loss(
        source=JournalTradeSource.MANUAL_DEMO_TEST,
        symbol="ETHUSDT",
        net="-1",
        external_ref="blofin-demo-history:stuck",
    )
    session.add(mirrored)
    session.add(reconciled)
    session.commit()
    service = JournalTradeService(session, AuditService(session))
    for row in (mirrored, reconciled):
        with pytest.raises(ValidationAppError) as refused:
            service.correct_venue_facts(
                row.id,
                organization_id=ORG,
                actor_user_id=USER,
                reason="client rewrite",
                fields={"net_pnl": Decimal("9")},
            )
        assert refused.value.status_code == 422
        assert refused.value.details["reason"] == "mirror_venue_immutable"
        session.refresh(row)
        assert row.net_pnl != Decimal("9")


def test_generic_update_cannot_clear_a_paper_loss(session: Session) -> None:
    """A client ref or tag must not take a paper loss out of the daily book."""
    _loss_limit(session)
    loss = _closed_loss(source=JournalTradeSource.PAPER_EXECUTION, symbol="BTCUSDT", net="-1")
    session.add(loss)
    session.commit()
    before = _daily(session)
    assert before.daily_locked is True
    assert before.realized_pnl <= Decimal("-0.10")
    assert (
        paper_loss_cooldown_active(
            session, organization_id=ORG, user_id=USER, seconds=3600, now=NOW
        )
        is True
    )

    service = JournalTradeService(session, AuditService(session))
    with pytest.raises(ValidationAppError) as forged_ref:
        service.update(
            loss.id,
            JournalTradeUpdate(external_ref="blofin-demo-history:forged"),
            organization_id=ORG,
        )
    assert forged_ref.value.status_code == 422
    with pytest.raises(ValidationAppError) as forged_tag:
        service.update(
            loss.id,
            JournalTradeUpdate(tags=['x"blofin-reconciled']),
            organization_id=ORG,
        )
    assert forged_tag.value.status_code == 422
    with pytest.raises(ValidationAppError) as cased_ref:
        service.update(
            loss.id,
            JournalTradeUpdate(external_ref=" BLOFIN-DEMO-history:forged"),
            organization_id=ORG,
        )
    assert cased_ref.value.status_code == 422
    with pytest.raises(ValidationAppError) as created:
        service.create(
            JournalTradeCreate(
                source=JournalTradeSource.PAPER_EXECUTION,
                symbol="ETHUSDT",
                timeframe=Timeframe.H1,
                direction=TradeDirection.LONG,
                external_ref=" Blofin-Demo-history:created",
                tags=[" Blofin-note"],
                net_pnl=Decimal("-9"),
                result=TradeResult.LOSS,
            ),
            organization_id=ORG,
            user_id=USER,
        )
    assert created.value.status_code == 422
    with pytest.raises(ValidationAppError) as corrected:
        service.correct_venue_facts(
            loss.id,
            organization_id=ORG,
            actor_user_id=USER,
            reason="client forge",
            fields={"tags": ['x"blofin-reconciled'], "external_ref": " blofin-demo-history:x"},
        )
    assert corrected.value.status_code == 422
    imported = JournalImportService(session, AuditService(session)).import_trades(
        JournalImportRequest(
            mode=JournalImportMode.COMMIT,
            rows=[
                {
                    "symbol": "BTCUSDT",
                    "timeframe": "1h",
                    "direction": "long",
                    "status": "closed",
                    "result": "loss",
                    "net_pnl": "-9",
                    "external_ref": " Blofin-Demo-history:imported",
                    "tags": ['x"blofin-reconciled'],
                }
            ],
        ),
        organization_id=ORG,
        user_id=USER,
    )
    assert imported.committed is False
    assert imported.invalid_count == 1

    loss.tags = ['x"blofin-reconciled']
    loss.external_ref = " BLOFIN-DEMO-history:forged"
    session.commit()
    crafted = _daily(session)
    assert crafted.daily_locked is True
    assert crafted.realized_pnl == before.realized_pnl
    assert (
        paper_loss_cooldown_active(
            session, organization_id=ORG, user_id=USER, seconds=3600, now=NOW
        )
        is True
    )

    session.add(
        _closed_loss(
            source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
            symbol="ETHUSDT",
            net="-5",
            external_ref="blofin-demo-history:mirror",
        )
    )
    session.add(
        _closed_loss(
            source=JournalTradeSource.MANUAL_DEMO_TEST,
            symbol="BCHUSDT",
            net="-5",
            external_ref="blofin-demo-history:stuck-demo-test",
            tags=[RECONCILED_TAG],
        )
    )
    session.commit()
    excluded = _daily(session)
    assert excluded.daily_locked is True
    assert excluded.realized_pnl == before.realized_pnl
    assert (
        paper_loss_cooldown_active(
            session, organization_id=ORG, user_id=USER, seconds=3600, now=NOW
        )
        is True
    )

    session.add(
        _closed_loss(
            source=JournalTradeSource.MANUAL_DEMO_TEST,
            symbol="LTCUSDT",
            net="-3",
            tags=['x"blofin-reconciled'],
        )
    )
    session.commit()
    counted = _daily(session)
    assert counted.realized_pnl == before.realized_pnl + Decimal("-3")
    assert counted.daily_locked is True


def test_other_members_open_match_stays_out_of_the_mirror(session: Session) -> None:
    """The pinned user's mirror must not close or retag another member's row."""
    session.add(User(id=USER_B, email="other@test.example", hashed_password="not-a-real-hash"))
    session.commit()
    session.add(
        UserRiskSettings(
            organization_id=ORG,
            user_id=USER_B,
            daily_loss_limit=Decimal("0.10"),
            timezone="UTC",
        )
    )
    open_match = JournalTrade(
        organization_id=ORG,
        user_id=USER_B,
        source=JournalTradeSource.MANUAL_DEMO_TEST,
        status=JournalTradeStatus.OPEN,
        symbol="BTCUSDT",
        exchange="BLOFIN_DEMO",
        timeframe="manual",
        direction=TradeDirection.LONG,
        entry_price=Decimal("100"),
        entry_time=NOW,
        size=Decimal("0.02"),
        result=TradeResult.OPEN,
        execution_lifecycle_id=uuid.uuid4(),
    )
    tracker = JournalTrade(
        organization_id=ORG,
        user_id=USER_B,
        source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
        status=JournalTradeStatus.OPEN,
        symbol="ETHUSDT",
        timeframe="manual",
        direction=TradeDirection.LONG,
        external_ref="blofin-demo-open:p-other:1792195200000",
        result=TradeResult.OPEN,
    )
    session.add(open_match)
    session.add(tracker)
    session.add(
        JournalTrade(
            organization_id=ORG,
            user_id=USER_B,
            source=JournalTradeSource.PAPER_EXECUTION,
            status=JournalTradeStatus.CLOSED,
            symbol="LTCUSDT",
            timeframe="manual",
            direction=TradeDirection.LONG,
            entry_time=NOW,
            exit_time=NOW,
            net_pnl=Decimal("-1"),
            result=TradeResult.LOSS,
            execution_lifecycle_id=uuid.uuid4(),
        )
    )
    session.commit()
    before = _daily(session, USER_B)
    assert before.daily_locked is True
    assert before.realized_pnl == Decimal("-1")
    assert before.open_exposure_notional == Decimal("2")
    assert before.trade_count == 2

    report = _apply(session, _FIXTURE["long"])
    assert report.reconciled == 0 and report.created == 1  # type: ignore[attr-defined]
    session.refresh(open_match)
    session.refresh(tracker)
    assert open_match.status is JournalTradeStatus.OPEN
    assert open_match.external_ref is None
    assert open_match.net_pnl is None
    assert RECONCILED_TAG not in (open_match.tags or [])
    assert open_match.user_id == USER_B
    assert tracker.status is JournalTradeStatus.OPEN
    assert tracker.exit_reason != "flat_on_venue"
    assert tracker.user_id == USER_B
    after = _daily(session, USER_B)
    assert after.daily_locked is True
    assert after.realized_pnl == before.realized_pnl
    assert after.open_exposure_notional == before.open_exposure_notional
    assert after.trade_count == before.trade_count
    assert (
        paper_loss_cooldown_active(
            session, organization_id=ORG, user_id=USER_B, seconds=3600, now=NOW
        )
        is True
    )
    created = next(row for row in _rows(session) if row.user_id == USER)
    assert created.id != open_match.id
    assert created.source is JournalTradeSource.BLOFIN_DEMO_MANUAL

    record_mirror_cycle(session, organization_id=ORG, user_id=USER, outcome="ok")
    session.add(
        JournalTrade(
            organization_id=ORG,
            user_id=USER_B,
            source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
            status=JournalTradeStatus.CLOSED,
            symbol="BCHUSDT",
            timeframe="manual",
            direction=TradeDirection.LONG,
            external_ref="blofin-demo-history:other-member",
            result=TradeResult.LOSS,
            net_pnl=Decimal("-4"),
            tags=["pnl-unverified"],
        )
    )
    session.commit()
    owner = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(
        owner,
        session=session,
        tenant=TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER),
        settings=_settings(),
    )
    assert owner.performance.manual_mirror_status == "ready"
    assert owner.performance.trade_count == 1
    other = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(
        other,
        session=session,
        tenant=TenantContext(USER_B, ORG, "other@test.example", MembershipRole.TRADER),
        settings=_settings(),
    )
    assert other.performance.manual_mirror_status == "withheld"
    assert other.performance.realized_pnl is None
    still = _daily(session, USER_B)
    assert still.realized_pnl == before.realized_pnl
    assert still.daily_locked is True


def test_ambiguous_manual_rows_are_not_duplicated(session: Session) -> None:
    for suffix in ("a", "b"):
        session.add(
            JournalTrade(
                organization_id=ORG,
                user_id=USER,
                source=JournalTradeSource.MANUAL,
                status=JournalTradeStatus.OPEN,
                symbol="BTC-USDT",
                exchange=None,
                timeframe="manual",
                direction=TradeDirection.LONG,
                entry_price=Decimal("100"),
                size=Decimal("0.02"),
                result=TradeResult.OPEN,
                notes=suffix,
            )
        )
    session.commit()
    report = _apply(session, _FIXTURE["long"])
    assert report.created == 0 and report.reconciled == 0  # type: ignore[attr-defined]
    rows = _rows(session)
    assert len(rows) == 2
    assert all(row.status is JournalTradeStatus.OPEN for row in rows)
    assert all(row.external_ref is None for row in rows)
    cycle = session.scalar(
        select(JournalTrade).where(JournalTrade.external_ref == "blofin-demo-mirror-cycle")
    )
    assert cycle is not None and cycle.tags == ["mirror-cycle:incomplete"]
    tenant = TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER)
    held = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(held, session=session, tenant=tenant, settings=_settings())
    assert held.performance.manual_mirror_status == "withheld"
    assert held.performance.win_rate is None
    assert held.performance.realized_pnl is None


def test_flag_off_does_not_read_or_write(session: Session) -> None:
    client = _Client(_paths(_FIXTURE["long"]))
    report = BloFinDemoManualMirror(client, now=NOW).apply(
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(blofin_demo_manual_mirror_enabled=False),
    )
    session.commit()
    assert report.skipped_flag is True
    assert client.calls == []
    assert _rows(session) == []


def test_real_trading_and_non_paper_modes_are_refused(session: Session) -> None:
    client = _Client(_paths(_FIXTURE["long"]))
    mirror = BloFinDemoManualMirror(client, now=NOW)
    forced = Settings.model_construct(
        enable_real_trading=True,
        execution_mode=ExecutionMode.PAPER,
        blofin_demo_manual_mirror_enabled=True,
    )
    with pytest.raises(ExchangeDemoInactiveError):
        mirror.apply(
            session,
            organization_id=ORG,
            user_id=USER,
            settings=forced,
        )
    with pytest.raises(ExchangeDemoInactiveError):
        mirror.apply(
            session,
            organization_id=ORG,
            user_id=USER,
            settings=_settings(execution_mode="read_only"),
        )
    assert client.calls == []


def test_incomplete_history_cursor_writes_nothing(session: Session) -> None:
    bundle = _paths(_FIXTURE["long"])
    bundle["/api/v1/account/positions-history"] = [{"historyId": ""}]
    client = _Client(bundle)
    with pytest.raises(MirrorReadError):
        BloFinDemoManualMirror(client, now=NOW).apply(
            session,
            organization_id=ORG,
            user_id=USER,
            settings=_settings(),
        )
    session.commit()
    assert _rows(session) == []


def test_realized_pnl_is_stored_as_net_and_a_paid_fee_as_cost() -> None:
    # realizedPnl is BloFin's final result; a paid fee arrives negative.
    # Price matching is diagnostic only; BloFin's own figures are stored.
    eth = _drafts(_FIXTURE["eth_net"]["history"]).closed[0]  # type: ignore[attr-defined]
    assert eth.price_matches is True  # 0.7 price move - 0.190536 fee, no funding
    assert eth.net_pnl == Decimal("0.509464") and eth.fees == Decimal("0.190536")
    assert eth.funding == Decimal("0") and eth.gross_pnl == Decimal("0.7")
    assert eth.size == Decimal("1") and eth.result is TradeResult.WIN
    bch = _drafts(_FIXTURE["bch_mismatch"]["history"]).closed[0]  # type: ignore[attr-defined]
    assert bch.price_matches is False  # the short's price move is +8.7
    assert bch.net_pnl == Decimal("-9.2472") and bch.fees == Decimal("0.5472")
    assert bch.gross_pnl == Decimal("-8.7") and bch.result is TradeResult.LOSS
    assert bch.size == Decimal("2.9")  # closePositions is coins, not contracts
    assert bch.direction is TradeDirection.SHORT


def test_real_blofin_tao_short_is_stored_with_blofin_net_fee_and_funding() -> None:
    """BloFin demo TAO short, checked 2026-11-25: 180 coins, 178.72 -> 174.40.

    realizedPnl 734.332363721 = price move 777.60 + fee -38.13696 + funding
    bill fundingFee -5.130676279. Times are synthetic; the figures are BloFin's.
    """
    opened = NOW - timedelta(days=2)
    row = {
        "historyId": "tao-h",
        "positionId": "tao-p",
        "instId": "TAO-USDT",
        "side": "sell",
        "positionSide": "short",
        "closePositions": "180",
        "maxPositions": "180",
        "openAveragePrice": "178.72",
        "closeAveragePrice": "174.40",
        "createTime": _ms(opened),
        "updateTime": _ms(opened + timedelta(days=1)),
        "leverage": "10",
        "realizedPnl": "734.332363721",
        "fee": "-38.13696",
    }
    bill = {
        "billId": "tao-funding",
        "instId": "TAO-USDT",
        "fundingFee": "-5.130676279",
        "fundingTime": _ms(opened + timedelta(hours=8)),
    }
    built = _drafts(
        [row],
        instruments=[{"instId": "TAO-USDT", "contractValue": "0.1", "settleCurrency": "USDT"}],
        funding=[bill],
    )
    [draft] = built.closed  # type: ignore[attr-defined]
    assert draft.direction is TradeDirection.SHORT
    assert draft.price_matches is True
    assert draft.verified is True and draft.exit_reason == "closed"
    assert draft.size == Decimal("180")  # coins; contractValue does not scale it
    assert draft.net_pnl == Decimal("734.33236372")
    assert draft.fees == Decimal("38.13696")
    assert draft.funding == Decimal("5.13067628")
    assert draft.gross_pnl == Decimal("777.6")
    assert draft.net_pnl == draft.gross_pnl - draft.fees - draft.funding
    assert draft.result is TradeResult.WIN


def test_annotation_rejects_other_sources_and_a_bad_grade(session: Session) -> None:
    _apply(session, _FIXTURE["long"])
    mirrored = _rows(session)[0]
    paper = JournalTrade(
        organization_id=ORG,
        user_id=USER,
        source=JournalTradeSource.PAPER_EXECUTION,
        status=JournalTradeStatus.CLOSED,
        symbol="BTCUSDT",
        timeframe="manual",
        direction=TradeDirection.LONG,
    )
    session.add(paper)
    session.commit()
    service = JournalTradeService(session, AuditService(session))
    with pytest.raises(ValidationAppError) as blocked:
        service.annotate(paper.id, JournalTradeAnnotation(grade="A"), organization_id=ORG)
    assert blocked.value.details["reason"] == "annotation_source"
    with pytest.raises(ValidationAppError) as invalid:
        service.annotate(mirrored.id, JournalTradeAnnotation(grade="Z"), organization_id=ORG)
    assert invalid.value.details["reason"] == "invalid_grade"
    cleared = service.annotate(
        mirrored.id,
        JournalTradeAnnotation(strategy_label="", grade="", notes=""),
        organization_id=ORG,
    )
    assert cleared.strategy_label is None
    assert cleared.grade is None
    assert cleared.notes is None


def test_annotation_grade_does_not_change_headline_or_statistics(session: Session) -> None:
    assert_stats_projection_excludes_annotation_grade()
    assert without_annotation_grade(["pnl-verified", "grade:A+", "not-a-grade"]) == [
        "pnl-verified",
        "not-a-grade",
    ]
    tenant = TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER)
    _apply(session, _FIXTURE["long"])
    mirrored = _rows(session)[0]
    before = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(before, session=session, tenant=tenant, settings=_settings())
    JournalTradeService(session, AuditService(session)).annotate(
        mirrored.id,
        JournalTradeAnnotation(grade="F", notes="<img src=x onerror=alert(1)> **bold**"),
        organization_id=ORG,
    )
    after = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(after, session=session, tenant=tenant, settings=_settings())
    assert after.performance.model_dump() == before.performance.model_dump()
    assert mirrored.grade == "F"
    root = Path(__file__).resolve().parents[1] / "src" / "app" / "services"
    scoring = [
        root / "analytics" / "discipline_score.py",
        root / "strategy_quality" / "service.py",
        root / "strategy_quality" / "scoring.py",
        root / "learning_analytics" / "service.py",
        root / "learning_analytics" / "scoring.py",
        root / "journal_statistics_service.py",
    ]
    for path in scoring:
        text = path.read_text()
        assert "grade_from_tags" not in text
        assert "grade:" not in text


def test_annotation_allows_a_reconciled_manual_row(session: Session) -> None:
    reconciled = JournalTrade(
        organization_id=ORG,
        user_id=USER,
        source=JournalTradeSource.MANUAL,
        status=JournalTradeStatus.CLOSED,
        symbol="BTCUSDT",
        timeframe="manual",
        direction=TradeDirection.LONG,
        external_ref="blofin-demo-history:h-reconciled",
    )
    plain = JournalTrade(
        organization_id=ORG,
        user_id=USER,
        source=JournalTradeSource.MANUAL,
        status=JournalTradeStatus.OPEN,
        symbol="ETHUSDT",
        timeframe="manual",
        direction=TradeDirection.LONG,
    )
    session.add_all([reconciled, plain])
    session.commit()
    service = JournalTradeService(session, AuditService(session))
    tagged = service.annotate(
        reconciled.id,
        JournalTradeAnnotation(strategy_label="Breakout", grade="B+"),
        organization_id=ORG,
    )
    assert tagged.strategy_label == "Breakout"
    assert tagged.grade == "B+"
    with pytest.raises(ValidationAppError) as blocked:
        service.annotate(plain.id, JournalTradeAnnotation(grade="A"), organization_id=ORG)
    assert blocked.value.details["reason"] == "annotation_source"


def test_dashboard_publishes_verified_subset_with_unresolved_count(
    session: Session,
) -> None:
    tenant = TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER)
    off = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(
        off,
        session=session,
        tenant=tenant,
        settings=_settings(blofin_demo_manual_mirror_enabled=False),
    )
    assert off.performance.manual_mirror_status == "disabled"
    assert "fillPnl" in off.performance.manual_mirror_reason
    assert off.performance.win_rate is None

    empty = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(empty, session=session, tenant=tenant, settings=_settings())
    assert empty.performance.manual_mirror_status == "withheld"
    assert empty.performance.trade_count is None
    assert empty.performance.win_rate is None
    assert empty.performance.realized_pnl is None
    record_mirror_cycle(session, organization_id=ORG, user_id=USER, outcome="ok")
    session.commit()
    quiet = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(quiet, session=session, tenant=tenant, settings=_settings())
    assert quiet.performance.manual_mirror_status == "ready"
    assert quiet.performance.trade_count == 0
    assert quiet.performance.mirror_trade_coverage == "0 of 0 trades verified"
    assert quiet.performance.realized_pnl == Decimal("0")

    _apply(session, _FIXTURE["long"])
    ready = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(ready, session=session, tenant=tenant, settings=_settings())
    assert ready.performance.manual_mirror_status == "ready"
    assert ready.performance.pnl_method == METHOD
    assert ready.performance.trade_count == 1
    assert ready.performance.wins == 1
    assert ready.performance.losses == 0
    assert ready.performance.win_rate == Decimal("1.0000")
    assert ready.performance.realized_pnl == Decimal("0.18600000")
    assert ready.performance.average_r == Decimal("0.9300")

    session.add(
        JournalTrade(
            organization_id=ORG,
            user_id=USER,
            source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
            status=JournalTradeStatus.CLOSED,
            symbol="ETHUSDT",
            timeframe="manual",
            direction=TradeDirection.LONG,
            result=TradeResult.OPEN,
            tags=["pnl-unverified"],
            external_ref="blofin-demo-history:unverified",
        )
    )
    session.commit()
    held = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(held, session=session, tenant=tenant, settings=_settings())
    assert held.performance.manual_mirror_status == "ready"
    assert held.performance.win_rate == Decimal("1")
    assert held.performance.realized_pnl == Decimal("0.186")
    assert held.performance.trade_count == 1
    assert held.performance.unresolved_round_trips == 1
    assert "unreconciled trades excluded" in held.performance.manual_mirror_reason


def test_create_and_generic_update_cannot_change_mirror_economics(session: Session) -> None:
    service = JournalTradeService(session, AuditService(session))
    with pytest.raises(ValidationAppError) as created:
        service.create(
            JournalTradeCreate(
                source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
                symbol="BTCUSDT",
                timeframe=Timeframe.M15,
                direction=TradeDirection.LONG,
                tags=["pnl-verified"],
                net_pnl=Decimal("1"),
                result=TradeResult.WIN,
            ),
            organization_id=ORG,
            user_id=USER,
        )
    assert created.value.details["reason"] == "mirror_source_immutable"
    _apply(session, _FIXTURE["long"])
    mirrored = _rows(session)[0]
    with pytest.raises(ValidationAppError) as edited:
        service.update(
            mirrored.id,
            JournalTradeUpdate(net_pnl=Decimal("5"), tags=["pnl-verified", "grade:A"]),
            organization_id=ORG,
        )
    assert edited.value.details["reason"] == "mirror_venue_immutable"
    tagged = service.annotate(
        mirrored.id,
        JournalTradeAnnotation(strategy_label="Breakout"),
        organization_id=ORG,
    )
    assert tagged.strategy_label == "Breakout"
    assert tagged.net_pnl == Decimal("0.18600000")


def test_extra_history_tag_cannot_freeze_the_next_recompute(session: Session) -> None:
    service = JournalTradeService(session, AuditService(session))
    _apply(session, _FIXTURE["long"])
    mirrored = _rows(session)[0]
    extra = [*(mirrored.tags or []), "blofin-history:not-in-the-fetch"]
    with pytest.raises(ValidationAppError) as edited:
        service.update(mirrored.id, JournalTradeUpdate(tags=extra), organization_id=ORG)
    assert edited.value.details["reason"] == "mirror_tag_immutable"
    session.refresh(mirrored)
    assert "blofin-history:not-in-the-fetch" not in (mirrored.tags or [])
    mirrored.net_pnl = Decimal("9")
    session.commit()
    _apply(session, _FIXTURE["long"])
    session.refresh(mirrored)
    assert mirrored.net_pnl == Decimal("0.18600000")


def test_publish_ignores_a_hand_written_verified_net(session: Session) -> None:
    session.add(
        JournalTrade(
            organization_id=ORG,
            user_id=USER,
            source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
            status=JournalTradeStatus.CLOSED,
            symbol="BTCUSDT",
            timeframe="manual",
            direction=TradeDirection.LONG,
            external_ref="blofin-demo-history:forged",
            entry_price=Decimal("1"),
            exit_price=Decimal("2"),
            size=Decimal("1"),
            fees=Decimal("0"),
            funding=Decimal("0"),
            gross_pnl=Decimal("999"),
            net_pnl=Decimal("999"),
            result=TradeResult.WIN,
            tags=["pnl-verified"],
        )
    )
    session.commit()
    tenant = TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER)
    held = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(held, session=session, tenant=tenant, settings=_settings())
    assert held.performance.manual_mirror_status == "withheld"
    assert held.performance.realized_pnl is None
    assert held.performance.win_rate is None


def test_failed_cycle_preserves_saved_verified_subset(session: Session) -> None:
    _apply(session, _FIXTURE["long"])
    record_mirror_cycle(session, organization_id=ORG, user_id=USER, outcome="failed")
    session.commit()
    tenant = TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER)
    held = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(held, session=session, tenant=tenant, settings=_settings())
    assert held.performance.manual_mirror_status == "ready"
    assert held.performance.trade_count == 1
    assert "Latest mirror read incomplete" in held.performance.manual_mirror_reason


def test_capped_fills_keep_positions_history_pnl(session: Session) -> None:
    bundle = _paths(_FIXTURE["long"])
    bundle["/api/v1/trade/fills-history"] = [
        {
            "tradeId": f"t{index}",
            "instId": "BTC-USDT",
            "ts": "1792195205000",
            "orderId": "o-long",
            "fillPnl": "999",
        }
        for index in range(100)
    ]
    client = _Client(bundle)
    report = BloFinDemoManualMirror(client, now=NOW).apply(
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(blofin_demo_manual_mirror_max_pages=1),
    )
    session.commit()
    assert report.capped_endpoints == ("/api/v1/trade/fills-history",)
    assert report.next_cursor is None
    row = _rows(session)[0]
    assert row.external_ref == "blofin-demo-history:h-long"
    # Fills never feed P&L, so a capped fills read keeps BloFin's figures.
    assert _money(row.net_pnl) == Decimal("0.18600000")
    assert "pnl-verified" in (row.tags or [])
    cycle = session.scalar(
        select(JournalTrade).where(JournalTrade.external_ref == "blofin-demo-mirror-cycle")
    )
    assert cycle is not None
    assert cycle.tags == ["mirror-cycle:page-cap"]
    tenant = TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER)
    held = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(held, session=session, tenant=tenant, settings=_settings())
    assert held.performance.manual_mirror_status == "ready"
    assert "Latest mirror read incomplete" in held.performance.manual_mirror_reason
    assert held.performance.realized_pnl == Decimal("0.186")


def test_cycle_marker_cannot_be_rewritten_or_deleted(session: Session) -> None:
    _apply(session, _FIXTURE["long"])
    service = JournalTradeService(session, AuditService(session))
    cycle = session.scalar(
        select(JournalTrade).where(JournalTrade.external_ref == "blofin-demo-mirror-cycle")
    )
    assert cycle is not None
    with pytest.raises(ValidationAppError) as rewritten:
        service.update(
            cycle.id,
            JournalTradeUpdate(tags=["mirror-cycle:failed"]),
            organization_id=ORG,
        )
    assert rewritten.value.details["reason"] == "mirror_cycle_immutable"
    with pytest.raises(ValidationAppError) as tagged:
        service.annotate(
            cycle.id,
            JournalTradeAnnotation(strategy_label="Nope", grade="A", notes="no"),
            organization_id=ORG,
        )
    assert tagged.value.details["reason"] == "mirror_cycle_immutable"
    session.refresh(cycle)
    assert cycle.strategy_label != "Nope"
    assert cycle.notes != "no"
    assert cycle.tags == ["mirror-cycle:ok"]
    with pytest.raises(ValidationAppError) as deleted:
        service.delete(cycle.id, organization_id=ORG)
    assert deleted.value.details["reason"] == "mirror_cycle_immutable"
    session.refresh(cycle)
    assert cycle.tags == ["mirror-cycle:ok"]
    cycle.tags = []
    session.commit()
    tenant = TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER)
    held = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(held, session=session, tenant=tenant, settings=_settings())
    assert held.performance.manual_mirror_status == "ready"
    assert held.performance.realized_pnl == Decimal("0.186")
    assert "Latest mirror read incomplete" in held.performance.manual_mirror_reason


def test_equal_close_times_leave_funding_unknown() -> None:
    base = dict(_FIXTURE["long"]["history"][0])
    second = dict(base)
    second["historyId"] = "h-same-close"
    second["closePositions"] = "0.01"
    second["maxPositions"] = "0.02"
    second["realizedPnl"] = "0.09"  # price move 0.1 + fee -0.01
    built = _drafts([base, second], funding=_FIXTURE["long"]["funding"])
    closed = built.closed  # type: ignore[attr-defined]
    assert len(closed) == 1
    assert all(draft.funding is None for draft in closed)
    # BloFin's net (0.186 + 0.09) is kept; with funding unknown, gross is net + fees.
    assert all(draft.net_pnl == Decimal("0.276") for draft in closed)
    assert all(draft.fees == Decimal("0.02") for draft in closed)
    assert all(draft.gross_pnl == Decimal("0.296") for draft in closed)


def test_touching_positions_do_not_assign_a_shared_funding_bill() -> None:
    left = dict(_FIXTURE["long"]["history"][0])
    left["positionId"] = "p-left"
    left["historyId"] = "h-left"
    left["updateTime"] = "1792224000000"
    right = dict(left)
    right["positionId"] = "p-right"
    right["historyId"] = "h-right"
    right["createTime"] = "1792224000000"
    right["updateTime"] = "1792238400000"
    funding = [
        {
            "billId": "b-touch",
            "instId": "BTC-USDT",
            "fundingFee": "-0.004",
            "fundingTime": "1792224000000",
        }
    ]
    built = _drafts([left, right], funding=funding)
    closed = built.closed  # type: ignore[attr-defined]
    assert len(closed) == 2
    assert {draft.position_id for draft in closed} == {"p-left", "p-right"}
    assert all(draft.funding is None for draft in closed)


def test_unparsed_history_and_funding_withhold_and_a_duplicate_does_not(
    session: Session,
) -> None:
    broken = dict(_FIXTURE["long"])
    broken["history"] = [{"historyId": "", "side": "buy"}, *_FIXTURE["long"]["history"]]
    _apply(session, broken)
    row = _rows(session)[0]
    assert row.net_pnl is None
    cycle = session.scalar(
        select(JournalTrade).where(JournalTrade.external_ref == "blofin-demo-mirror-cycle")
    )
    assert cycle is not None
    assert cycle.tags == ["mirror-cycle:incomplete"]
    tenant = TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER)
    held = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(held, session=session, tenant=tenant, settings=_settings())
    assert held.performance.manual_mirror_status == "withheld"

    session.delete(cycle)
    for trade in _rows(session):
        session.delete(trade)
    session.commit()
    duplicate = dict(_FIXTURE["long"])
    duplicate["history"] = [*_FIXTURE["long"]["history"], dict(_FIXTURE["long"]["history"][0])]
    _apply(session, duplicate)
    verified = _rows(session)[0]
    assert verified.net_pnl is not None
    cycle = session.scalar(
        select(JournalTrade).where(JournalTrade.external_ref == "blofin-demo-mirror-cycle")
    )
    assert cycle is not None and cycle.tags == ["mirror-cycle:ok"]

    bad_fee = dict(_FIXTURE["long"])
    bad_fee["funding"] = [
        {
            "billId": "b-bad",
            "instId": "BTC-USDT",
            "fundingFee": 0.004,
            "fundingTime": "1792224000000",
        }
    ]
    _apply(session, bad_fee)
    # An unparsed funding bill makes funding unknown, not BloFin's P&L.
    assert _rows(session)[0].funding is None
    assert _money(_rows(session)[0].net_pnl) == Decimal("0.18600000")
    assert _money(_rows(session)[0].gross_pnl) == Decimal("0.19600000")
    session.refresh(cycle)
    assert cycle.tags == ["mirror-cycle:incomplete"]


def test_closed_mirror_row_cannot_be_deleted_and_a_bad_position_is_not_flat(
    session: Session,
) -> None:
    _apply(session, _FIXTURE["partial_open"])
    service = JournalTradeService(session, AuditService(session))
    closed = next(row for row in _rows(session) if row.status is JournalTradeStatus.CLOSED)
    tracker = next(row for row in _rows(session) if row.status is JournalTradeStatus.OPEN)
    with pytest.raises(ValidationAppError) as blocked:
        service.delete(closed.id, organization_id=ORG)
    assert blocked.value.details["reason"] == "mirror_row_immutable"
    session.refresh(closed)
    assert closed.status is JournalTradeStatus.CLOSED
    bundle = _paths(_FIXTURE["partial_open"])
    bundle["positions"] = [{"positionId": 1}]
    BloFinDemoManualMirror(_Client(bundle), now=NOW).apply(
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(),
    )
    session.commit()
    session.refresh(tracker)
    assert tracker.status is JournalTradeStatus.OPEN
    assert tracker.exit_reason != "flat_on_venue"


def test_non_dict_position_keeps_the_open_tracker(session: Session) -> None:
    _apply(session, _FIXTURE["partial_open"])
    tracker = next(row for row in _rows(session) if row.status is JournalTradeStatus.OPEN)
    bundle = _paths(_FIXTURE["partial_open"])
    bundle["positions"] = ["not-a-position"]
    BloFinDemoManualMirror(_Client(bundle), now=NOW).apply(
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(),
    )
    session.commit()
    session.refresh(tracker)
    assert tracker.status is JournalTradeStatus.OPEN
    assert tracker.exit_reason != "flat_on_venue"
    cycle = session.scalar(
        select(JournalTrade).where(JournalTrade.external_ref == "blofin-demo-mirror-cycle")
    )
    assert cycle is not None and cycle.tags == ["mirror-cycle:incomplete"]
    bundle["positions"] = _FIXTURE["partial_open"]["positions"]
    bundle["/api/v1/market/instruments"] = ["not-an-instrument", *_FIXTURE["instruments"]]
    client = _Client(bundle)

    def request(method: str, path: str, **kwargs: object) -> list[object]:
        if path == "/api/v1/market/instruments":
            return bundle["/api/v1/market/instruments"]
        return _Client.request(client, method, path, **kwargs)

    client.request = request  # type: ignore[method-assign]
    BloFinDemoManualMirror(client, now=NOW).apply(
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(),
    )
    session.commit()
    session.refresh(cycle)
    assert cycle.tags == ["mirror-cycle:incomplete"]


def test_conflicting_instrument_metadata_marks_the_cycle_incomplete(session: Session) -> None:
    bundle = _paths(_FIXTURE["long"])
    bundle["/api/v1/market/instruments"] = [
        *_FIXTURE["instruments"],
        {"instId": "BTC-USDT", "contractValue": "1", "settleCurrency": "USDT"},
    ]
    BloFinDemoManualMirror(_Client(bundle), now=NOW).apply(
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(),
    )
    session.commit()
    # Contract metadata never feeds P&L; BloFin's realizedPnl and fee stand.
    assert _money(_rows(session)[0].net_pnl) == Decimal("0.18600000")
    cycle = session.scalar(
        select(JournalTrade).where(JournalTrade.external_ref == "blofin-demo-mirror-cycle")
    )
    assert cycle is not None and cycle.tags == ["mirror-cycle:incomplete"]


def test_strategy_group_uses_the_hand_label_only_for_mirrored_rows() -> None:
    strategy = uuid.uuid4()
    assert strategy_group_key(
        source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
        strategy_id=strategy,
        strategy_label="ignored",
    ) == str(strategy)
    assert (
        strategy_group_key(
            source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
            strategy_id=None,
            strategy_label=" Breakout ",
        )
        == "Breakout"
    )
    assert (
        strategy_group_key(
            source=JournalTradeSource.MANUAL,
            strategy_id=None,
            strategy_label="Breakout",
        )
        is None
    )


def test_readonly_client_allows_positions_history_get_and_refuses_writes() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        return httpx.Response(200, json={"code": "0", "msg": "", "data": []})

    client = BloFinReadOnlyClient(
        base_url="https://demo-trading-openapi.blofin.com",
        api_key="fixture-key",
        api_secret="fixture-secret",
        api_passphrase="fixture-passphrase",
        transport=httpx.MockTransport(handler),
        max_retries=0,
    )
    assert (
        client.request(
            "GET",
            "/api/v1/account/positions-history",
            params={"begin": "1", "end": "2", "limit": "100"},
            signed=True,
        )
        == []
    )
    assert seen == ["GET /api/v1/account/positions-history"]
    with pytest.raises(ExchangeDemoInactiveError):
        client.request("POST", "/api/v1/trade/order", body={"instId": "BTC-USDT"})
    with pytest.raises(ExchangeDemoInactiveError):
        client.request("POST", "/api/v1/account/positions-history", params={"limit": "1"})
    assert seen == ["GET /api/v1/account/positions-history"]


# --- positions-history rows without ``side`` (PR #353, Griller B1/B2) ---------

_T = 1792195200000
_H = 3_600_000


def _net_row(**extra: object) -> dict[str, object]:
    row: dict[str, object] = {
        "instId": "BTC-USDT",
        "positionSide": "net",
        "createTime": str(_T),
        "updateTime": str(_T + _H),
    }
    row.update(extra)
    return row


def _fill(ts: int, side: str, **extra: object) -> dict[str, object]:
    return {"instId": "BTC-USDT", "ts": str(ts), "side": side, **extra}


def test_side_falls_back_to_long_and_short_position_side() -> None:
    assert _opening_side({"positionSide": "long"}, None) == "buy"
    assert _opening_side({"positionSide": "short"}, None) == "sell"
    assert _opening_side({"positionSide": "long", "side": "sell"}, None) == "sell"
    assert _opening_side({"positionSide": "weird"}, [_fill(_T, "buy")]) is None


def test_unknown_position_side_is_never_treated_as_net() -> None:
    # A qualifying opening fill exists; only the unknown positionSide stops it.
    fills = [_fill(_T, "buy")]
    assert _opening_side(_net_row(), fills) == "buy"
    for odd in ("weird", "both", "LONG"):
        assert _opening_side_reason(_net_row(positionSide=odd), fills) == (
            None,
            "unknown_position_side",
        )


def test_skip_reason_codes_for_net_rows() -> None:
    assert _opening_side_reason(_net_row(), [_fill(_T, "buy")]) == ("buy", None)
    both = [_fill(_T, "buy"), _fill(_T, "sell")]
    assert _opening_side_reason(_net_row(), both) == (None, "ambiguous_both_sides")
    assert _opening_side_reason(_net_row(), [_fill(_T + _H, "sell")]) == (None, "no_opening_fill")
    assert _opening_side_reason(_net_row(), None) == (None, "no_opening_fill")
    long_win = {"openAveragePrice": "100", "closeAveragePrice": "110", "realizedPnl": "10"}
    assert _opening_side_reason(_net_row(**long_win), [_fill(_T, "sell")]) == (
        None,
        "pnl_direction_conflict",
    )


def test_net_side_is_the_opening_fill_at_create_time() -> None:
    assert _opening_side(_net_row(), [_fill(_T, "buy"), _fill(_T + _H, "sell")]) == "buy"
    assert _opening_side(_net_row(), [_fill(_T + 1, "sell")]) == "sell"


def test_close_two_seconds_before_a_new_open_never_returns_the_close_side() -> None:
    marked = [_fill(_T - 2000, "sell", fillPnl="3.1"), _fill(_T, "buy"), _fill(_T + _H, "sell")]
    assert _opening_side(_net_row(), marked) == "buy"
    unmarked = [_fill(_T - 2000, "sell"), _fill(_T, "buy"), _fill(_T + _H, "sell")]
    assert _opening_side(_net_row(), unmarked) is None


def test_same_ms_close_and_open_do_not_depend_on_list_order() -> None:
    close = _fill(_T, "sell", fillPnl="-1.5")
    open_ = _fill(_T, "buy", fillPnl="0")
    assert _opening_side(_net_row(), [close, open_]) == "buy"
    assert _opening_side(_net_row(), [open_, close]) == "buy"
    bare = [_fill(_T, "sell"), _fill(_T, "buy")]
    assert _opening_side(_net_row(), bare) is None
    assert _opening_side(_net_row(), list(reversed(bare))) is None


def test_missing_opening_fill_skips_instead_of_using_a_close() -> None:
    assert _opening_side(_net_row(), [_fill(_T + _H, "sell")]) is None
    assert _opening_side(_net_row(), [_fill(_T + _H // 2, "sell"), _fill(_T + _H, "sell")]) is None
    assert _opening_side(_net_row(), [_fill(_T, "sell", fillPnl="5.2")]) is None
    assert _opening_side(_net_row(), []) is None
    assert _opening_side(_net_row(), None) is None


def test_opening_fill_window_is_plus_minus_five_seconds() -> None:
    assert _opening_side(_net_row(), [_fill(_T - 5000, "buy")]) == "buy"
    assert _opening_side(_net_row(), [_fill(_T + 5000, "buy")]) == "buy"
    assert _opening_side(_net_row(), [_fill(_T - 5001, "buy")]) is None
    assert _opening_side(_net_row(), [_fill(_T + 5001, "buy")]) is None
    assert _opening_side(_net_row(), [_fill(_T - 3_600_000, "buy")]) is None


def test_other_instrument_fills_are_ignored() -> None:
    other = {"instId": "ETH-USDT", "ts": str(_T), "side": "sell"}
    assert _opening_side(_net_row(), [other]) is None
    assert _opening_side(_net_row(), [other, _fill(_T + 1, "buy")]) == "buy"


def test_price_move_and_realized_pnl_must_agree_with_the_fill() -> None:
    long_win = {"openAveragePrice": "100", "closeAveragePrice": "110", "realizedPnl": "0.2"}
    assert _opening_side(_net_row(**long_win), [_fill(_T, "buy")]) == "buy"
    assert _opening_side(_net_row(**long_win), [_fill(_T, "sell")]) is None
    short_win = {"openAveragePrice": "110", "closeAveragePrice": "100", "realizedPnl": "0.2"}
    assert _opening_side(_net_row(**short_win), [_fill(_T, "sell")]) == "sell"
    assert _opening_side(_net_row(**short_win), [_fill(_T, "buy")]) is None
    flat = {"openAveragePrice": "100", "closeAveragePrice": "100", "realizedPnl": "0"}
    assert _opening_side(_net_row(**flat), [_fill(_T, "sell")]) == "sell"


def _net_long_bundle(fills: list[dict[str, object]]) -> dict[str, object]:
    bundle = copy.deepcopy(_FIXTURE["long"])
    row = bundle["history"][0]
    row.pop("side")
    row["positionSide"] = "net"
    bundle["fills"] = fills
    return bundle


def test_mirror_apply_passes_fills_to_the_side_parser(session: Session) -> None:
    opening = _fill(
        int(_FIXTURE["long"]["history"][0]["createTime"]), "buy", orderId="o-long", tradeId="t-open"
    )
    report = _apply(session, _net_long_bundle([opening]))
    assert report.created == 1  # type: ignore[attr-defined]
    assert _rows(session)[0].direction is TradeDirection.LONG


def test_mirror_apply_skips_a_net_row_without_a_qualifying_fill(session: Session) -> None:
    closing = _fill(
        int(_FIXTURE["long"]["history"][0]["updateTime"]), "sell", fillPnl="0.2", tradeId="t-close"
    )
    _apply(session, _net_long_bundle([closing]))
    assert _rows(session) == []


def test_mirror_report_lists_each_skipped_row_with_its_reason(session: Session) -> None:
    history_id = _FIXTURE["long"]["history"][0]["historyId"]
    closing = _fill(
        int(_FIXTURE["long"]["history"][0]["updateTime"]), "sell", fillPnl="0.2", tradeId="t-close"
    )
    report = _apply(session, _net_long_bundle([closing]))
    assert _rows(session) == []
    rows = [row.as_dict() for row in report.skipped_rows]  # type: ignore[attr-defined]
    assert rows == [{"history_id": history_id, "inst_id": "BTC-USDT", "reason": "no_opening_fill"}]

    open_ms = int(_FIXTURE["long"]["history"][0]["createTime"])
    both = [_fill(open_ms, "buy", tradeId="a"), _fill(open_ms, "sell", tradeId="b")]
    built = drafts_from_raw(
        instruments=_FIXTURE["instruments"],
        positions=[],
        history=_net_long_bundle(both)["history"],
        fills=both,
        funding=[],
        orders=[],
        window_begin=WINDOW_BEGIN,
        window_end=NOW,
    )
    assert built.closed == ()
    assert [(r.history_id, r.reason) for r in built.skipped_rows] == [
        (history_id, "ambiguous_both_sides")
    ]
    assert built.skipped == 1


def test_mirror_apply_warns_with_skip_count_and_reason_codes(session: Session) -> None:
    import structlog

    closing = _fill(
        int(_FIXTURE["long"]["history"][0]["updateTime"]), "sell", fillPnl="0.2", tradeId="t-close"
    )
    with structlog.testing.capture_logs() as logs:
        _apply(session, _net_long_bundle([closing]))
    warned = [e for e in logs if e["event"] == "blofin_demo_manual_mirror_rows_skipped"]
    assert len(warned) == 1
    assert warned[0]["log_level"] == "warning"
    assert warned[0]["skipped_rows"] == 1
    assert warned[0]["reasons"] == {"no_opening_fill": 1}

    with structlog.testing.capture_logs() as clean:
        _apply(session, _FIXTURE["long"])
    assert not [e for e in clean if e["event"] == "blofin_demo_manual_mirror_rows_skipped"]


# --- Incremental cursor (worker memory fix) ---------------------------------

_HISTORY_PATH = "/api/v1/account/positions-history"
_DEPENDENT_PATHS = (
    "/api/v1/trade/fills-history",
    "/api/v1/account/funding-fees",
    "/api/v1/trade/orders-history",
)
_TIME_FIELD = {
    _HISTORY_PATH: "updateTime",
    "/api/v1/trade/fills-history": "ts",
    "/api/v1/account/funding-fees": "fundingTime",
    "/api/v1/trade/orders-history": "createTime",
}


def _ms(when: datetime) -> str:
    return str(int(when.timestamp() * 1000))


class _WindowClient(_Client):
    """Honours ``begin``/``end`` like the venue and records each history read."""

    def __init__(self, bundle: dict[str, list[dict[str, object]]]) -> None:
        super().__init__(bundle)
        self.reads: list[tuple[str, str]] = []

    def request(self, method: str, path: str, **kwargs: object) -> list[dict[str, object]]:
        params = kwargs.get("params")
        if path in _TIME_FIELD and isinstance(params, dict) and not params.get("after"):
            self.reads.append((path, str(params["begin"])))
            rows = super().request(method, path, **kwargs)  # type: ignore[arg-type]
            begin, end = int(params["begin"]), int(params["end"])
            return [row for row in rows if begin <= int(str(row[_TIME_FIELD[path]])) <= end]
        return super().request(method, path, **kwargs)  # type: ignore[arg-type]


_OLD_ETH = {
    "historyId": "h-eth-old",
    "positionId": "p-eth-old",
    "instId": "ETH-USDT",
    "side": "buy",
    "positionSide": "long",
    "closePositions": "1",
    "maxPositions": "1",
    "openAveragePrice": "100",
    "closeAveragePrice": "101",
    "createTime": _ms(datetime(2026, 10, 16, 20, tzinfo=UTC)),
    "updateTime": _ms(datetime(2026, 10, 17, 2, tzinfo=UTC)),
    "leverage": "2",
    "realizedPnl": "0.99",
    "fee": "-0.01",
}


def _mirror(
    session: Session,
    client: _Client,
    now: datetime,
    cursor: dict[str, datetime] | None = None,
    **settings: object,
) -> object:
    report = BloFinDemoManualMirror(client, now=now, cursor=cursor).apply(
        session, organization_id=ORG, user_id=USER, settings=_settings(**settings)
    )
    session.commit()
    return report


def test_ok_read_returns_a_cursor_and_the_next_read_starts_at_it_minus_overlap(
    session: Session,
) -> None:
    client = _WindowClient(_paths(_FIXTURE["long"]))
    first = _mirror(session, client, NOW)
    expected = dict.fromkeys((_HISTORY_PATH, *_DEPENDENT_PATHS), NOW)
    assert first.next_cursor == expected  # type: ignore[attr-defined]
    assert client.reads[0] == (_HISTORY_PATH, _ms(WINDOW_BEGIN))
    later = NOW + timedelta(minutes=5)
    client.reads.clear()
    second = _mirror(session, client, later, first.next_cursor)  # type: ignore[attr-defined]
    # 600s default overlap. Nothing new closed, so no dependent endpoint is read.
    assert client.reads == [(_HISTORY_PATH, _ms(NOW - timedelta(seconds=600)))]
    assert second.next_cursor == dict.fromkeys(first.next_cursor, later)  # type: ignore[attr-defined]
    assert second.created == 0 and second.updated == 0  # type: ignore[attr-defined]
    assert _money(_rows(session)[0].net_pnl) == Decimal("0.18600000")


def test_a_cursor_older_than_seven_days_still_reads_only_seven_days(session: Session) -> None:
    client = _WindowClient(_paths(_FIXTURE["long"]))
    stale = dict.fromkeys((_HISTORY_PATH, *_DEPENDENT_PATHS), NOW - timedelta(days=30))
    _mirror(session, client, NOW, stale)
    assert {begin for _path, begin in client.reads} == {_ms(WINDOW_BEGIN)}


def test_new_close_reads_its_dependencies_from_its_open_and_keeps_older_rows(
    session: Session,
) -> None:
    bundle = _paths(_FIXTURE["long"])
    bundle[_HISTORY_PATH] = [*bundle[_HISTORY_PATH], _OLD_ETH]
    bundle["/api/v1/trade/orders-history"] = [
        *bundle["/api/v1/trade/orders-history"],
        {
            "orderId": "eth-entry",
            "positionId": "p-eth-old",
            "instId": "ETH-USDT",
            "createTime": _OLD_ETH["createTime"],
            "side": "buy",
            "filledSize": "1",
            "fee": "-0.004",
            "pnl": "0",
        },
        {
            "orderId": "eth-close",
            "positionId": "p-eth-old",
            "instId": "ETH-USDT",
            "createTime": _OLD_ETH["updateTime"],
            "side": "sell",
            "filledSize": "1",
            "fee": "-0.006",
            "pnl": "0.99",
        },
    ]
    client = _WindowClient(bundle)
    before_close = datetime(2026, 10, 17, 11, tzinfo=UTC)
    first = _mirror(session, client, before_close)
    assert [row.external_ref for row in _rows(session)] == ["blofin-demo-history:h-eth-old"]
    eth_net = _rows(session)[0].net_pnl
    assert eth_net is not None
    client.reads.clear()
    after_close = datetime(2026, 10, 17, 12, 5, tzinfo=UTC)
    report = _mirror(session, client, after_close, first.next_cursor)  # type: ignore[attr-defined]
    opened = datetime(2026, 10, 17, tzinfo=UTC)
    deps_begin = _ms(opened - timedelta(seconds=600))
    assert client.reads == [
        (_HISTORY_PATH, _ms(before_close - timedelta(seconds=600))),
        (_HISTORY_PATH, deps_begin),
        *((path, deps_begin) for path in _DEPENDENT_PATHS),
    ]
    # Same economics as a full seven-day read: fee and paid funding included.
    assert report.created == 1 and report.updated == 0  # type: ignore[attr-defined]
    rows = {row.external_ref: row for row in _rows(session)}
    assert _money(rows["blofin-demo-history:h-long"].net_pnl) == Decimal("0.18600000")
    # The older slice opened before this read's window; it is not rewritten.
    assert rows["blofin-demo-history:h-eth-old"].net_pnl == eth_net
    assert "pnl-verified" in (rows["blofin-demo-history:h-eth-old"].tags or [])


def test_capped_read_returns_no_cursor(session: Session) -> None:
    bundle = _paths(_FIXTURE["long"])
    bundle["/api/v1/trade/fills-history"] = [
        {"tradeId": f"t{index}", "instId": "BTC-USDT", "ts": "1792195205000", "orderId": "o"}
        for index in range(100)
    ]
    report = _mirror(session, _Client(bundle), NOW, blofin_demo_manual_mirror_max_pages=1)
    assert report.next_cursor is None  # type: ignore[attr-defined]


# --- Page pacing (BloFin rate limits) -----------------------------------------

_FILLS_PATH = "/api/v1/trade/fills-history"
_PAGED_PATHS = {
    "/api/v1/account/positions-history",
    _FILLS_PATH,
    "/api/v1/account/funding-fees",
    "/api/v1/trade/orders-history",
}


class _PagedClient:
    def __init__(self, pages: list[list[dict[str, object]]]) -> None:
        self.pages = pages
        self.calls = 0

    def request(self, method: str, path: str, **_kwargs: object) -> list[dict[str, object]]:
        self.calls += 1
        return self.pages.pop(0) if self.pages else []


def _full_page(start: int) -> list[dict[str, object]]:
    return [{"tradeId": str(start + index)} for index in range(100)]


def _recorder(waits: list[float], *, stop: bool = False) -> Callable[[float], bool]:
    def _wait(seconds: float) -> bool:
        waits.append(seconds)
        return stop

    return _wait


def test_history_pages_wait_the_configured_pause_between_pages() -> None:
    waits: list[float] = []
    client = _PagedClient([_full_page(0), _full_page(100), [{"tradeId": "999"}]])
    rows, capped = _history_pages(client, _FILLS_PATH, "1", "2", _PagePacer(1.5, _recorder(waits)))
    assert len(rows) == 201 and capped is False and client.calls == 3
    assert waits == [1.5, 1.5]


def test_zero_pause_never_waits() -> None:
    waits: list[float] = []
    client = _PagedClient([_full_page(0), [{"tradeId": "999"}]])
    _history_pages(client, _FILLS_PATH, "1", "2", _PagePacer(0.0, _recorder(waits)))
    assert client.calls == 2 and waits == []


def test_a_stopping_worker_fails_the_paced_read_without_another_request() -> None:
    waits: list[float] = []
    client = _PagedClient([_full_page(0), _full_page(100)])
    with pytest.raises(MirrorReadError, match="stopped"):
        _history_pages(client, _FILLS_PATH, "1", "2", _PagePacer(1.0, _recorder(waits, stop=True)))
    assert client.calls == 1 and waits == [1.0]


def test_mirror_read_paces_every_history_page_across_endpoints(session: Session) -> None:
    waits: list[float] = []
    client = _Client(_paths(_FIXTURE["long"]))  # type: ignore[arg-type]
    BloFinDemoManualMirror(client, now=NOW, page_pause_seconds=1.0, wait=_recorder(waits)).apply(
        session, organization_id=ORG, user_id=USER, settings=_settings()
    )
    paged = [path for _method, path in client.calls if path in _PAGED_PATHS]
    assert set(paged) == _PAGED_PATHS
    assert waits == [1.0] * (len(paged) - 1)


# --- Hardening: retries, partial reads (worker memory hardening) --------------


class _Row(dict):  # type: ignore[type-arg]
    """A history row that a test can hold a weak reference to."""


class _FlakyClient:
    """Serves ``pages`` in order; an exception instance in the list is raised."""

    def __init__(self, pages: list[object]) -> None:
        self.pages = pages
        self.afters: list[object] = []

    def request(self, method: str, path: str, **kwargs: object) -> object:
        params = kwargs.get("params")
        self.afters.append(params.get("after") if isinstance(params, dict) else None)
        item = self.pages.pop(0) if self.pages else []
        if isinstance(item, BaseException):
            raise item
        return item


def _rate_limited() -> ExchangeRateLimitError:
    return ExchangeRateLimitError("BloFin rate limit exceeded.")


def test_a_rate_limited_page_is_asked_again_with_doubling_backoff() -> None:
    waits: list[float] = []
    client = _FlakyClient(
        [_full_page(0), _rate_limited(), ExchangeUnavailableError("503"), [{"tradeId": "x"}]]
    )
    retry = _PageRetry(3, 5.0, _recorder(waits))
    rows, capped = _history_pages(client, _FILLS_PATH, "1", "2", None, retry)
    assert len(rows) == 101 and capped is False
    assert waits == [5.0, 10.0]
    # The failed page is asked again from the same cursor, so no row is skipped.
    assert client.afters == [None, "99", "99", "99"]


def test_the_retry_budget_is_per_read_and_an_exhausted_budget_fails_the_read() -> None:
    waits: list[float] = []
    retry = _PageRetry(2, 1.0, _recorder(waits))
    first = _FlakyClient([_rate_limited(), [{"tradeId": "a"}]])
    _history_pages(first, _FILLS_PATH, "1", "2", None, retry)
    second = _FlakyClient([_rate_limited(), _rate_limited(), [{"tradeId": "b"}]])
    with pytest.raises(MirrorReadError, match="after retries: ExchangeRateLimitError"):
        _history_pages(second, _FILLS_PATH, "1", "2", None, retry)
    assert waits == [1.0, 2.0]
    assert len(second.afters) == 2


def test_zero_retries_fail_on_the_first_rate_limit() -> None:
    waits: list[float] = []
    client = _FlakyClient([_rate_limited(), [{"tradeId": "a"}]])
    with pytest.raises(MirrorReadError):
        _history_pages(client, _FILLS_PATH, "1", "2", None, _PageRetry(0, 5.0, _recorder(waits)))
    assert waits == [] and len(client.afters) == 1


def test_retry_backoff_is_capped_at_sixty_seconds() -> None:
    waits: list[float] = []
    client = _FlakyClient([*(_rate_limited() for _ in range(4)), [{"tradeId": "a"}]])
    _history_pages(client, _FILLS_PATH, "1", "2", None, _PageRetry(4, 20.0, _recorder(waits)))
    assert waits == [20.0, 40.0, 60.0, 60.0]


@pytest.mark.parametrize(
    "error",
    [ExchangeAuthError("denied"), ExchangeRequestError("bad request"), ValueError("parse")],
)
def test_auth_request_and_parse_errors_are_not_retried(error: Exception) -> None:
    waits: list[float] = []
    client = _FlakyClient([error, [{"tradeId": "a"}]])
    with pytest.raises(type(error)):
        _history_pages(client, _FILLS_PATH, "1", "2", None, _PageRetry(3, 1.0, _recorder(waits)))
    assert waits == [] and len(client.afters) == 1


def test_a_stopping_worker_ends_the_retry_backoff() -> None:
    waits: list[float] = []
    client = _FlakyClient([_rate_limited(), [{"tradeId": "a"}]])
    retry = _PageRetry(3, 5.0, _recorder(waits, stop=True))
    with pytest.raises(MirrorReadError, match="stopped"):
        _history_pages(client, _FILLS_PATH, "1", "2", None, retry)
    assert waits == [5.0] and len(client.afters) == 1


@pytest.mark.parametrize(
    "failure",
    [
        ExchangeAuthError("denied"),
        "not a list",
        [_Row(tradeId="900"), "not a row"],
        [_Row(tradeId="0")],
    ],
    ids=["error", "bad-page", "bad-row", "cursor-repeat"],
)
def test_a_failed_read_releases_the_pages_it_already_read(failure: object) -> None:
    import gc
    import weakref

    first = [_Row(tradeId=str(index)) for index in range(99)] + [_Row(tradeId="0")]
    refs = [weakref.ref(row) for row in first]
    client = _FlakyClient([first, failure])
    del first
    with pytest.raises((ExchangeError, MirrorReadError)) as caught:
        _history_pages(client, _FILLS_PATH, "1", "2")
    # The exception (and its traceback frames) is still alive here.
    assert caught.value.__traceback__ is not None
    gc.collect()
    assert all(ref() is None for ref in refs)


def test_mirror_retries_from_settings_and_an_exhausted_read_writes_nothing(
    session: Session,
) -> None:
    waits: list[float] = []

    class _Limited(_Client):
        def request(self, method: str, path: str, **kwargs: object) -> list[dict[str, object]]:
            if path == _FILLS_PATH:
                raise _rate_limited()
            return super().request(method, path, **kwargs)  # type: ignore[arg-type]

    client = _Limited(_paths(_FIXTURE["long"]))  # type: ignore[arg-type]
    settings = _settings(
        blofin_demo_manual_mirror_page_retries=2,
        blofin_demo_manual_mirror_page_retry_backoff_seconds=3.0,
    )
    mirror = BloFinDemoManualMirror(client, now=NOW, wait=_recorder(waits))
    with pytest.raises(MirrorReadError):
        mirror.apply(session, organization_id=ORG, user_id=USER, settings=settings)
    session.rollback()
    assert waits == [3.0, 6.0]
    assert _rows(session) == []


def test_mirror_page_retry_settings_default_and_bounds() -> None:
    from pydantic import ValidationError

    settings = Settings(_env_file=None)
    assert settings.blofin_demo_manual_mirror_page_retries == 3
    assert settings.blofin_demo_manual_mirror_page_retry_backoff_seconds == 5.0
    with pytest.raises(ValidationError):
        Settings(_env_file=None, blofin_demo_manual_mirror_page_retries=11)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, blofin_demo_manual_mirror_page_retry_backoff_seconds=61)


# --- Hardening: page cap -------------------------------------------------------


class _EndlessClient(_Client):
    """Full pages with fresh cursors for ``endless`` paths; the venue never runs dry."""

    def __init__(self, bundle: dict[str, list[dict[str, object]]], endless: str) -> None:
        super().__init__(bundle)
        self.endless = endless
        self.served = 0

    def request(self, method: str, path: str, **kwargs: object) -> list[dict[str, object]]:
        if path != self.endless:
            return super().request(method, path, **kwargs)  # type: ignore[arg-type]
        self.calls.append((method, path))
        key = {_HISTORY_PATH: "historyId", _FILLS_PATH: "tradeId"}[path]
        start = self.served
        self.served += 100
        return [{key: f"c{start + index}", "instId": "BTC-USDT"} for index in range(100)]


def test_history_pages_stop_at_max_pages_and_report_the_cap() -> None:
    client = _PagedClient([_full_page(index * 100) for index in range(10)])
    rows, capped = _history_pages(client, _FILLS_PATH, "1", "2", max_pages=3)
    assert capped is True and client.calls == 3 and len(rows) == 300


def test_positions_history_page_cap_writes_nothing_and_logs_the_endpoint(
    session: Session,
) -> None:
    import structlog

    from app.services.blofin_demo_manual_mirror import MirrorPageCapError

    client = _EndlessClient(_paths(_FIXTURE["long"]), _HISTORY_PATH)
    settings = _settings(blofin_demo_manual_mirror_max_pages=2)
    with structlog.testing.capture_logs() as logs, pytest.raises(MirrorPageCapError) as caught:
        BloFinDemoManualMirror(client, now=NOW).apply(
            session, organization_id=ORG, user_id=USER, settings=settings
        )
    session.rollback()
    assert caught.value.endpoint == _HISTORY_PATH
    assert [path for _m, path in client.calls].count(_HISTORY_PATH) == 2
    capped = [e for e in logs if e["event"] == "blofin_demo_manual_mirror_page_cap"]
    assert len(capped) == 1
    assert capped[0]["log_level"] == "error"
    assert capped[0]["endpoint"] == _HISTORY_PATH
    assert capped[0]["max_pages"] == 2 and capped[0]["rows"] == 200
    assert capped[0]["mode"] == "backfill"
    assert _rows(session) == []


def test_incremental_dependency_cap_keeps_the_cursor_and_logs_incremental(
    session: Session,
) -> None:
    import structlog

    client = _EndlessClient(_paths(_FIXTURE["long"]), _FILLS_PATH)
    cursor = dict.fromkeys((_HISTORY_PATH, *_DEPENDENT_PATHS), NOW - timedelta(days=2))
    with structlog.testing.capture_logs() as logs:
        report = _mirror(session, client, NOW, cursor, blofin_demo_manual_mirror_max_pages=3)
    assert report.next_cursor is None  # type: ignore[attr-defined]
    assert report.capped_endpoints == (_FILLS_PATH,)  # type: ignore[attr-defined]
    assert client.served == 300
    capped = [e for e in logs if e["event"] == "blofin_demo_manual_mirror_page_cap"]
    assert [(e["endpoint"], e["mode"]) for e in capped] == [(_FILLS_PATH, "incremental")]
    assert "pnl-verified" in (_rows(session)[0].tags or [])


def test_an_uncapped_read_reports_no_capped_endpoint(session: Session) -> None:
    report = _mirror(session, _Client(_paths(_FIXTURE["long"])), NOW)
    assert report.capped_endpoints == ()  # type: ignore[attr-defined]
    assert report.next_cursor is not None  # type: ignore[attr-defined]


def test_mirror_max_pages_setting_default_and_bounds() -> None:
    from pydantic import ValidationError

    assert Settings(_env_file=None).blofin_demo_manual_mirror_max_pages == 40
    for bad in (0, 201):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, blofin_demo_manual_mirror_max_pages=bad)


# --- Hardening: bounded peak of a full read --------------------------------------


def test_row_fields_cover_every_field_the_parsers_read() -> None:
    import re

    from app.services import blofin_demo_manual_mirror as mirror

    source = Path(mirror.__file__).read_text()
    read = set(re.findall(r'\.get\("(\w+)"', source)) | set(re.findall(r'\["(\w+)"\]', source))
    read.discard("after")  # the request parameter, not a row field
    assert read, "parser field scan found nothing"
    assert read <= set(mirror._ROW_FIELDS), read - set(mirror._ROW_FIELDS)
    assert set(mirror._CURSOR.values()) <= set(mirror._ROW_FIELDS)


def test_projected_pages_keep_only_parser_fields_and_raw_pages_stay_as_read() -> None:
    raw = [{"tradeId": "1", "instId": "BTC-USDT", "ts": "5", "junk": "x" * 100, "uid": "u"}]
    projected, _capped = _history_pages(
        _PagedClient([copy.deepcopy(raw)]), _FILLS_PATH, "1", "9", project=True
    )
    assert projected == [{"instId": "BTC-USDT", "tradeId": "1", "ts": "5"}]
    # The operator backfill keeps whole rows for its replay capture.
    unprojected, _capped = _history_pages(_PagedClient([copy.deepcopy(raw)]), _FILLS_PATH, "1", "9")
    assert unprojected == raw


def _with_extra_fields(bundle: dict[str, object]) -> dict[str, object]:
    fat = copy.deepcopy(bundle)
    for key in ("history", "fills", "funding", "orders"):
        for row in fat[key]:  # type: ignore[attr-defined]
            row.update({f"extra{index}": "z" * 40 for index in range(20)})
    return fat


def test_unread_venue_fields_do_not_change_the_mirrored_economics(session: Session) -> None:
    _apply(session, _with_extra_fields(_FIXTURE["long"]))
    rows = _rows(session)
    assert [row.external_ref for row in rows] == ["blofin-demo-history:h-long"]
    assert _money(rows[0].net_pnl) == Decimal("0.18600000")
    assert "pnl-verified" in (rows[0].tags or [])


def test_the_applied_log_carries_a_bounded_sample_of_skipped_rows(session: Session) -> None:
    import structlog

    history = [
        {"historyId": f"h{index}", "instId": "BTC-USDT", "positionId": ""} for index in range(50)
    ]
    bundle = {**_FIXTURE["long"], "history": history}
    with structlog.testing.capture_logs() as logs:
        _apply(session, bundle)
    applied = [e for e in logs if e["event"] == "blofin_demo_manual_mirror_applied"]
    warned = [e for e in logs if e["event"] == "blofin_demo_manual_mirror_rows_skipped"]
    assert len(applied[0]["skipped_rows"]) == 20
    assert warned[0]["skipped_rows"] == 50


class _BulkClient(_Client):
    """Fills, funding and orders as ``pages`` full pages built on demand.

    ``extra`` adds that many unread 64-byte fields per row, as a venue that
    sends far more than the parsers read. Pages are not kept by the client.
    """

    _KEYS: ClassVar[dict[str, str]] = {
        "/api/v1/trade/fills-history": "tradeId",
        "/api/v1/account/funding-fees": "billId",
        "/api/v1/trade/orders-history": "orderId",
    }

    def __init__(self, pages: int, extra: int) -> None:
        super().__init__(_paths(_FIXTURE["long"]))
        self.pages = pages
        self.extra = extra
        self.served: dict[str, int] = dict.fromkeys(self._KEYS, 0)

    def request(self, method: str, path: str, **kwargs: object) -> list[dict[str, object]]:
        key = self._KEYS.get(path)
        if key is None:
            return super().request(method, path, **kwargs)  # type: ignore[arg-type]
        start = self.served[path]
        if start >= self.pages * 100:
            return []
        self.served[path] = start + 100
        return [self._row(key, start + index) for index in range(100)]

    def _row(self, key: str, number: int) -> dict[str, object]:
        # Inside the read window: fills and orders reads drop rows outside it.
        inside = str(int(NOW.timestamp() * 1000) - 60_000)
        row: dict[str, object] = {key: f"{key}-{number}", "instId": "BTC-USDT", "ts": inside}
        for index in range(self.extra):
            row[f"extra{index}"] = f"{number:032d}{index:032d}"
        return row


def _full_read_peak(pages: int, extra: int) -> tuple[int, int]:
    """Peak traced bytes of one full (restart) read, and pages served."""
    import gc
    import tracemalloc

    maker = _engine()
    with maker() as current:
        current.add(Organization(id=ORG, name="Mirror Org"))
        current.add(User(id=USER, email="mirror@test.example", hashed_password="not-a-real-hash"))
        current.commit()
        client = _BulkClient(pages, extra)
        settings = _settings(blofin_demo_manual_mirror_max_pages=pages + 2)
        gc.collect()
        tracemalloc.reset_peak()
        before = tracemalloc.get_traced_memory()[0]
        BloFinDemoManualMirror(client, now=NOW).apply(
            current, organization_id=ORG, user_id=USER, settings=settings
        )
        peak = tracemalloc.get_traced_memory()[1] - before
        current.commit()
    served = sum(client.served.values()) // 100
    return peak, served


def test_full_read_peak_holds_one_raw_page_not_every_page() -> None:
    import tracemalloc

    pages, extra = 10, 30
    page_extra = 100 * extra * 113  # 30 unread 64-char strings (~113 bytes each) per row
    tracemalloc.start()
    try:
        _full_read_peak(2, 0)  # warm imports and statement caches
        lean, served = _full_read_peak(pages, 0)
        fat, _served = _full_read_peak(pages, extra)
    finally:
        tracemalloc.stop()
    assert served == 3 * pages
    # Holding every raw page would add served * page_extra (~10 MB) to the peak.
    # Projection per page keeps at most a page or two of unread fields alive.
    assert fat - lean < 3 * page_extra, (fat, lean, page_extra)


class _ParamClient(_Client):
    def __init__(self, bundle: dict[str, list[dict[str, object]]]) -> None:
        super().__init__(bundle)
        self.begins: dict[str, list[str]] = {}

    def request(self, method: str, path: str, **kwargs: object) -> list[dict[str, object]]:
        params = kwargs.get("params")
        if isinstance(params, dict) and "begin" in params:
            self.begins.setdefault(path, []).append(str(params["begin"]))
        return super().request(method, path, **kwargs)  # type: ignore[arg-type]


def test_import_start_at_skips_positions_opened_before_the_cutoff(session: Session) -> None:
    # partial_open opens at 2026-10-17T00:00Z with one partial close and one open remainder.
    cutoff = datetime(2026, 10, 17, 1, tzinfo=UTC)
    client = _ParamClient(_paths(_FIXTURE["partial_open"]))  # type: ignore[arg-type]
    report = BloFinDemoManualMirror(client, now=NOW).apply(
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(blofin_import_start_at=cutoff),
    )
    session.commit()
    assert report.created == 0 and report.closed == 0 and report.opens == 0
    assert _rows(session) == []
    floor = str(int(cutoff.timestamp() * 1000))
    assert client.begins and all(
        int(begin) >= int(floor) for begins in client.begins.values() for begin in begins
    )


def test_import_start_at_before_the_open_keeps_the_position(session: Session) -> None:
    report = _apply(
        session,
        _FIXTURE["partial_open"],
        blofin_import_start_at=datetime(2026, 10, 17, tzinfo=UTC),
    )
    assert report.closed == 1 and report.opens == 1  # type: ignore[attr-defined]
    assert len(_rows(session)) == 2


_LONG_OPENED = datetime.fromtimestamp(1792195200, tz=UTC)


def _bot_trade(session: Session, **overrides: object) -> JournalTrade:
    """A governed BloFin demo trade journaled by the bot on the same account."""
    values: dict[str, object] = {
        "organization_id": ORG,
        "user_id": USER,
        "source": JournalTradeSource.PAPER_EXECUTION,
        "status": JournalTradeStatus.CLOSED,
        "symbol": "BTC-USDT",
        "timeframe": "15m",
        "direction": TradeDirection.LONG,
        "entry_price": Decimal("100"),
        "entry_time": _LONG_OPENED + timedelta(milliseconds=400),
        "execution_lifecycle_id": uuid.uuid4(),
        "result": TradeResult.OPEN,
    }
    values.update(overrides)
    trade = JournalTrade(**values)
    session.add(trade)
    session.commit()
    return trade


def _mirrored(session: Session) -> list[JournalTrade]:
    return [r for r in _rows(session) if r.source is JournalTradeSource.BLOFIN_DEMO_MANUAL]


def test_bot_trade_position_is_not_mirrored_as_a_manual_trade(session: Session) -> None:
    bot = _bot_trade(session)
    report = _apply(session, _FIXTURE["long"])
    assert report.created == 0  # type: ignore[attr-defined]
    assert _mirrored(session) == []
    assert session.get(JournalTrade, bot.id).status is JournalTradeStatus.CLOSED


def test_bot_duplicate_mirrored_earlier_is_retired_not_deleted(session: Session) -> None:
    _apply(session, _FIXTURE["long"])
    (duplicate,) = _mirrored(session)
    assert duplicate.net_pnl is not None
    _bot_trade(session)
    _apply(session, _FIXTURE["long"])
    (retired,) = _mirrored(session)
    assert retired.id == duplicate.id
    assert retired.status is JournalTradeStatus.CANCELLED
    assert retired.exit_reason == "bot_trade"
    assert retired.net_pnl is None and retired.gross_pnl is None and retired.fees is None
    assert "pnl-verified" not in (retired.tags or [])
    # Idempotent: a later cycle leaves it as it is.
    _apply(session, _FIXTURE["long"])
    assert [r.exit_reason for r in _mirrored(session)] == ["bot_trade"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"entry_time": _LONG_OPENED + timedelta(minutes=10)},
        {"entry_price": Decimal("101")},
        {"direction": TradeDirection.SHORT},
        {"symbol": "ETH-USDT"},
        {"execution_lifecycle_id": None},
        {"source": JournalTradeSource.MANUAL},
    ],
)
def test_a_manual_trade_is_still_mirrored_unless_it_matches_a_bot_entry(
    session: Session, overrides: dict[str, object]
) -> None:
    _bot_trade(session, **overrides)
    report = _apply(session, _FIXTURE["long"])
    assert report.created == 1 or report.reconciled == 1  # type: ignore[attr-defined]
    assert [r.status for r in _rows(session) if r.external_ref] == [JournalTradeStatus.CLOSED]


def test_price_move_side_adds_the_fee_back_before_reading_the_direction() -> None:
    from app.services.blofin_demo_manual_mirror import _price_move_side

    # Long: price up 0.10 on 1 coin, fee -0.15 -> realizedPnl -0.05 (a net loss).
    row = {
        "openAveragePrice": "100",
        "closeAveragePrice": "100.1",
        "realizedPnl": "-0.05",
        "fee": "-0.15",
    }
    assert _price_move_side(row) == "buy"
    # Short: price down 0.10, same fee.
    assert _price_move_side({**row, "closeAveragePrice": "99.9"}) == "sell"
    assert _price_move_side({**row, "fee": None}) == "sell"  # no fee: realizedPnl sign as is


def test_a_closed_bot_trade_gets_blofins_own_result(session: Session) -> None:
    """Audit H-7: BloFin's realizedPnl, fee and funding land on the bot's trade."""

    from app.services.blofin_demo_manual_mirror import BOT_PNL_TAG

    bot = _bot_trade(session)
    _apply(session, _FIXTURE["long"])
    session.refresh(bot)
    assert _mirrored(session) == []  # still no duplicate manual row
    assert bot.net_pnl is not None and bot.fees is not None
    assert bot.result in {TradeResult.WIN, TradeResult.LOSS, TradeResult.BREAKEVEN}
    assert BOT_PNL_TAG in (bot.tags or [])


def test_an_open_or_already_filled_bot_trade_is_left_alone(session: Session) -> None:
    open_bot = _bot_trade(session, status=JournalTradeStatus.OPEN)
    _apply(session, _FIXTURE["long"])
    session.refresh(open_bot)
    assert open_bot.net_pnl is None and open_bot.result is TradeResult.OPEN


def test_a_bot_trade_with_a_result_is_never_overwritten(session: Session) -> None:
    bot = _bot_trade(session, net_pnl=Decimal("12.34"), result=TradeResult.WIN)
    _apply(session, _FIXTURE["long"])
    session.refresh(bot)
    assert bot.net_pnl == Decimal("12.34")


def _bot_with_blofin_pnl(session: Session, **overrides: object) -> JournalTrade:
    from app.services.blofin_demo_manual_mirror import BOT_PNL_TAG

    values: dict[str, object] = {
        "net_pnl": Decimal("9"),
        "gross_pnl": Decimal("10"),
        "fees": Decimal("1"),
        "funding": Decimal("0"),
        "result": TradeResult.WIN,
        "tags": [BOT_PNL_TAG],
    }
    values.update(overrides)
    return _bot_trade(session, **values)


def _publish(session: Session) -> DashboardDemoAccount:
    account = DashboardDemoAccount(status="ok", message="fixture")
    publish_mirror_performance(
        account,
        session=session,
        tenant=TenantContext(USER, ORG, "mirror@test.example", MembershipRole.TRADER),
        settings=_settings(),
    )
    return account


def test_headline_counts_bot_trades_with_blofin_pnl_when_no_hand_trade_exists(
    session: Session,
) -> None:
    for net, result in (("9", TradeResult.WIN), ("-4", TradeResult.LOSS)):
        _bot_with_blofin_pnl(
            session,
            net_pnl=Decimal(net),
            gross_pnl=Decimal(net) + 1,
            result=result,
        )
    performance = _publish(session).performance
    assert performance.manual_mirror_status == "ready"
    assert performance.trade_count == 2 and performance.win_rate == Decimal("0.5")
    assert performance.realized_pnl == Decimal("5")
    assert performance.mirror_trade_breakdown == "2 bot trades"


def test_headline_combines_bot_and_verified_hand_trades_with_a_note(session: Session) -> None:
    _apply(session, _FIXTURE["long"])
    _bot_with_blofin_pnl(session)
    performance = _publish(session).performance
    assert performance.manual_mirror_status == "ready"
    assert performance.trade_count == 2
    assert performance.mirror_trade_breakdown == "1 bot + 1 hand trade"
    assert performance.mirror_trade_coverage == "2 of 2 trades verified"


def test_bot_trades_rescue_a_headline_that_unverified_hand_trades_withheld(
    session: Session,
) -> None:
    session.add(
        JournalTrade(
            organization_id=ORG,
            user_id=USER,
            source=JournalTradeSource.BLOFIN_DEMO_MANUAL,
            status=JournalTradeStatus.CLOSED,
            symbol="ETHUSDT",
            timeframe="manual",
            direction=TradeDirection.LONG,
            result=TradeResult.OPEN,
            tags=["pnl-unverified"],
            external_ref="blofin-demo-history:unverified",
        )
    )
    session.commit()
    assert _publish(session).performance.manual_mirror_status == "withheld"
    _bot_with_blofin_pnl(session)
    performance = _publish(session).performance
    assert performance.manual_mirror_status == "ready"
    assert performance.unresolved_round_trips == 1
    assert performance.mirror_trade_breakdown == "1 bot trade"


@pytest.mark.parametrize(
    "overrides",
    [
        {"tags": []},  # no BloFin result written by the mirror
        {"status": JournalTradeStatus.OPEN},
        {"net_pnl": Decimal("8")},  # does not equal gross - fees - funding
        {"fees": None},
        {"result": TradeResult.LOSS},  # sign mismatch
        {"execution_lifecycle_id": None},
    ],
)
def test_unverified_bot_trades_stay_out_of_the_headline(
    session: Session, overrides: dict[str, object]
) -> None:
    _bot_with_blofin_pnl(session, **overrides)
    performance = _publish(session).performance
    assert performance.manual_mirror_status == "withheld"
    assert performance.win_rate is None and performance.realized_pnl is None
    assert performance.mirror_trade_breakdown is None


def test_full_read_reaches_the_open_of_a_position_that_closed_inside_the_window(
    session: Session,
) -> None:
    # A one-way (net) position opened before the seven-day window and closed inside it
    # (staging, 3 Dec 2026). Its opening fill is older than the window. Without reading
    # back to it, the row was skipped as no_opening_fill, the history read counted as
    # incomplete and no row in the read got verified P&L.
    opened = WINDOW_BEGIN - timedelta(hours=6)
    straddle = {
        **_OLD_ETH,
        "historyId": "h-straddle",
        "positionId": "p-straddle",
        "positionSide": "net",
        "createTime": _ms(opened),
        "updateTime": _ms(WINDOW_BEGIN + timedelta(hours=6)),
    }
    straddle.pop("side")
    bundle = _paths(_FIXTURE["long"])
    bundle[_HISTORY_PATH] = [*bundle[_HISTORY_PATH], straddle]
    bundle["/api/v1/trade/fills-history"] = [
        *bundle["/api/v1/trade/fills-history"],
        {
            "tradeId": "t-straddle-open",
            "orderId": "o-straddle-open",
            "instId": "ETH-USDT",
            "side": "buy",
            "fillSize": "1",
            "fillPrice": "100",
            "fillPnl": "0",
            "fee": "-0.004",
            "ts": _ms(opened),
        },
    ]
    client = _WindowClient(bundle)
    _mirror(session, client, NOW)
    overlap = timedelta(seconds=600)
    for path in _DEPENDENT_PATHS:
        assert (path, _ms(opened - overlap)) in client.reads
    rows = {row.external_ref: row for row in _rows(session)}
    assert _money(rows["blofin-demo-history:h-long"].net_pnl) == Decimal("0.18600000")
    assert _money(rows["blofin-demo-history:h-straddle"].net_pnl) == Decimal("0.99000000")


def test_full_read_lookback_for_an_old_open_is_bounded(session: Session) -> None:
    straddle = {
        **_OLD_ETH,
        "historyId": "h-ancient",
        "positionId": "p-ancient",
        "createTime": _ms(WINDOW_BEGIN - timedelta(days=90)),
        "updateTime": _ms(WINDOW_BEGIN + timedelta(hours=6)),
    }
    bundle = _paths(_FIXTURE["long"])
    bundle[_HISTORY_PATH] = [*bundle[_HISTORY_PATH], straddle]
    client = _WindowClient(bundle)
    _mirror(session, client, NOW)
    floor = _ms(WINDOW_BEGIN - timedelta(days=30))
    unsliced = [p for p in _DEPENDENT_PATHS if p != _FUNDING_PATH]
    assert {begin for path, begin in client.reads if path in unsliced} == {floor}
    # Funding is read in slices; the oldest slice still starts at the bound.
    assert min(int(b) for path, b in client.reads if path == _FUNDING_PATH) == int(floor)


_FUNDING_PATH = "/api/v1/account/funding-fees"


class _FundingSpanClient(_WindowClient):
    """Refuses a funding-fees read whose begin..end span is over 30 days, like BloFin."""

    def __init__(self, bundle: dict[str, list[dict[str, object]]]) -> None:
        super().__init__(bundle)
        self.funding_spans: list[tuple[int, int]] = []

    def request(self, method: str, path: str, **kwargs: object) -> list[dict[str, object]]:
        params = kwargs.get("params")
        if path == _FUNDING_PATH and isinstance(params, dict):
            begin, end = int(params["begin"]), int(params["end"])
            self.funding_spans.append((begin, end))
            if end - begin > 30 * 86_400_000:
                raise ExchangeRequestError("BloFin rejected the funding-fees span.")
        return super().request(method, path, **kwargs)


def test_funding_read_longer_than_thirty_days_goes_in_slices(session: Session) -> None:
    # Live account, 3 Dec 2026: a backfill window whose dependent reads reached 37 days
    # back sent one funding-fees request over that span. BloFin refuses spans over 30
    # days, so the window failed every retry and paged "skipped a window".
    opened = WINDOW_BEGIN - timedelta(days=25)
    straddle = {
        **_OLD_ETH,
        "historyId": "h-long-held",
        "positionId": "p-long-held",
        "createTime": _ms(opened),
        "updateTime": _ms(WINDOW_BEGIN + timedelta(hours=6)),
    }
    old_funding = {
        "billId": "f-old",
        "instId": "ETH-USDT",
        "positionSide": "long",
        "fundingFee": "-0.01",
        "fundingTime": _ms(opened + timedelta(hours=8)),
    }
    bundle = _paths(_FIXTURE["long"])
    bundle[_HISTORY_PATH] = [*bundle[_HISTORY_PATH], straddle]
    bundle[_FUNDING_PATH] = [*bundle.get(_FUNDING_PATH, []), old_funding]
    client = _FundingSpanClient(bundle)
    _mirror(session, client, NOW)
    assert len(client.funding_spans) >= 2
    assert all(end - begin <= 30 * 86_400_000 for begin, end in client.funding_spans)
    # Slices are contiguous and do not overlap, newest first.
    for newer, older in itertools.pairwise(client.funding_spans):
        assert older[1] == newer[0] - 1
    rows = {row.external_ref: row for row in _rows(session)}
    assert _money(rows["blofin-demo-history:h-long"].net_pnl) == Decimal("0.18600000")
