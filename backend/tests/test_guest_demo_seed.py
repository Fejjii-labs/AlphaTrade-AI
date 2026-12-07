"""Guest demo sandbox seeder: data shapes, determinism, scopes, safety and isolation."""

from __future__ import annotations

import os
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.guest_sandbox import GUEST_SEED_SOURCE
from app.db.agent_memory import AgentMemoryNoteRow
from app.db.autonomous_trading_settings import AutonomousTradingSettingsRow
from app.db.base import Base
from app.db.models import (
    Chunk,
    Document,
    ExecutionAccount,
    JournalTrade,
    KnowledgeIndexingJob,
    LessonCandidate,
    Membership,
    Order,
    Organization,
    PaperValidationAlert,
    TradeJournal,
    User,
    UserNotificationPreferences,
    UserRiskSettings,
    UserStrategy,
    UserStrategyVersion,
)
from app.db.position_exit_events import PositionExitEventRow
from app.db.sfp_spotter import SfpSpotterDecisionRow
from app.db.telegram_trade_instructions import TelegramTradeInstructionRow
from app.db.watcher_watchlist import WatcherWatchlistRow
from app.repositories.journal_trades import JournalTradeRepository
from app.schemas.common import (
    JournalAccountScope,
    JournalTradeSource,
    JournalTradeStatus,
    MembershipRole,
)
from app.schemas.journal_performance_dashboard import JournalDashboardScope
from app.schemas.journal_statistics import JournalStatsFilters, JournalStatsGroupBy
from app.services.audit_service import AuditService
from app.services.autonomous_paper_switch import read_internal_paper_switch
from app.services.dashboard_summary_service import DashboardSummaryService
from app.services.guest_demo_seed import GuestSeedReport, seed_guest_sandbox
from app.services.guest_demo_seed_setup import ACCOUNT_MAX_TRADES_PER_DAY, BOT_MAX_TRADES_PER_DAY
from app.services.journal_performance_dashboard_service import JournalPerformanceDashboardService
from app.services.journal_statistics_service import JournalStatisticsService
from app.services.journal_trade_service import JournalTradeService
from app.services.trade_review import EXCURSION_SOURCE, REVIEW_TAG_PREFIX
from app.services.trading_profile import load_profile

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
POSTGRES_ENV = "GUEST_SEED_POSTGRES_URL"


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "local",
        "provider_mode": "mock",
        "market_data_provider": "mock",
        "alert_delivery_enabled": False,
        "telegram_alerts_enabled": False,
        "worker_enabled": False,
        "market_watcher_enabled": False,
        **overrides,
    }
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def session() -> Iterator[Session]:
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
    with sessionmaker(bind=engine, expire_on_commit=False)() as db:
        yield db
    engine.dispose()


def _sandbox(
    db: Session, settings: Settings | None = None
) -> tuple[uuid.UUID, uuid.UUID, GuestSeedReport]:
    org_id, user_id = uuid.uuid4(), uuid.uuid4()
    db.add(Organization(id=org_id, name=f"Guest demo {org_id.hex[:6]}", is_guest_sandbox=True))
    db.add(
        User(id=user_id, email=f"guest-{user_id.hex[:6]}@guest-demo.example", hashed_password="!x")
    )
    db.flush()
    db.add(Membership(user_id=user_id, organization_id=org_id, role=MembershipRole.OWNER))
    db.flush()
    report = seed_guest_sandbox(
        db, settings or _settings(), organization_id=org_id, user_id=user_id, now=NOW
    )
    db.commit()
    return org_id, user_id, report


def _fingerprint(db: Session, org_id: uuid.UUID) -> list[tuple[object, ...]]:
    rows = db.scalars(select(JournalTrade).where(JournalTrade.organization_id == org_id))
    return sorted(
        (
            t.source.value,
            t.symbol,
            t.direction.value,
            t.timeframe,
            str(t.net_pnl),
            str(t.size),
            (NOW - t.created_at.replace(tzinfo=UTC)).total_seconds(),
        )
        for t in rows
    )


def _dashboard(
    db: Session, org: uuid.UUID, user: uuid.UUID, scope: JournalDashboardScope, **kw: object
):  # type: ignore[no-untyped-def]
    return JournalPerformanceDashboardService(db, settings=_settings()).compute(
        organization_id=org,
        user_id=user,
        scope=scope,
        timezone="UTC",
        **kw,  # type: ignore[arg-type]
    )


def _count(db: Session, model: type, org: uuid.UUID) -> int:
    return int(
        db.scalar(select(func.count()).select_from(model).where(model.organization_id == org)) or 0  # type: ignore[attr-defined]
    )


def test_deterministic_and_independent_sandboxes(session: Session) -> None:
    org_a, _, report_a = _sandbox(session)
    org_b, _, report_b = _sandbox(session)
    assert report_a == report_b
    assert _fingerprint(session, org_a) == _fingerprint(session, org_b)
    assert report_a.journal_trades == _count(session, JournalTrade, org_a)


def test_every_area_is_non_empty(session: Session) -> None:
    org, _, report = _sandbox(session)
    for model in (
        JournalTrade,
        PositionExitEventRow,
        UserStrategy,
        UserRiskSettings,
        AutonomousTradingSettingsRow,
        WatcherWatchlistRow,
        TradeJournal,
        AgentMemoryNoteRow,
        SfpSpotterDecisionRow,
        TelegramTradeInstructionRow,
        LessonCandidate,
        PaperValidationAlert,
        UserNotificationPreferences,
        Document,
        Chunk,
    ):
        assert _count(session, model, org) > 0, model.__name__
    versions = session.scalar(
        select(func.count())
        .select_from(UserStrategyVersion)
        .join(UserStrategy)
        .where(UserStrategy.organization_id == org)
    )
    assert versions == report.strategy_versions > report.strategies
    assert report.bot_trades >= 40 and report.demo_trades >= 10 and report.paper_trades >= 5
    assert report.real_money_trades >= 10 and report.memory_notes >= 3
    decisions = Counter(session.scalars(select(SfpSpotterDecisionRow.decision)))
    assert decisions["take"] > 0 and decisions["skip"] > 0


def test_bot_trades_have_reviews_stepped_exits_and_targets(session: Session) -> None:
    org, _, _ = _sandbox(session)
    closed = list(
        session.scalars(
            select(JournalTrade).where(
                JournalTrade.organization_id == org,
                JournalTrade.source == JournalTradeSource.PAPER_EXECUTION,
                JournalTrade.status == JournalTradeStatus.CLOSED,
            )
        )
    )
    assert len(closed) >= 40
    for trade in closed:
        assert trade.excursion_source == EXCURSION_SOURCE
        assert any(tag.startswith(REVIEW_TAG_PREFIX) for tag in trade.tags)
        assert trade.excursion_freshness_note and trade.planned_targets and trade.strategy_label
        assert trade.mfe_price is not None and trade.mae_price is not None
    families = {t.strategy_label.split(" · ")[0] for t in closed}
    assert families == {"D-line", "Nested", "SFP"}
    kinds = Counter(session.scalars(select(PositionExitEventRow.event_kind)))
    assert kinds["fill"] > 0 and kinds["stop_move"] > 0
    # No exit or stop move is stamped after the seed time, open trades included.
    times = [_utc(at) for at in session.scalars(select(PositionExitEventRow.occurred_at))]
    assert max(times) <= NOW
    open_entries = {
        trade.execution_lifecycle_id: _utc(trade.entry_time)
        for trade in session.scalars(
            select(JournalTrade).where(
                JournalTrade.organization_id == org,
                JournalTrade.status == JournalTradeStatus.OPEN,
            )
        )
    }
    open_events = list(
        session.scalars(
            select(PositionExitEventRow).where(
                PositionExitEventRow.execution_lifecycle_id.in_(open_entries)
            )
        )
    )
    assert open_events
    for row in open_events:
        assert open_entries[row.execution_lifecycle_id] < _utc(row.occurred_at) < NOW
    stepped = next(
        t for t in closed if t.exit_reason == "trailing_stop" or t.exit_reason == "take_profit"
    )
    detail = JournalTradeService(session, AuditService(session)).get_detail(
        stepped.id, organization_id=org
    )
    assert [e.kind for e in detail.exit_events].count("fill") >= 2
    statuses = Counter(
        session.scalars(
            select(JournalTrade.status).where(
                JournalTrade.organization_id == org,
                JournalTrade.source == JournalTradeSource.PAPER_EXECUTION,
            )
        )
    )
    assert statuses[JournalTradeStatus.OPEN] >= 1 and statuses[JournalTradeStatus.PLANNED] >= 1


def test_bot_stays_within_its_daily_cap(session: Session) -> None:
    org, _, _ = _sandbox(session)
    days = Counter(
        t.entry_time.date()
        for t in session.scalars(
            select(JournalTrade).where(
                JournalTrade.organization_id == org,
                JournalTrade.source == JournalTradeSource.PAPER_EXECUTION,
                JournalTrade.entry_time.is_not(None),
            )
        )
    )
    assert max(days.values()) <= BOT_MAX_TRADES_PER_DAY


@pytest.mark.parametrize(
    "scope",
    [JournalDashboardScope.DEMO, JournalDashboardScope.PAPER, JournalDashboardScope.REAL_MONEY],
)
def test_performance_dashboard_scopes_are_plausible(
    session: Session, scope: JournalDashboardScope
) -> None:
    org, user, _ = _sandbox(session)
    result = _dashboard(session, org, user, scope)
    summary = result.summary
    assert summary.trade_count >= 8 and result.days and result.cumulative
    assert summary.net_pnl is not None and abs(summary.net_pnl) < Decimal("20000")
    assert summary.win_rate is not None and 0.25 <= summary.win_rate <= 0.85
    if scope is JournalDashboardScope.DEMO:
        assert summary.net_pnl > 0 and summary.trade_count >= 60
        assert result.open_trades_excluded >= 1
    if scope is JournalDashboardScope.REAL_MONEY:
        assert summary.liquidation_count >= 1 and summary.full_margin_loss_count >= 1
        assert summary.net_pnl_excluding_liquidations is not None


def test_demo_scope_splits_into_bot_and_my_trades(session: Session) -> None:
    org, user, _ = _sandbox(session)
    for source in (JournalTradeSource.PAPER_EXECUTION, JournalTradeSource.BLOFIN_DEMO_MANUAL):
        assert (
            _dashboard(
                session, org, user, JournalDashboardScope.DEMO, source=source
            ).summary.trade_count
            >= 10
        )


def test_statistics_by_strategy_market_timeframe_source(session: Session) -> None:
    org, user, _ = _sandbox(session)
    stats = JournalStatisticsService(session, max_rows=5000)
    for group_by, minimum in (
        (JournalStatsGroupBy.STRATEGY, 8),
        (JournalStatsGroupBy.SYMBOL, 5),
        (JournalStatsGroupBy.TIMEFRAME, 3),
        (JournalStatsGroupBy.SOURCE, 3),
    ):
        response = stats.compute(
            organization_id=org, user_id=user, group_by=group_by, filters=JournalStatsFilters()
        )
        assert len(response.buckets) >= minimum, group_by
        assert response.overall.win_rate is not None
    real = stats.compute(
        organization_id=org,
        user_id=user,
        group_by=JournalStatsGroupBy.OVERALL,
        filters=JournalStatsFilters(account=JournalAccountScope.REAL_MONEY),
    )
    assert real.overall.trade_count == 16 and real.overall.liquidation_count >= 1
    assert real.overall.full_margin_loss_count == 1


def test_trades_list_real_money_is_separate(session: Session) -> None:
    org, _, _ = _sandbox(session)
    repo = JournalTradeRepository(session)
    real, real_total = repo.list_trades(
        organization_id=org, account=JournalAccountScope.REAL_MONEY, limit=200
    )
    demo, demo_total = repo.list_trades(
        organization_id=org, account=JournalAccountScope.DEMO, limit=200
    )
    assert real_total == 16 and all(t.source is JournalTradeSource.BLOFIN_LIVE_MANUAL for t in real)
    assert demo_total > 60 and not any(
        t.source is JournalTradeSource.BLOFIN_LIVE_MANUAL for t in demo
    )
    liquidated = [t for t in real if t.exit_reason == "liquidation"]
    assert len(liquidated) >= 1 and all("liquidation" in t.tags for t in liquidated)
    assert any(t.exit_reason == "full_margin_loss" and "full-margin-loss" in t.tags for t in real)


def test_dashboard_summary_and_trading_profile(session: Session) -> None:
    org, user, _ = _sandbox(session)
    summary = DashboardSummaryService(session, _settings()).summarize(
        organization_id=org, user_id=user
    )
    assert summary.safety.real_trading_disabled and summary.safety.paper_only
    assert summary.open_paper_trades and summary.alerts_lessons is not None
    assert summary.daily_discipline is not None and summary.strategy_readiness is not None
    profile = load_profile(session, organization_id=org, user_id=user, now=NOW)
    assert profile.sfp.taken > 0 and profile.sfp.skipped > 0 and profile.hand.closed >= 10


def test_nothing_is_armed(session: Session) -> None:
    org, _, _ = _sandbox(session)
    assert (
        session.scalar(
            select(func.count())
            .select_from(UserStrategy)
            .where(UserStrategy.organization_id == org, UserStrategy.enabled.is_(True))
        )
        == 0
    )
    assert _count(session, ExecutionAccount, org) == 0 and _count(session, Order, org) == 0
    risk = session.scalar(select(UserRiskSettings).where(UserRiskSettings.organization_id == org))
    bot = session.scalar(
        select(AutonomousTradingSettingsRow).where(
            AutonomousTradingSettingsRow.organization_id == org
        )
    )
    assert risk is not None and bot is not None
    assert risk.max_trades_per_day == ACCOUNT_MAX_TRADES_PER_DAY  # account cap
    assert bot.max_trades_per_day == BOT_MAX_TRADES_PER_DAY < risk.max_trades_per_day  # bot cap
    assert not bot.strategy_ids and bot.strategy_id is None
    assert read_internal_paper_switch(session, org) is not True


def test_alerts_have_no_external_channel_and_telegram_is_not_connected(session: Session) -> None:
    org, _, _ = _sandbox(session)
    prefs = session.scalar(
        select(UserNotificationPreferences).where(
            UserNotificationPreferences.organization_id == org
        )
    )
    assert prefs is not None and prefs.in_app_enabled
    assert (
        not prefs.telegram_enabled and not prefs.webhook_enabled and prefs.telegram_chat_id is None
    )
    for table in Base.metadata.sorted_tables:
        if table.name == "telegram_trade_instructions":
            continue  # sample instructions for the Bot page card, checked below
        if "telegram" in table.name and "organization_id" in table.c:
            assert (
                session.scalar(
                    select(func.count()).select_from(table).where(table.c.organization_id == org)
                )
                == 0
            ), table.name
    assert not any(
        row.telegram_queued or row.telegram_chat_id
        for row in session.scalars(select(SfpSpotterDecisionRow))
    )
    # The Telegram instruction samples are a labelled simulation: the sandbox's own
    # placeholder bot id, no Telegram message, no venue order.
    samples = list(
        session.scalars(
            select(TelegramTradeInstructionRow).where(
                TelegramTradeInstructionRow.organization_id == org
            )
        )
    )
    assert samples and all(
        row.bot_id.startswith("guest-")
        and row.telegram_message_id is None
        and row.execution_command_id is None
        and row.venue_algo_id is None
        for row in samples
    )
    assert all(
        a.delivery_status.value == "disabled" for a in session.scalars(select(PaperValidationAlert))
    )


def test_knowledge_is_marked_and_indexed_offline_with_mock_settings(session: Session) -> None:
    org, _, report = _sandbox(session)
    docs = list(session.scalars(select(Document).where(Document.organization_id == org)))
    assert len(docs) == report.knowledge_documents >= 2
    assert all(d.uri and d.uri.startswith(f"{GUEST_SEED_SOURCE}:") for d in docs)
    assert report.knowledge_indexed
    chunks = list(session.scalars(select(Chunk).where(Chunk.organization_id == org)))
    assert chunks and all(c.embedding_ref for c in chunks)


def test_knowledge_stays_unindexed_when_a_network_backend_is_configured(session: Session) -> None:
    settings = _settings(provider_mode="live", qdrant_url="http://qdrant.invalid:6333")
    org, _, report = _sandbox(session, settings)
    assert report.knowledge_documents >= 2 and not report.knowledge_indexed
    assert _count(session, KnowledgeIndexingJob, org) == 0  # no job: no worker can embed it
    assert all(
        c.embedding_ref is None
        for c in session.scalars(select(Chunk).where(Chunk.organization_id == org))
    )


def test_every_row_belongs_to_its_sandbox_and_ids_are_not_shared(session: Session) -> None:
    org_a, _, _ = _sandbox(session)
    org_b, _, _ = _sandbox(session)
    checked = 0
    for table in Base.metadata.sorted_tables:
        if "organization_id" not in table.c or "id" not in table.c or table.name == "organizations":
            continue
        rows = session.execute(select(table.c.id, table.c.organization_id)).all()
        by_org: dict[object, set[object]] = {}
        for row_id, row_org in rows:
            by_org.setdefault(row_org, set()).add(row_id)
        assert set(by_org) <= {org_a, org_b}, table.name
        if len(by_org) == 2:
            assert not by_org[org_a] & by_org[org_b], table.name
            checked += 1
    assert checked >= 10
    for table in (JournalTrade, UserStrategy, TradeJournal):
        ids = list(session.scalars(select(table.id)))  # type: ignore[attr-defined]
        assert len(ids) == len(set(ids))


def test_dates_are_relative_to_now_and_in_the_past(session: Session) -> None:
    org, _, _ = _sandbox(session)
    closed = list(
        session.scalars(
            select(JournalTrade.exit_time).where(
                JournalTrade.organization_id == org,
                JournalTrade.status == JournalTradeStatus.CLOSED,
            )
        )
    )
    exits = [t.replace(tzinfo=UTC) for t in closed]
    assert max(exits) < NOW - timedelta(hours=1)
    assert NOW - min(exits) <= timedelta(days=60)


def test_seeded_at_a_later_time_moves_dates_but_not_figures(session: Session) -> None:
    org_a, _, _ = _sandbox(session)
    later = NOW + timedelta(days=9)
    org_b, user_b = uuid.uuid4(), uuid.uuid4()
    session.add_all(
        [
            Organization(id=org_b, name="Guest later", is_guest_sandbox=True),
            User(id=user_b, email="later@guest-demo.example", hashed_password="!x"),
        ]
    )
    session.flush()
    seed_guest_sandbox(session, _settings(), organization_id=org_b, user_id=user_b, now=later)

    def pnl(org: uuid.UUID) -> list[str]:
        rows = session.scalars(
            select(JournalTrade.net_pnl).where(JournalTrade.organization_id == org)
        )
        return sorted(str(value) for value in rows)

    assert pnl(org_a) == pnl(org_b)


@pytest.mark.skipif(
    not os.environ.get(POSTGRES_ENV),
    reason=f"Set {POSTGRES_ENV} to a disposable migrated PostgreSQL",
)
def test_seeds_against_postgres_and_rolls_back() -> None:
    url = make_url(os.environ[POSTGRES_ENV])
    assert url.database != "alphatrade_test"
    assert url.host in {"localhost", "127.0.0.1", "::1"}
    engine = create_engine(url)
    try:
        with sessionmaker(bind=engine, expire_on_commit=False)() as db:
            org_id, user_id = uuid.uuid4(), uuid.uuid4()
            db.add(Organization(id=org_id, name="Guest demo pg", is_guest_sandbox=True))
            db.add(
                User(
                    id=user_id,
                    email=f"pg-{user_id.hex[:8]}@guest-demo.example",
                    hashed_password="!x",
                )
            )
            db.flush()
            db.add(Membership(user_id=user_id, organization_id=org_id, role=MembershipRole.OWNER))
            db.flush()
            report = seed_guest_sandbox(
                db, _settings(), organization_id=org_id, user_id=user_id, now=NOW
            )
            db.flush()
            assert report.journal_trades > 90 and report.real_money_trades == 16
            real = _dashboard(db, org_id, user_id, JournalDashboardScope.REAL_MONEY)
            assert real.summary.liquidation_count >= 1 and real.summary.full_margin_loss_count == 1
            demo = _dashboard(db, org_id, user_id, JournalDashboardScope.DEMO)
            assert demo.summary.trade_count >= 60
            assert _count(db, UserStrategy, org_id) == report.strategies
            db.rollback()
    finally:
        engine.dispose()
