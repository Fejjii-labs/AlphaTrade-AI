"""Live (real-money, hand-trade) journal mirror and account separation. Fixture payloads only."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ExchangeDemoInactiveError, ValidationAppError
from app.db.models import JournalTrade, Organization, User
from app.repositories.journal_trades import JournalTradeRepository
from app.schemas.common import (
    JournalAccountScope,
    JournalTradeSource,
    JournalTradeStatus,
    Timeframe,
    TradeDirection,
    TradeResult,
)
from app.schemas.journal_statistics import JournalStatsFilters, JournalStatsGroupBy
from app.schemas.journal_trades import JournalTradeCreate, JournalTradeUpdate
from app.services.audit_service import AuditService
from app.services.blofin_demo_manual_mirror import (
    DEMO_ACCOUNT,
    LIVE_ACCOUNT,
    BloFinDemoManualMirror,
    cycle_marker_ok,
)
from app.services.journal_statistics_service import JournalStatisticsService
from app.services.journal_trade_service import JournalTradeService
from tests.test_blofin_demo_manual_mirror import (  # noqa: F401 - autouse demo pin fixture
    _FIXTURE,
    NOW,
    ORG,
    USER,
    _Client,
    _engine,
    _money,
    _paths,
    _pinned_mirror_account,
)

LIVE_CYCLE = "blofin-live-mirror-cycle"


def _settings(**updates: object) -> Settings:
    base: dict[str, object] = {
        "environment": "local",
        "execution_mode": "paper",
        "enable_real_trading": False,
        "exchange_mode": "paper_internal",
        "provider_mode": "mock",
        "blofin_live_journal_enabled": True,
    }
    base.update(updates)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


@pytest.fixture
def session() -> Iterator[Session]:
    maker = _engine()
    with maker() as current:
        current.add(Organization(id=ORG, name="Live Org"))
        current.add(User(id=USER, email="live@test.example", hashed_password="not-a-real-hash"))
        current.commit()
        yield current


def _live(session: Session, bundle: dict[str, object], **settings: object) -> object:
    report = BloFinDemoManualMirror(
        _Client(_paths(bundle)),  # type: ignore[arg-type]
        now=NOW,
        account=LIVE_ACCOUNT,
    ).apply(session, organization_id=ORG, user_id=USER, settings=_settings(**settings))
    session.commit()
    return report


def _demo(session: Session, bundle: dict[str, object]) -> object:
    report = BloFinDemoManualMirror(_Client(_paths(bundle)), now=NOW).apply(  # type: ignore[arg-type]
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(blofin_demo_manual_mirror_enabled=True),
    )
    session.commit()
    return report


def _trades(session: Session, source: JournalTradeSource) -> list[JournalTrade]:
    return [
        row
        for row in session.scalars(select(JournalTrade).where(JournalTrade.source == source))
        if not (row.external_ref or "").endswith("mirror-cycle")
    ]


def _marker(session: Session, ref: str) -> JournalTrade | None:
    return session.scalar(select(JournalTrade).where(JournalTrade.external_ref == ref))


def test_live_mirror_writes_real_money_rows_with_blofins_own_figures(session: Session) -> None:
    assert _live(session, _FIXTURE["long"]).created == 1  # type: ignore[attr-defined]
    row = _trades(session, JournalTradeSource.BLOFIN_LIVE_MANUAL)[0]
    assert row.exchange == "BLOFIN_LIVE"
    assert row.timeframe == "manual"
    assert row.external_ref == "blofin-live-history:h-long"
    assert row.direction is TradeDirection.LONG and row.status is JournalTradeStatus.CLOSED
    assert _money(row.net_pnl) == Decimal("0.18600000")
    assert _money(row.fees) == Decimal("0.01000000")
    assert _money(row.funding) == Decimal("0.00400000")
    assert row.result is TradeResult.WIN
    assert "pnl-verified" in row.tags
    assert _trades(session, JournalTradeSource.BLOFIN_DEMO_MANUAL) == []
    assert cycle_marker_ok(_marker(session, LIVE_CYCLE)) is True
    assert _marker(session, "blofin-demo-mirror-cycle") is None


def test_live_mirror_needs_only_its_own_flag_and_demo_flag_does_not_enable_it(
    session: Session,
) -> None:
    client = _Client(_paths(_FIXTURE["long"]))  # type: ignore[arg-type]
    off = BloFinDemoManualMirror(client, now=NOW, account=LIVE_ACCOUNT).apply(
        session,
        organization_id=ORG,
        user_id=USER,
        settings=_settings(
            blofin_live_journal_enabled=False, blofin_demo_manual_mirror_enabled=True
        ),
    )
    assert off.skipped_flag is True and client.calls == []
    assert session.scalars(select(JournalTrade)).all() == []
    _live(session, _FIXTURE["long"], blofin_demo_manual_mirror_enabled=False)
    assert len(_trades(session, JournalTradeSource.BLOFIN_LIVE_MANUAL)) == 1


def test_live_mirror_is_idempotent_and_never_deletes(session: Session) -> None:
    _live(session, _FIXTURE["long"])
    again = _live(session, _FIXTURE["long"])
    assert again.created == 0  # type: ignore[attr-defined]
    assert len(_trades(session, JournalTradeSource.BLOFIN_LIVE_MANUAL)) == 1


def test_real_trading_or_non_paper_posture_is_refused(session: Session) -> None:
    forced = Settings.model_construct(**{**_settings().model_dump(), "enable_real_trading": True})
    client = _Client(_paths(_FIXTURE["long"]))  # type: ignore[arg-type]
    with pytest.raises(ExchangeDemoInactiveError):
        BloFinDemoManualMirror(client, now=NOW, account=LIVE_ACCOUNT).apply(
            session, organization_id=ORG, user_id=USER, settings=forced
        )
    assert client.calls == []


def test_open_tracker_uses_the_live_prefix_and_is_cancelled_when_flat(session: Session) -> None:
    _live(session, _FIXTURE["partial_open"])
    opens = [
        r
        for r in _trades(session, JournalTradeSource.BLOFIN_LIVE_MANUAL)
        if (r.external_ref or "").startswith("blofin-live-open:")
    ]
    assert len(opens) == 1 and opens[0].status is JournalTradeStatus.OPEN
    _live(session, _FIXTURE["partial_flat"])
    session.refresh(opens[0])
    assert opens[0].status is JournalTradeStatus.CANCELLED
    assert opens[0].exit_reason == "flat_on_venue"


def test_a_demo_bot_entry_never_claims_a_live_trade(session: Session) -> None:
    long_row = _FIXTURE["long"]["history"][0]  # type: ignore[index]
    entry_ms = int(long_row["createTime"])
    from datetime import UTC, datetime

    session.add(
        JournalTrade(
            organization_id=ORG,
            user_id=USER,
            source=JournalTradeSource.PAPER_EXECUTION,
            status=JournalTradeStatus.OPEN,
            symbol="BTCUSDT",
            timeframe="5m",
            direction=TradeDirection.LONG,
            entry_time=datetime.fromtimestamp(entry_ms / 1000, UTC),
            entry_price=Decimal(str(long_row["openAveragePrice"])),
            execution_lifecycle_id=uuid.uuid4(),
        )
    )
    session.commit()
    _live(session, _FIXTURE["long"])
    assert len(_trades(session, JournalTradeSource.BLOFIN_LIVE_MANUAL)) == 1
    bot = _trades(session, JournalTradeSource.PAPER_EXECUTION)[0]
    assert bot.status is JournalTradeStatus.OPEN


def test_open_manual_demo_rows_are_not_reconciled_into_live_rows(session: Session) -> None:
    long_row = _FIXTURE["long"]["history"][0]  # type: ignore[index]
    manual = JournalTrade(
        organization_id=ORG,
        user_id=USER,
        source=JournalTradeSource.MANUAL_DEMO_TEST,
        status=JournalTradeStatus.OPEN,
        symbol="BTCUSDT",
        timeframe="manual",
        direction=TradeDirection.LONG,
        entry_price=Decimal(str(long_row["openAveragePrice"])),
        size=Decimal("0.02"),
    )
    session.add(manual)
    session.commit()
    _live(session, _FIXTURE["long"])
    session.refresh(manual)
    assert manual.status is JournalTradeStatus.OPEN and manual.external_ref is None


def test_demo_and_live_mirrors_share_an_org_without_touching_each_other(session: Session) -> None:
    _demo(session, _FIXTURE["short"])
    _live(session, _FIXTURE["long"])
    demo = _trades(session, JournalTradeSource.BLOFIN_DEMO_MANUAL)
    live = _trades(session, JournalTradeSource.BLOFIN_LIVE_MANUAL)
    assert [r.external_ref for r in demo] == ["blofin-demo-history:h-short"]
    assert [r.external_ref for r in live] == ["blofin-live-history:h-long"]
    # A demo rerun with an empty history must not retire or edit the live row.
    empty = {k: [] for k in ("positions", "history", "fills", "funding", "orders")}
    _demo(session, empty)
    session.refresh(live[0])
    assert live[0].status is JournalTradeStatus.CLOSED and live[0].net_pnl is not None
    assert cycle_marker_ok(_marker(session, LIVE_CYCLE)) is True
    assert DEMO_ACCOUNT.lock_salt != LIVE_ACCOUNT.lock_salt


# --- Journal API guards ------------------------------------------------------------------


def _service(session: Session) -> JournalTradeService:
    return JournalTradeService(session, AuditService(session))


def test_journal_api_cannot_create_edit_or_delete_live_mirror_rows(session: Session) -> None:
    _live(session, _FIXTURE["long"])
    row = _trades(session, JournalTradeSource.BLOFIN_LIVE_MANUAL)[0]
    service = _service(session)
    with pytest.raises(ValidationAppError) as deleted:
        service.delete(row.id, organization_id=ORG)
    assert deleted.value.details["reason"] == "mirror_row_immutable"
    marker = _marker(session, LIVE_CYCLE)
    assert marker is not None
    with pytest.raises(ValidationAppError):
        service.delete(marker.id, organization_id=ORG)
    with pytest.raises(ValidationAppError):
        service.update(row.id, JournalTradeUpdate(net_pnl=Decimal("99")), organization_id=ORG)
    with pytest.raises(ValidationAppError):
        service.update(marker.id, JournalTradeUpdate(tags=["mirror-cycle:ok"]), organization_id=ORG)
    with pytest.raises(ValidationAppError):
        service.correct_venue_facts(
            row.id,
            organization_id=ORG,
            actor_user_id=USER,
            reason="rewrite",
            fields={"net_pnl": Decimal("9")},
        )
    for kwargs in (
        {"source": JournalTradeSource.BLOFIN_LIVE_MANUAL},
        {"external_ref": "blofin-live-history:fake"},
        {"external_ref": " BLOFIN-LIVE-open:x"},
        {"tags": ["blofin-live-anything"]},
    ):
        with pytest.raises(ValidationAppError):
            service.create(
                JournalTradeCreate(
                    symbol="BTCUSDT",
                    timeframe=Timeframe.M5,
                    direction=TradeDirection.LONG,
                    **kwargs,
                ),
                organization_id=ORG,
                user_id=USER,
            )
    session.refresh(row)
    assert _money(row.net_pnl) == Decimal("0.18600000")


# --- Account separation ------------------------------------------------------------------


def test_repository_list_and_stats_keep_accounts_apart(session: Session) -> None:
    _demo(session, _FIXTURE["short"])
    _live(session, _FIXTURE["long"])
    repo = JournalTradeRepository(session)
    demo_rows, demo_total = repo.list_trades(organization_id=ORG, user_id=USER)
    live_rows, live_total = repo.list_trades(
        organization_id=ORG, user_id=USER, account=JournalAccountScope.REAL_MONEY
    )
    assert {r.source for r in demo_rows} == {JournalTradeSource.BLOFIN_DEMO_MANUAL}
    assert {r.source for r in live_rows} == {JournalTradeSource.BLOFIN_LIVE_MANUAL}
    assert demo_total == len(demo_rows) and live_total == len(live_rows)
    stats = JournalStatisticsService(session, max_rows=50)

    def overall(filters: JournalStatsFilters) -> int:
        return stats.compute(
            organization_id=ORG,
            user_id=USER,
            group_by=JournalStatsGroupBy.OVERALL,
            filters=filters,
        ).overall.trade_count

    assert overall(JournalStatsFilters()) == 1
    assert JournalStatsFilters().account is JournalAccountScope.DEMO
    live_filters = JournalStatsFilters(account=JournalAccountScope.REAL_MONEY)
    assert overall(live_filters) == 1
    result = stats.compute(
        organization_id=ORG,
        user_id=USER,
        group_by=JournalStatsGroupBy.OVERALL,
        filters=live_filters,
    )
    assert result.filters.account is JournalAccountScope.REAL_MONEY
    # A demo-only source filter under the real-money account matches nothing.
    assert (
        overall(
            JournalStatsFilters(
                account=JournalAccountScope.REAL_MONEY, source=JournalTradeSource.BLOFIN_DEMO_MANUAL
            )
        )
        == 0
    )
    candidates = repo.list_replay_candidates(organization_id=ORG, user_id=USER)
    assert {r.id for r in live_rows}.isdisjoint({r.id for r in candidates})


def test_live_source_is_in_no_bot_demo_sfp_or_risk_include_list() -> None:
    from app.schemas.journal_performance_dashboard import JournalDashboardScope
    from app.services import trading_profile
    from app.services.journal_statistics_service import _EXECUTION_ACTOR_BY_SOURCE
    from app.services.journal_trade_figures import SCOPE_RULES

    live = JournalTradeSource.BLOFIN_LIVE_MANUAL
    # The Autonomous stats read the same scope rules as the Dashboard: only real_money has it.
    scopes_with_live = {
        scope for scope, rules in SCOPE_RULES.items() if any(live in rule.sources for rule in rules)
    }
    assert scopes_with_live == {JournalDashboardScope.REAL_MONEY}
    assert live not in trading_profile.HAND_SOURCES
    assert live in _EXECUTION_ACTOR_BY_SOURCE
    import inspect

    from app.services import (
        autonomous_trading_guard,
        demo_daily_summary,
        sfp_forward_test,
    )
    from app.services.risk import daily_risk_accounting, paper_cooldown

    for module in (
        autonomous_trading_guard,
        demo_daily_summary,
        sfp_forward_test,
        daily_risk_accounting,
        paper_cooldown,
    ):
        assert "BLOFIN_LIVE_MANUAL" not in inspect.getsource(module)


def test_dashboard_scope_puts_live_rows_only_in_the_real_scope(session: Session) -> None:
    from app.schemas.journal_performance_dashboard import JournalDashboardScope
    from app.services.journal_performance_dashboard_service import (
        JournalPerformanceDashboardService,
    )

    _demo(session, _FIXTURE["short"])
    _live(session, _FIXTURE["long"])
    service = JournalPerformanceDashboardService(session, settings=_settings())

    def count(scope: JournalDashboardScope) -> int:
        result = service.compute(organization_id=ORG, user_id=USER, scope=scope)
        return result.summary.trade_count

    assert count(JournalDashboardScope.DEMO) == 1
    assert count(JournalDashboardScope.REAL_MONEY) == 1
    # The old real scope is hand-logged real-exchange trades only: no mirror rows, no double count.
    assert count(JournalDashboardScope.REAL) == 0
    assert count(JournalDashboardScope.PAPER) == 0


# --- Worker cycle -------------------------------------------------------------------------

LIVE_KEYS = {
    "blofin_live_readonly_api_key": "k",
    "blofin_live_readonly_api_secret": "s",
    "blofin_live_readonly_api_passphrase": "p",
    "blofin_live_journal_organization_id": str(ORG),
    "blofin_demo_manual_mirror_page_pause_seconds": 0,
}


class _LiveClient(_Client):
    """The fixture client, with a read-only, IP-bound key."""

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        if path == "/api/v1/user/query-apikey":
            self.calls.append((method, path))
            return {"readOnly": 1, "uid": "x", "ips": ["203.0.113.7"]}
        return super().request(method, path, **kwargs)


def _owner(session: Session) -> None:
    from app.db.models import Membership
    from app.schemas.common import MembershipRole

    session.add(Membership(user_id=USER, organization_id=ORG, role=MembershipRole.OWNER))
    session.commit()


def _cycle(session: Session, client: Any, now: dict[str, Any] | None = None, **settings: object):  # type: ignore[no-untyped-def]
    from app.workers.blofin_live_journal import BloFinLiveJournalCycle

    clock = now if now is not None else {"now": NOW}
    cycle = BloFinLiveJournalCycle(
        _settings(**LIVE_KEYS, **settings),
        clock=lambda: clock["now"],
        client_factory=lambda _s: client,
        session_factory=lambda: session,
        alert=lambda *_a: pytest.fail("a read-only key must not page"),
    )
    session.close = lambda: None  # type: ignore[method-assign]
    return cycle, clock


def test_worker_cycle_checks_the_key_first_then_reads_current_window_then_backfills(
    session: Session,
) -> None:
    _owner(session)
    client = _LiveClient(_paths(_FIXTURE["long"]))  # type: ignore[arg-type]
    cycle, _ = _cycle(session, client, blofin_live_journal_backfill_days=12)
    assert cycle().status == "ok"
    assert client.calls[0] == ("GET", "/api/v1/user/query-apikey")
    assert all(method == "GET" for method, _ in client.calls)
    # The current window plus one backfill window, which reaches 13 days back (12 asked).
    assert client.calls.count(("GET", "/api/v1/account/positions")) == 2
    assert len(_trades(session, JournalTradeSource.BLOFIN_LIVE_MANUAL)) == 1
    assert cycle_marker_ok(_marker(session, LIVE_CYCLE)) is True
    before = len(client.calls)
    assert cycle().status == "ok" and len(client.calls) == before


def test_worker_cycle_without_a_single_owner_reads_no_history(session: Session) -> None:
    client = _LiveClient(_paths(_FIXTURE["long"]))  # type: ignore[arg-type]
    cycle, _ = _cycle(session, client)
    assert cycle().error == "live_owner_unresolved"
    assert [path for _, path in client.calls] == ["/api/v1/user/query-apikey"]
    assert session.scalars(select(JournalTrade)).all() == []


class _Report:
    def __init__(self, cursor: bool = True, capped: tuple[str, ...] = ()) -> None:
        self.next_cursor = {"x": NOW} if cursor else None
        self.capped_endpoints = capped


def _scripted(cycle: Any, script: Any, log: list[tuple[Any, bool]]) -> None:
    def run(session, client, org, user_id, at, cursor, *, record_cycle=True):  # type: ignore[no-untyped-def]
        log.append((at, record_cycle))
        result = script(at, record_cycle)
        if isinstance(result, Exception):
            raise result
        return result

    cycle._run = run


def test_current_window_is_read_first_and_backfill_runs_newest_to_oldest(session: Session) -> None:
    _owner(session)
    cycle, _ = _cycle(session, _LiveClient({}), blofin_live_journal_backfill_days=20)
    log: list[tuple[Any, bool]] = []
    _scripted(cycle, lambda at, rec: _Report(), log)
    assert cycle().status == "ok"
    assert log[0] == (NOW, True)
    assert [at for at, _ in log[1:]] == [NOW - timedelta(days=6 * k) for k in (1, 2, 3)]
    # Backfill windows never write the cycle marker; only the current read does.
    assert [rec for _, rec in log] == [True, False, False, False]


def test_current_read_failure_logs_only_the_safe_mirror_reason(session: Session) -> None:
    from structlog.testing import capture_logs

    from app.services.blofin_demo_manual_mirror import MirrorReadError

    _owner(session)
    for error, expected in (
        (MirrorReadError("history cursor did not advance"), "history cursor did not advance"),
        # Any other exception type may carry ids or keys, so only its type is logged.
        (RuntimeError("apiKey=SECRET-123 account 4242"), None),
    ):
        cycle, _ = _cycle(session, _LiveClient({}))
        _scripted(cycle, lambda at, rec, error=error: error, [])
        with capture_logs() as logs:
            assert cycle().status != "ok"
        events = [e for e in logs if e["event"] == "blofin_live_journal_current_read_failed"]
        assert len(events) == 1
        assert events[0]["error_type"] == type(error).__name__
        assert events[0].get("reason") == expected
        assert "SECRET-123" not in str(events[0]) and "4242" not in str(events[0])


def test_an_incomplete_backfill_window_counts_as_done(session: Session) -> None:
    _owner(session)
    cycle, clock = _cycle(session, _LiveClient({}), blofin_live_journal_backfill_days=20)
    log: list[tuple[Any, bool]] = []
    # An incomplete window reports no cursor and no capped endpoint: rows are already written.
    _scripted(cycle, lambda at, rec: _Report(cursor=rec), log)
    assert cycle().status == "ok"
    assert len(log) == 4 and cycle._queue == []
    clock["now"] = NOW + timedelta(minutes=10)
    log.clear()
    assert cycle().status == "ok"
    assert len(log) == 1  # nothing is retried


def test_a_failing_window_is_retried_a_bounded_number_of_times_then_skipped_and_paged(
    session: Session,
) -> None:
    _owner(session)
    paged: list[str] = []
    cycle, clock = _cycle(session, _LiveClient({}), blofin_live_journal_backfill_days=20)
    cycle._alert_window_skipped = lambda end: paged.append(end.isoformat())  # type: ignore[method-assign]
    bad = NOW - timedelta(days=12)
    log: list[tuple[Any, bool]] = []
    _scripted(
        cycle,
        lambda at, rec: RuntimeError("boom") if at == bad else _Report(),
        log,
    )
    attempts = []
    for minutes in (0, 10, 20, 30):
        clock["now"] = NOW + timedelta(minutes=minutes)
        log.clear()
        assert cycle().status == "ok"  # the current read is fine each time
        attempts.append(sum(at == bad for at, _ in log))
    # The 6-day window before it is read each cycle; the bad one is tried until its cap.
    assert attempts == [1, 1, 1, 0]
    assert len(paged) == 1
    assert bad not in cycle._queue and cycle._queue == []


def test_a_capped_window_resumes_next_cycle_after_a_failure(session: Session) -> None:
    _owner(session)
    cycle, clock = _cycle(session, _LiveClient({}), blofin_live_journal_backfill_days=20)
    state = {"fail": True}
    first = NOW - timedelta(days=6)

    def script(at: Any, rec: bool) -> Any:
        if at == first and state["fail"]:
            return _Report(cursor=False, capped=("/api/v1/trade/fills-history",))
        return _Report()

    log: list[tuple[Any, bool]] = []
    _scripted(cycle, script, log)
    assert cycle().status == "ok"
    assert [at for at, _ in log] == [NOW, first]  # stops at the capped window
    state["fail"] = False
    clock["now"] = NOW + timedelta(minutes=10)
    log.clear()
    assert cycle().status == "ok"
    assert [at for at, _ in log[1:]] == [NOW - timedelta(days=6 * k) for k in (1, 2, 3)]
    assert cycle._queue == []


def test_a_failed_current_read_marks_the_cycle_failed_and_backs_off(session: Session) -> None:
    _owner(session)
    cycle, _ = _cycle(session, _LiveClient({}))
    _scripted(cycle, lambda at, rec: RuntimeError("down"), [])
    outcome = cycle()
    assert outcome.status == "degraded"
    marker = _marker(session, LIVE_CYCLE)
    assert marker is not None and cycle_marker_ok(marker) is False
    assert marker.tags == ["mirror-cycle:failed"]
    assert cycle().status == "backing_off"


def test_a_long_outage_queues_the_gap_between_the_last_good_read_and_seven_days(
    session: Session,
) -> None:
    _owner(session)
    cycle, clock = _cycle(session, _LiveClient({}), blofin_live_journal_backfill_days=7)
    log: list[tuple[Any, bool]] = []
    _scripted(cycle, lambda at, rec: _Report(), log)
    assert cycle().status == "ok" and cycle._queue == []
    later = NOW + timedelta(days=3)
    clock["now"] = later
    log.clear()
    assert cycle().status == "ok"
    # Three days later the current window (4 days before NOW) still overlaps the last read.
    assert [at for at, _ in log] == [later]
    # Thirteen days after the first read the gap is wider than the current window.
    much_later = NOW + timedelta(days=13)
    clock["now"] = much_later
    log.clear()
    assert cycle().status == "ok"
    reads = [at for at, _ in log]
    assert reads[0] == much_later
    # Every instant from the last good read (3 days) to now is inside some window read.
    covered_from = min(at - timedelta(days=7) for at in reads)
    assert covered_from <= later - timedelta(days=1)


def test_live_mirror_status_reads_the_live_marker_only(session: Session) -> None:
    from app.services.blofin_demo_manual_mirror import live_mirror_status, record_mirror_cycle

    kwargs = {"organization_id": ORG, "user_id": USER}
    assert live_mirror_status(session, **kwargs) == ("never", None)
    # A demo marker never answers for the live mirror.
    record_mirror_cycle(session, outcome="ok", **kwargs)
    assert live_mirror_status(session, **kwargs)[0] == "never"
    for outcome, state in (
        ("ok", "ok"),
        ("incomplete", "incomplete"),
        ("page-cap", "page_cap"),
        ("failed", "failed"),
    ):
        record_mirror_cycle(session, outcome=outcome, account=LIVE_ACCOUNT, **kwargs)
        status, updated = live_mirror_status(session, **kwargs)
        assert status == state and updated is not None


# --- Live balance -------------------------------------------------------------------------

BALANCE = {
    "ts": "1700000000000",
    "totalEquity": "1234.56",
    "details": [
        {
            "currency": "USDT",
            "equity": "1230.5",
            "balance": "1200",
            "available": "1100.25",
            "frozen": "99.75",
            "isolatedUnrealizedPnl": "30.5",
        },
        {"currency": "btc", "equity": "0.001", "balance": "0.001", "available": "x"},
    ],
}


def test_live_balance_keeps_blofins_figures_and_never_invents_zero() -> None:
    from app.services.blofin_live_account import LiveBalanceError, parse_live_balance

    total, rows = parse_live_balance(BALANCE)
    assert total == "1234.56"
    assert rows[0] == {
        "asset": "USDT",
        "balance": "1200",
        "available": "1100.25",
        "equity": "1230.5",
        "frozen": "99.75",
        "unrealized_pnl": "30.5",
    }
    # A malformed figure is unknown (None), not zero; a missing one too.
    assert rows[1]["asset"] == "BTC" and rows[1]["available"] is None
    assert rows[1]["unrealized_pnl"] is None
    assert parse_live_balance([BALANCE])[0] == "1234.56"
    for bad in ({}, {"details": "x"}, {"details": [1]}, {"details": [{"equity": "1"}]}, None):
        with pytest.raises(LiveBalanceError):
            parse_live_balance(bad)


class _BalanceClient(_LiveClient):
    def __init__(self, bundle: Any, balance: Any) -> None:
        super().__init__(bundle)
        self.balance = balance

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        if path == "/api/v1/account/balance":
            assert method == "GET" and kwargs.get("signed") is True
            self.calls.append((method, path))
            if isinstance(self.balance, Exception):
                raise self.balance
            return self.balance
        return super().request(method, path, **kwargs)


def test_worker_stores_the_live_balance_and_a_failure_does_not_touch_the_journal(
    session: Session,
) -> None:
    from app.providers.exchange.errors import ExchangeUnavailableError
    from app.services.blofin_live_account import latest_live_balance

    _owner(session)
    client = _BalanceClient(_paths(_FIXTURE["long"]), BALANCE)
    cycle, clock = _cycle(session, client, blofin_live_journal_backfill_days=7)
    assert cycle().status == "ok"
    row = latest_live_balance(session, organization_id=ORG, user_id=USER)
    assert row is not None and row.total_equity_usd == "1234.56"
    assert row.balances[0]["available"] == "1100.25"
    assert row.last_read_status == "ok" and row.last_error is None
    assert row.last_failure_at is None
    # Next cycle the balance read fails: the stored figures stay, the journal still works,
    # and the row says the last read failed, when, and a fixed error token.
    client.balance = ExchangeUnavailableError("down")
    clock["now"] = NOW + timedelta(minutes=10)
    assert cycle().status == "ok"
    again = latest_live_balance(session, organization_id=ORG, user_id=USER)
    assert again is not None and again.total_equity_usd == "1234.56"
    assert _utc(again.captured_at) == NOW
    assert again.last_read_status == "failed"
    assert _utc(again.last_failure_at) == NOW + timedelta(minutes=10)
    assert _utc(again.last_attempt_at) == NOW + timedelta(minutes=10)
    assert again.last_error == "venue_unavailable"
    assert len(_trades(session, JournalTradeSource.BLOFIN_LIVE_MANUAL)) == 1
    # An exception's text never reaches the row: only a fixed token is stored.
    client.balance = RuntimeError("secret-key-abc leaked")
    clock["now"] = NOW + timedelta(minutes=20)
    assert cycle().status == "ok"
    leaked = latest_live_balance(session, organization_id=ORG, user_id=USER)
    assert leaked is not None and leaked.last_error == "read_error"
    # A good read clears the failed state and moves captured_at forward.
    client.balance = BALANCE
    clock["now"] = NOW + timedelta(minutes=30)
    assert cycle().status == "ok"
    healed = latest_live_balance(session, organization_id=ORG, user_id=USER)
    assert healed is not None and healed.last_read_status == "ok"
    assert healed.last_error is None
    assert _utc(healed.captured_at) == NOW + timedelta(minutes=30)
    assert _utc(healed.last_failure_at) == NOW + timedelta(minutes=20)


def _utc(value: Any) -> Any:
    from datetime import UTC

    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def test_a_first_balance_read_that_fails_is_recorded_without_figures(session: Session) -> None:
    from app.services.blofin_live_account import latest_live_balance, live_balance_view

    _owner(session)
    client = _BalanceClient(_paths(_FIXTURE["long"]), {"unexpected": True})
    cycle, _ = _cycle(session, client, blofin_live_journal_backfill_days=7)
    assert cycle().status == "ok"
    row = latest_live_balance(session, organization_id=ORG, user_id=USER)
    assert row is not None and row.captured_at is None and row.balances == []
    assert row.last_read_status == "failed" and row.last_error == "unexpected_response"
    view = live_balance_view(row, now=NOW, interval_seconds=300)
    assert view.available is False and view.read_status == "failed"
    assert view.stale is False and view.total_equity_usd is None


@pytest.mark.parametrize(
    ("key", "error"),
    [
        ({"readOnly": 0}, "key_refused"),
        (RuntimeError("venue down"), "key_refused"),
    ],
)
def test_a_refused_key_marks_the_last_balance_read_failed_and_keeps_the_figures(
    session: Session, key: Any, error: str
) -> None:
    from app.services.blofin_live_account import latest_live_balance
    from app.workers.blofin_live_journal import BloFinLiveJournalCycle

    _owner(session)
    client = _BalanceClient(_paths(_FIXTURE["long"]), BALANCE)
    good, _ = _cycle(session, client, blofin_live_journal_backfill_days=7)
    assert good().status == "ok"

    class _Refused(_BalanceClient):
        def request(self, method: str, path: str, **kwargs: Any) -> Any:
            if path == "/api/v1/user/query-apikey":
                self.calls.append((method, path))
                if isinstance(key, Exception):
                    raise key
                return key
            return super().request(method, path, **kwargs)

    refused = _Refused(_paths(_FIXTURE["long"]), BALANCE)
    later = NOW + timedelta(hours=1)
    cycle = BloFinLiveJournalCycle(
        _settings(**LIVE_KEYS),
        clock=lambda: later,
        client_factory=lambda _s: refused,
        session_factory=lambda: session,
        alert=lambda *_a: None,
    )
    assert cycle().status == "degraded"
    assert ("GET", "/api/v1/account/balance") not in refused.calls
    row = latest_live_balance(session, organization_id=ORG, user_id=USER)
    assert row is not None and row.total_equity_usd == "1234.56"
    assert _utc(row.captured_at) == NOW
    assert row.last_read_status == "failed" and row.last_error == error
    assert _utc(row.last_failure_at) == later


def test_a_transient_key_check_failure_marks_the_balance_venue_unavailable(
    session: Session,
) -> None:
    from app.providers.exchange.errors import ExchangeUnavailableError
    from app.services.blofin_live_account import latest_live_balance
    from app.workers.blofin_live_journal import BloFinLiveJournalCycle

    _owner(session)

    class _Down(_BalanceClient):
        def request(self, method: str, path: str, **kwargs: Any) -> Any:
            self.calls.append((method, path))
            raise ExchangeUnavailableError("503")

    cycle = BloFinLiveJournalCycle(
        _settings(**LIVE_KEYS),
        clock=lambda: NOW,
        client_factory=lambda _s: _Down(_paths(_FIXTURE["long"]), BALANCE),
        session_factory=lambda: session,
        alert=lambda *_a: pytest.fail("a transient failure must not page"),
    )
    session.close = lambda: None  # type: ignore[method-assign]
    assert cycle().error == "key_check_unavailable"
    row = latest_live_balance(session, organization_id=ORG, user_id=USER)
    assert row is not None and row.captured_at is None
    assert row.last_read_status == "failed" and row.last_error == "venue_unavailable"


def _store(session: Session, *, captured_at: Any = NOW, user_id: uuid.UUID = USER) -> None:
    from app.services.blofin_live_account import store_live_balance

    store_live_balance(
        session,
        organization_id=ORG,
        user_id=user_id,
        captured_at=captured_at,
        total_equity_usd="10",
        balances=[
            {
                "asset": "USDT",
                "balance": "10",
                "available": "10",
                "equity": "10",
                "frozen": None,
                "unrealized_pnl": None,
            }
        ],
    )


def test_live_account_route_is_owner_scoped_and_empty_before_a_read(session: Session) -> None:
    from types import SimpleNamespace

    from app.api.routes.journal import live_account_route

    settings = _settings()
    tenant = SimpleNamespace(organization_id=ORG, user_id=USER)
    never = live_account_route(tenant, session, settings)  # type: ignore[arg-type]
    assert never.available is False and never.read_status == "never"
    assert never.stale is False and never.captured_at is None
    _store(session, captured_at=datetime.now(UTC))
    result = live_account_route(tenant, session, settings)  # type: ignore[arg-type]
    assert result.available is True and result.total_equity_usd == "10"
    assert result.read_status == "ok" and result.stale is False
    assert result.stale_after_seconds == 2 * settings.blofin_live_journal_interval_seconds
    assert result.balances[0].asset == "USDT"
    other = SimpleNamespace(organization_id=ORG, user_id=uuid.uuid4())
    assert live_account_route(other, session, settings).available is False  # type: ignore[arg-type]


@pytest.mark.parametrize("interval", [60, 300, 900])
def test_figures_older_than_two_journal_intervals_are_stale(
    session: Session, interval: int
) -> None:
    from app.services.blofin_live_account import latest_live_balance, live_balance_view

    _store(session)
    row = latest_live_balance(session, organization_id=ORG, user_id=USER)
    limit = timedelta(seconds=2 * interval)
    fresh = live_balance_view(row, now=NOW + limit, interval_seconds=interval)
    assert fresh.stale is False and fresh.read_status == "ok"
    old = live_balance_view(row, now=NOW + limit + timedelta(seconds=1), interval_seconds=interval)
    assert old.stale is True and old.available is True
    # The figures are still returned, labelled stale, never dropped or zeroed.
    assert old.total_equity_usd == "10"
    assert old.captured_at is not None and _utc(old.captured_at) == NOW


def test_a_failed_read_after_a_good_one_reports_failed_with_the_last_good_time(
    session: Session,
) -> None:
    from app.services.blofin_live_account import (
        latest_live_balance,
        live_balance_view,
        record_live_balance_failure,
    )

    _store(session)
    record_live_balance_failure(
        session,
        organization_id=ORG,
        user_id=USER,
        attempted_at=NOW + timedelta(minutes=5),
        error="auth_rejected",
    )
    row = latest_live_balance(session, organization_id=ORG, user_id=USER)
    view = live_balance_view(row, now=NOW + timedelta(minutes=5), interval_seconds=300)
    assert view.read_status == "failed" and view.last_error == "auth_rejected"
    assert view.stale is False and view.available is True
    assert view.last_failure_at is not None
    assert _utc(view.last_failure_at) == NOW + timedelta(minutes=5)
    assert _utc(view.captured_at) == NOW


def test_balance_error_tokens_are_a_fixed_vocabulary() -> None:
    from app.providers.exchange.errors import (
        ExchangeAuthError,
        ExchangeRateLimitError,
        ExchangeUnavailableError,
    )
    from app.services.blofin_live_account import LiveBalanceError, balance_error_token

    assert balance_error_token(ExchangeAuthError("k")) == "auth_rejected"
    assert balance_error_token(ExchangeRateLimitError("k")) == "venue_unavailable"
    assert balance_error_token(ExchangeUnavailableError("k")) == "venue_unavailable"
    assert balance_error_token(LiveBalanceError("k")) == "unexpected_response"
    assert balance_error_token(KeyError("secret")) == "read_error"
