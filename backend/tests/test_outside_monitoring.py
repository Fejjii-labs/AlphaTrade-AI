"""Outside monitoring (audit item 5): heartbeat staleness, ``GET /health/deep``, incident alerts.

SQLite in memory stands in for Postgres; Telegram is a recording fake. No network.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Environment, Settings, TelegramInboundMode
from app.db.base import Base
from app.db.runtime_status import ControlledRuntimeStatusRow
from app.main import create_app
from app.persistence.runtime_status import (
    PAPER_WORKER_COMPONENT,
    RuntimeStatusWrite,
    publish_runtime_status,
)
from app.services import outside_monitoring as om
from app.services.paper_exit_monitor import ExitMonitorAlert

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
TOKEN = "123456:SECRET-TOKEN-VALUE"


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "environment": "local",
        "log_json": False,
        "execution_mode": "paper",
        "enable_real_trading": False,
        "rate_limit_use_redis": False,
        "market_data_cache_use_redis": False,
        "access_token_denylist_use_redis": False,
        "provider_mode": "mock",
        "market_data_provider": "mock",
        "telegram_bot_token": TOKEN,
        "telegram_chat_id": "424242",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def _factory() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _beat(factory: sessionmaker[Session], component: str, at: datetime) -> None:
    publish_runtime_status(
        factory,
        RuntimeStatusWrite(
            component=component, worker_id="w", heartbeat_at=at, activation_state="ok"
        ),
    )


def _down_factory() -> sessionmaker[Session]:
    def boom() -> Session:
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    return boom  # type: ignore[return-value]


@dataclass
class _Telegram:
    sent: list[ExitMonitorAlert]
    ok: bool = True

    def __call__(self, settings: Settings, alert: ExitMonitorAlert, **_: object) -> bool:
        self.sent.append(alert)
        return self.ok


@pytest.fixture
def telegram() -> _Telegram:
    return _Telegram(sent=[])


# --------------------------------------------------------------------------- staleness


def test_freshness_is_ok_inside_the_window_and_stale_after_it() -> None:
    assert om.freshness(NOW - timedelta(seconds=299), now=NOW, max_age_seconds=300) == "ok"
    assert om.freshness(NOW - timedelta(seconds=301), now=NOW, max_age_seconds=300) == "stale"
    assert om.freshness(None, now=NOW, max_age_seconds=300) == "missing"


def test_freshness_reads_naive_sqlite_timestamps_as_utc() -> None:
    naive = (NOW - timedelta(seconds=10)).replace(tzinfo=None)
    assert om.freshness(naive, now=NOW, max_age_seconds=300) == "ok"


def test_deep_health_fresh_worker_is_healthy() -> None:
    factory = _factory()
    _beat(factory, PAPER_WORKER_COMPONENT, NOW - timedelta(seconds=20))
    report = om.evaluate_deep_health(_settings(), now=NOW, rows=om.read_runtime_rows(factory))
    assert report.healthy
    assert report.failing == ()
    assert report.checks["database"] == "ok"
    assert report.checks["worker_heartbeat"] == "ok"
    # Not configured on this process and never reported by the worker: not checked.
    assert report.checks["blofin_demo"] == "disabled"
    assert report.checks["telegram_poll"] == "disabled"


def test_deep_health_stale_or_missing_heartbeat_fails() -> None:
    factory = _factory()
    _beat(factory, PAPER_WORKER_COMPONENT, NOW - timedelta(minutes=11))
    stale = om.evaluate_deep_health(_settings(), now=NOW, rows=om.read_runtime_rows(factory))
    assert stale.failing == ("worker_heartbeat_stale",)
    empty = om.evaluate_deep_health(_settings(), now=NOW, rows=om.read_runtime_rows(_factory()))
    assert empty.failing == ("worker_heartbeat_missing",)


def test_deep_health_threshold_comes_from_settings() -> None:
    factory = _factory()
    _beat(factory, PAPER_WORKER_COMPONENT, NOW - timedelta(minutes=6))
    rows = om.read_runtime_rows(factory)
    assert om.evaluate_deep_health(_settings(), now=NOW, rows=rows).healthy
    strict = _settings(deep_health_worker_max_age_seconds=300)
    assert om.evaluate_deep_health(strict, now=NOW, rows=rows).failing == (
        "worker_heartbeat_stale",
    )


def test_deep_health_database_down_fails_and_skips_the_rest() -> None:
    rows = om.read_runtime_rows(_down_factory())
    assert rows is None
    report = om.evaluate_deep_health(_settings(), now=NOW, rows=rows)
    assert report.failing == ("database_down",)
    assert report.checks["worker_heartbeat"] == "unknown"


def test_deep_health_checks_blofin_and_telegram_when_enabled_or_reported() -> None:
    factory = _factory()
    _beat(factory, PAPER_WORKER_COMPONENT, NOW)
    _beat(factory, om.TELEGRAM_POLL_OK_COMPONENT, NOW - timedelta(minutes=11))
    settings = _settings(blofin_demo_snapshot_sync_enabled=True)
    report = om.evaluate_deep_health(settings, now=NOW, rows=om.read_runtime_rows(factory))
    # BloFin enabled here but never succeeded; Telegram reported by the worker, then went quiet.
    assert report.failing == ("blofin_demo_missing", "telegram_poll_stale")
    _beat(factory, om.BLOFIN_DEMO_OK_COMPONENT, NOW - timedelta(minutes=1))
    _beat(factory, om.TELEGRAM_POLL_OK_COMPONENT, NOW - timedelta(seconds=5))
    polling = _settings(
        blofin_demo_snapshot_sync_enabled=True, telegram_inbound_mode=TelegramInboundMode.POLLING
    )
    assert om.evaluate_deep_health(polling, now=NOW, rows=om.read_runtime_rows(factory)).healthy


# --------------------------------------------------------------------------- GET /health/deep


_Deep = tuple[TestClient, list[sessionmaker[Session]]]


@pytest.fixture
def deep_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Deep]:
    holder: list[sessionmaker[Session]] = [_factory()]
    monkeypatch.setattr("app.db.session.get_session_factory", lambda: holder[0])
    app = create_app(settings=_settings(deep_health_alert_interval_seconds=0))
    with TestClient(app) as client:
        yield client, holder


def test_health_deep_returns_200_when_everything_is_fresh(deep_client: _Deep) -> None:
    client, holder = deep_client
    _beat(holder[0], PAPER_WORKER_COMPONENT, datetime.now(UTC))
    response = client.get("/health/deep")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["failing"] == []
    assert body["checks"]["database"] == "ok"
    assert response.headers["cache-control"] == "no-store"


def test_health_deep_returns_503_when_the_heartbeat_is_stale(deep_client: _Deep) -> None:
    client, holder = deep_client
    _beat(holder[0], PAPER_WORKER_COMPONENT, datetime.now(UTC) - timedelta(minutes=11))
    response = client.get("/health/deep")
    assert response.status_code == 503
    assert response.json()["failing"] == ["worker_heartbeat_stale"]


def test_health_deep_returns_503_when_the_database_is_down(deep_client: _Deep) -> None:
    client, holder = deep_client
    holder[0] = _down_factory()
    response = client.get("/health/deep")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "failing"
    assert body["failing"] == ["database_down"]
    # No internal detail: no exception text, DSN, token, chat id or worker id.
    text = response.text
    for leaked in ("connection refused", "SELECT", TOKEN, "424242", "sqlite", "worker_id"):
        assert leaked not in text
    assert set(body) == {"status", "failing", "checks", "timestamp"}


def test_health_deep_needs_no_auth(deep_client: _Deep) -> None:
    client, holder = deep_client
    _beat(holder[0], PAPER_WORKER_COMPONENT, datetime.now(UTC))
    assert client.get("/health/deep", headers={"Authorization": ""}).status_code == 200


# --------------------------------------------------------------------------- incident alerts


def _track(
    ledger: om.IncidentLedger, telegram: _Telegram, failing: bool, at: datetime
) -> om.IncidentResult:
    return om.track_incident(
        _settings(),
        key=om.WORKER_HEARTBEAT_INCIDENT,
        failing=failing,
        now=at,
        ledger=ledger,
        send=telegram,
    )


@pytest.mark.parametrize("kind", ["memory", "database"])
def test_one_alert_per_incident_then_one_recovery(kind: str, telegram: _Telegram) -> None:
    ledger: om.IncidentLedger = (
        om.MemoryIncidentLedger()
        if kind == "memory"
        else om.RuntimeStatusIncidentLedger(_factory())
    )
    results = [
        _track(ledger, telegram, failing, NOW + timedelta(minutes=i))
        for i, failing in enumerate([False, True, True, True, False, False, True, False])
    ]
    assert results == [None, "alerted", None, None, "recovered", None, "alerted", "recovered"]
    codes = [alert.code for alert in telegram.sent]
    assert codes == [
        "worker_heartbeat_incident",
        "worker_heartbeat_recovered",
        "worker_heartbeat_incident",
        "worker_heartbeat_recovered",
    ]
    # Each incident has its own dedup key, so a second incident is not swallowed.
    assert telegram.sent[0].fields["dedup_key"] != telegram.sent[2].fields["dedup_key"]
    assert "about 3 min" in telegram.sent[1].message
    for alert in telegram.sent:
        assert TOKEN not in alert.message and "424242" not in alert.message


def test_two_api_processes_share_one_incident(telegram: _Telegram) -> None:
    factory = _factory()
    first, second = om.RuntimeStatusIncidentLedger(factory), om.RuntimeStatusIncidentLedger(factory)
    assert _track(first, telegram, True, NOW) == "alerted"
    assert _track(second, telegram, True, NOW + timedelta(seconds=1)) is None
    assert _track(second, telegram, False, NOW + timedelta(minutes=2)) == "recovered"
    assert _track(first, telegram, False, NOW + timedelta(minutes=3)) is None
    assert len(telegram.sent) == 2


def test_a_failed_send_is_retried_on_the_next_check(telegram: _Telegram) -> None:
    ledger = om.MemoryIncidentLedger()
    telegram.ok = False
    assert _track(ledger, telegram, True, NOW) is None
    telegram.ok = True
    assert _track(ledger, telegram, True, NOW + timedelta(minutes=1)) == "alerted"
    assert len(telegram.sent) == 2


def test_api_watch_alerts_on_a_stale_heartbeat_and_on_recovery(telegram: _Telegram) -> None:
    factory = _factory()
    settings = _settings()
    _beat(factory, PAPER_WORKER_COMPONENT, NOW - timedelta(minutes=11))
    watch = om.watch_worker_heartbeat_once
    assert watch(settings, now=NOW, factory=factory, send=telegram) == "alerted"
    assert watch(settings, now=NOW + timedelta(minutes=1), factory=factory, send=telegram) is None
    _beat(factory, PAPER_WORKER_COMPONENT, NOW + timedelta(minutes=2))
    later = NOW + timedelta(minutes=2, seconds=5)
    assert watch(settings, now=later, factory=factory, send=telegram) == "recovered"
    assert [a.code for a in telegram.sent] == [
        "worker_heartbeat_incident",
        "worker_heartbeat_recovered",
    ]


def test_api_watch_does_nothing_while_its_own_database_is_down(telegram: _Telegram) -> None:
    result = om.watch_worker_heartbeat_once(
        _settings(), now=NOW, factory=_down_factory(), send=telegram
    )
    assert result is None
    assert telegram.sent == []


def test_new_alert_codes_reach_telegram_by_default() -> None:
    from app.services.safety_alerts import safety_alert_telegram_allowed

    settings = _settings()
    for key in (
        om.WORKER_HEARTBEAT_INCIDENT,
        om.WORKER_DATABASE_INCIDENT,
        om.WORKER_BLOFIN_INCIDENT,
    ):
        text = om.INCIDENT_TEXTS[key]
        assert safety_alert_telegram_allowed(settings, text.alert_code)
        assert safety_alert_telegram_allowed(settings, text.recovered_code)


# --------------------------------------------------------------------------- blips do not page


def test_default_alert_windows_are_about_ten_minutes() -> None:
    settings = _settings()
    assert settings.deep_health_worker_max_age_seconds == 600
    # The database streak counts worker loops (15 s poll): 40 x 15 s = 10 min.
    assert settings.paper_worker_db_failure_alert_loops == 40
    # The BloFin streak counts demo reads, which back off after a failure (see below).
    assert settings.paper_worker_blofin_failure_alert_loops == 4


def test_env_vars_still_override_the_alert_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEP_HEALTH_WORKER_MAX_AGE_SECONDS", "300")
    monkeypatch.setenv("PAPER_WORKER_DB_FAILURE_ALERT_LOOPS", "5")
    monkeypatch.setenv("PAPER_WORKER_BLOFIN_FAILURE_ALERT_LOOPS", "3")
    settings = _settings()
    assert settings.deep_health_worker_max_age_seconds == 300
    assert settings.paper_worker_db_failure_alert_loops == 5
    assert settings.paper_worker_blofin_failure_alert_loops == 3


def test_a_restart_or_deploy_gap_of_a_few_minutes_does_not_page(telegram: _Telegram) -> None:
    # 17 Dec 2026: the heartbeat alert paged at 16:07 and recovered at 16:10 CET. With
    # the old 5 min limit a worker gap of about 8 minutes (deploy/restart plus a slow
    # first loop) opened an incident; the API checks every minute.
    factory = _factory()
    settings = _settings()
    _beat(factory, PAPER_WORKER_COMPONENT, NOW)
    for minute in range(1, 10):
        at = NOW + timedelta(minutes=minute)
        assert (
            om.watch_worker_heartbeat_once(settings, now=at, factory=factory, send=telegram) is None
        )
    _beat(factory, PAPER_WORKER_COMPONENT, NOW + timedelta(minutes=9, seconds=30))
    after = NOW + timedelta(minutes=10)
    assert (
        om.watch_worker_heartbeat_once(settings, now=after, factory=factory, send=telegram) is None
    )
    assert telegram.sent == []
    # A sustained outage still pages: no heartbeat for more than 10 minutes.
    late = NOW + timedelta(minutes=20)
    assert om.watch_worker_heartbeat_once(settings, now=late, factory=factory, send=telegram) == (
        "alerted"
    )


def test_database_failures_page_only_after_about_ten_minutes(telegram: _Telegram) -> None:
    settings = _settings()
    streak = om.LoopFailureStreak(
        settings,
        key=om.WORKER_DATABASE_INCIDENT,
        threshold=settings.paper_worker_db_failure_alert_loops,
        send=telegram,
    )
    # Five minutes of failed writes at the 15 s loop, then a success: nothing sent.
    for i in range(20):
        assert streak.observe(False, NOW + timedelta(seconds=15 * i)) is None
    assert streak.observe(True, NOW + timedelta(minutes=5)) is None
    assert telegram.sent == []
    results = [streak.observe(False, NOW + timedelta(minutes=6, seconds=15 * i)) for i in range(40)]
    assert results == [None] * 39 + ["alerted"]


def test_blofin_failures_page_only_after_about_ten_minutes(telegram: _Telegram) -> None:
    from app.workers.blofin_demo_snapshot import _BACKOFF_CAP_SECONDS

    settings = _settings()
    streak = om.LoopFailureStreak(
        settings,
        key=om.WORKER_BLOFIN_INCIDENT,
        threshold=settings.paper_worker_blofin_failure_alert_loops,
        send=telegram,
    )
    # A failed read backs off 2, 4, 8, 16 x the 45 s sync interval before the next read.
    interval = settings.blofin_demo_snapshot_sync_seconds
    offsets = [0]
    for failures in range(1, 4):
        offsets.append(offsets[-1] + min(_BACKOFF_CAP_SECONDS, interval * 2 ** min(failures, 4)))
    results = [streak.observe(False, NOW + timedelta(seconds=s)) for s in offsets]
    assert results == [None, None, None, "alerted"]
    # The third failed read is 4.5 minutes in (the old default paged there); the fourth
    # is 10.5 minutes in.
    assert offsets[2] == 270
    assert offsets[3] == 630


# --------------------------------------------------------------------------- worker side


def test_worker_alerts_after_n_failed_database_loops_then_recovers(telegram: _Telegram) -> None:
    streak = om.LoopFailureStreak(
        _settings(), key=om.WORKER_DATABASE_INCIDENT, threshold=3, send=telegram
    )
    outcomes = [streak.observe(False, NOW + timedelta(seconds=15 * i)) for i in range(5)]
    assert outcomes == [None, None, "alerted", None, None]
    assert streak.observe(True, NOW + timedelta(minutes=2)) == "recovered"
    assert streak.observe(True, NOW + timedelta(minutes=3)) is None
    # Two failures then a success: below the threshold, no alert at all.
    streak.observe(False, NOW + timedelta(minutes=4))
    streak.observe(False, NOW + timedelta(minutes=5))
    assert streak.observe(True, NOW + timedelta(minutes=6)) is None
    assert [a.code for a in telegram.sent] == [
        "worker_database_unreachable",
        "worker_database_recovered",
    ]


def test_heartbeat_wrapper_counts_failed_heartbeat_writes(
    monkeypatch: pytest.MonkeyPatch, telegram: _Telegram
) -> None:
    from app.services import worker_heartbeat

    published: list[bool] = []
    monkeypatch.setattr(
        worker_heartbeat,
        "publish_paper_worker_heartbeat",
        lambda *a, **k: published[-1] if published else True,
    )
    streak = om.LoopFailureStreak(
        _settings(), key=om.WORKER_DATABASE_INCIDENT, threshold=2, send=telegram
    )
    clock = iter(NOW + timedelta(seconds=i) for i in range(100))
    cycle = worker_heartbeat.watch_cycle_with_heartbeat(
        _settings(), lambda: "done", now=lambda: next(clock), database_streak=streak
    )
    published.append(False)
    cycle()
    cycle()
    published.append(True)
    cycle()
    assert [a.code for a in telegram.sent] == [
        "worker_database_unreachable",
        "worker_database_recovered",
    ]


@dataclass(frozen=True)
class _Outcome:
    status: str
    error: str = ""


def test_blofin_reachability_alerts_once_and_stamps_success(telegram: _Telegram) -> None:
    factory = _factory()
    outcomes = iter(
        [
            _Outcome("degraded", "snapshot_unavailable"),
            _Outcome("backing_off", "snapshot_backoff"),  # not an attempt: streak unchanged
            _Outcome("degraded", "snapshot_sync_failed"),
            _Outcome("degraded", "snapshot_unavailable"),
            _Outcome("degraded", "snapshot_unavailable"),
            _Outcome("ok"),
        ]
    )
    times = iter(NOW + timedelta(minutes=i) for i in range(10))
    wrapped = om.BloFinDemoReachability(
        lambda: next(outcomes),
        streak=om.LoopFailureStreak(
            _settings(), key=om.WORKER_BLOFIN_INCIDENT, threshold=3, send=telegram
        ),
        stamp=om.SuccessStamp(om.BLOFIN_DEMO_OK_COMPONENT, factory=factory),
        clock=lambda: next(times),
    )
    for _ in range(6):
        wrapped()
    assert [a.code for a in telegram.sent] == [
        "worker_blofin_demo_unreachable",
        "worker_blofin_demo_recovered",
    ]
    rows = om.read_runtime_rows(factory)
    assert rows is not None
    stamped = rows[om.BLOFIN_DEMO_OK_COMPONENT]
    assert isinstance(stamped, ControlledRuntimeStatusRow)
    # The clock is read once per BloFin attempt (4 failures, then the success); not on backoff.
    assert stamped.heartbeat_at.replace(tzinfo=UTC) == NOW + timedelta(minutes=4)


def test_success_stamp_is_throttled_and_never_raises() -> None:
    factory = _factory()
    stamp = om.SuccessStamp(om.TELEGRAM_POLL_OK_COMPONENT, factory=factory, min_interval_seconds=30)
    assert stamp.mark(NOW) is True
    assert stamp.mark(NOW + timedelta(seconds=10)) is False
    assert stamp.mark(NOW + timedelta(seconds=31)) is True
    assert stamp.mark(None) is False
    broken = om.SuccessStamp(om.TELEGRAM_POLL_OK_COMPONENT, factory=_down_factory())
    assert broken.mark(NOW) is False


def test_boot_clears_success_stamps_of_parts_the_worker_does_not_run() -> None:
    factory = _factory()
    _beat(factory, om.BLOFIN_DEMO_OK_COMPONENT, NOW)
    _beat(factory, om.TELEGRAM_POLL_OK_COMPONENT, NOW)
    om.clear_unused_success_stamps(factory, running={om.TELEGRAM_POLL_OK_COMPONENT})
    rows = om.read_runtime_rows(factory)
    assert rows is not None
    assert om.BLOFIN_DEMO_OK_COMPONENT not in rows
    assert om.TELEGRAM_POLL_OK_COMPONENT in rows


def test_supervisor_loop_survives_an_error_outside_the_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers.paper_worker import CycleOutcome, PaperWorkerSupervisor

    supervisor = PaperWorkerSupervisor(
        watcher_cycle=lambda: CycleOutcome("ok"),
        telegram_cycle=lambda: CycleOutcome("ok"),
        poll_seconds=0,
    )
    calls: list[int] = []
    original = supervisor._succeed

    def flaky(component, outcome) -> None:  # type: ignore[no-untyped-def]
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("bug in bookkeeping")
        if len(calls) >= 3:
            supervisor._stop.set()
        original(component, outcome)

    monkeypatch.setattr(supervisor, "_succeed", flaky)
    supervisor._loop(supervisor._watcher)  # used to end the thread on the first error
    assert len(calls) == 3
    assert supervisor.snapshot().watcher.last_error == ""


async def test_heartbeat_watch_runs_on_deployed_apis_only() -> None:
    assert om.start_heartbeat_watch(_settings()) is None  # local
    assert om.start_heartbeat_watch(_settings(deep_health_alert_interval_seconds=0)) is None
    # model_copy skips the staging deployment validators; only the flag matters here.
    staging = _settings().model_copy(update={"environment": Environment.STAGING})
    task = om.start_heartbeat_watch(staging)
    assert task is not None
    await om.stop_heartbeat_watch(task)
    assert task.cancelled()
