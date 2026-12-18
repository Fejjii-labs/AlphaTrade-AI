"""Outage pages wait for 30 minutes of continuous failure (Sofien, 18 Dec 2026).

Every outage path is driven by a fake clock through the same four scenarios:
failing for 29 minutes sends nothing; 30 minutes or more sends exactly one alert;
a recovery after that alert sends one "back to normal"; a recovery before 30
minutes sends nothing. Trade alerts are not outage alerts and are not covered here.
SQLite in memory stands in for Postgres; Telegram is a recording fake. No network.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.db.base import Base
from app.persistence.runtime_status import (
    PAPER_EXIT_MONITOR_COMPONENT,
    PAPER_WORKER_COMPONENT,
    RuntimeStatusWrite,
    publish_runtime_status,
)
from app.services import outside_monitoring as om
from app.services.paper_exit_monitor import ExitMonitorAlert
from app.telegram_activation.errors import TelegramActivationError
from app.workers.paper_worker import CycleOutcome, PaperWorkerSupervisor

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "_env_file": None,
        "environment": "local",
        "telegram_bot_token": "123456:SECRET-TOKEN-VALUE",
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
            component=component, worker_id="w", heartbeat_at=at, activation_state="running"
        ),
    )


@dataclass
class _Telegram:
    sent: list[ExitMonitorAlert] = field(default_factory=list)

    def __call__(self, settings: Settings, alert: ExitMonitorAlert, **_: object) -> bool:
        self.sent.append(alert)
        return True


# --------------------------------------------------------------------------- settings


def test_one_setting_defaults_to_thirty_minutes_and_env_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings(_env_file=None).outage_alert_min_seconds == 1800
    monkeypatch.setenv("OUTAGE_ALERT_MIN_SECONDS", "2400")
    assert Settings(_env_file=None).outage_alert_min_seconds == 2400


def test_deprecated_loop_count_settings_still_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    # Old Render env vars must not break boot; they no longer decide when a page goes out.
    monkeypatch.setenv("PAPER_WORKER_DB_FAILURE_ALERT_LOOPS", "5")
    monkeypatch.setenv("PAPER_WORKER_BLOFIN_FAILURE_ALERT_LOOPS", "3")
    monkeypatch.setenv("PAPER_WORKER_TELEGRAM_FAILURE_PAGE_MINUTES", "10")
    settings = Settings(_env_file=None)
    assert settings.paper_worker_db_failure_alert_loops == 5
    assert settings.outage_alert_min_seconds == 1800


# --------------------------------------------------------------------------- path harness


class _Path(Protocol):
    """One outage alert path. ``step`` observes the service at ``at``."""

    def step(self, *, failing: bool, at: datetime) -> None: ...

    def alerts(self) -> list[str]: ...

    def recoveries(self) -> list[str]: ...


class _StreakPath:
    """Worker database / BloFin demo streak (in-memory incident in the worker)."""

    def __init__(self, key: str) -> None:
        self.telegram = _Telegram()
        self.streak = om.LoopFailureStreak(_settings(), key=key, send=self.telegram)
        self._text = om.INCIDENT_TEXTS[key]

    def step(self, *, failing: bool, at: datetime) -> None:
        self.streak.observe(not failing, at)

    def alerts(self) -> list[str]:
        return [a.code for a in self.telegram.sent if a.code == self._text.alert_code]

    def recoveries(self) -> list[str]:
        return [a.code for a in self.telegram.sent if a.code == self._text.recovered_code]


class _ApiWatchPath:
    """API-side heartbeat watch: the worker stops writing its heartbeat row."""

    def __init__(self) -> None:
        self.telegram = _Telegram()
        self.factory = _factory()
        self.settings = _settings()
        _beat(self.factory, PAPER_WORKER_COMPONENT, T0)

    def step(self, *, failing: bool, at: datetime) -> None:
        if not failing:
            _beat(self.factory, PAPER_WORKER_COMPONENT, at)
        om.watch_worker_heartbeat_once(
            self.settings, now=at, factory=self.factory, send=self.telegram
        )

    def alerts(self) -> list[str]:
        return [a.code for a in self.telegram.sent if a.code == "worker_heartbeat_incident"]

    def recoveries(self) -> list[str]:
        return [a.code for a in self.telegram.sent if a.code == "worker_heartbeat_recovered"]


class _RouteHeartbeatPath:
    """``GET /health/paper-worker`` paging of the worker or exit-monitor heartbeat."""

    def __init__(self, component: str) -> None:
        self.telegram = _Telegram()
        self.factory = _factory()
        self.settings = _settings()
        self.component = component
        _beat(self.factory, PAPER_WORKER_COMPONENT, T0)
        _beat(self.factory, PAPER_EXIT_MONITOR_COMPONENT, T0)

    def step(self, *, failing: bool, at: datetime) -> None:
        if not failing:
            _beat(self.factory, self.component, at)
        other = (
            PAPER_EXIT_MONITOR_COMPONENT
            if self.component == PAPER_WORKER_COMPONENT
            else PAPER_WORKER_COMPONENT
        )
        _beat(self.factory, other, at)
        rows = om.read_runtime_rows(self.factory)
        assert rows is not None
        om.page_route_heartbeats(
            self.settings,
            now=at,
            rows=rows,
            factory=self.factory,
            exit_monitor_expected=True,
            stale_after_seconds=90,
            send=self.telegram,
        )

    def _key(self) -> str:
        return (
            om.WORKER_HEARTBEAT_INCIDENT
            if self.component == PAPER_WORKER_COMPONENT
            else om.EXIT_MONITOR_HEARTBEAT_INCIDENT
        )

    def alerts(self) -> list[str]:
        code = om.INCIDENT_TEXTS[self._key()].alert_code
        return [a.code for a in self.telegram.sent if a.code == code]

    def recoveries(self) -> list[str]:
        code = om.INCIDENT_TEXTS[self._key()].recovered_code
        return [a.code for a in self.telegram.sent if a.code == code]


def _db_down() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("the database system is shutting down"))


class _SupervisorPath:
    """A supervised worker component failing (Telegram polling, database, any error)."""

    def __init__(self, component: str, error: Callable[[], BaseException] | None) -> None:
        self.now = T0
        self.paged: list[tuple[str, int, str]] = []
        self.back: list[tuple[str, timedelta]] = []
        self.sup = PaperWorkerSupervisor(
            watcher_cycle=lambda: CycleOutcome(status="ok"),
            telegram_cycle=lambda: CycleOutcome(status="ok"),
            clock=lambda: self.now,
            on_failing=lambda name, streak, err: self.paged.append((name, streak, err)),
            on_recovered=lambda name, failed_for: self.back.append((name, failed_for)),
            outage_page_after_seconds=1800,
        )
        if component == "exit_monitor":
            self.sup.attach_exit_monitor(
                lambda: CycleOutcome(status="ok"), poll_seconds=15.0, request_stop=lambda: None
            )
            self.comp = self.sup._exit_monitor
        else:
            self.comp = getattr(self.sup, f"_{component}")
        self.error = error

    def step(self, *, failing: bool, at: datetime) -> None:
        self.now = at
        if self.error is None:
            # Not scanning: the watcher cycle runs but every scan is refused.
            outcome = (
                CycleOutcome(status="refused", error="activation_disarmed")
                if failing
                else CycleOutcome(status="running", record_scan=True)
            )
            self.sup._succeed(self.comp, outcome)  # type: ignore[arg-type]
        elif failing:
            self.sup._fail(self.comp, self.error())  # type: ignore[arg-type]
        else:
            self.sup._succeed(self.comp, CycleOutcome(status="running", record_scan=True))  # type: ignore[arg-type]

    def alerts(self) -> list[str]:
        return [name for name, _, _ in self.paged]

    def recoveries(self) -> list[str]:
        return [name for name, _ in self.back]


def _telegram_error() -> BaseException:
    return TelegramActivationError("Telegram getUpdates failed.", reason="transport_failure")


PATHS: dict[str, Callable[[], _Path]] = {
    "worker_database_streak": lambda: _StreakPath(om.WORKER_DATABASE_INCIDENT),
    "worker_blofin_streak": lambda: _StreakPath(om.WORKER_BLOFIN_INCIDENT),
    "api_heartbeat_watch": _ApiWatchPath,
    "route_worker_heartbeat": lambda: _RouteHeartbeatPath(PAPER_WORKER_COMPONENT),
    "route_exit_monitor_heartbeat": lambda: _RouteHeartbeatPath(PAPER_EXIT_MONITOR_COMPONENT),
    "supervisor_telegram_poll": lambda: _SupervisorPath("telegram", _telegram_error),
    "supervisor_database": lambda: _SupervisorPath("watcher", _db_down),
    "supervisor_other_error": lambda: _SupervisorPath("watcher", lambda: RuntimeError("boom")),
    "supervisor_exit_monitor": lambda: _SupervisorPath("exit_monitor", lambda: ValueError("x")),
    "supervisor_watcher_not_scanning": lambda: _SupervisorPath("watcher", None),
}


def _fail_for(
    path: _Path, minutes: int, *, every: timedelta = MIN, start: datetime = T0
) -> datetime:
    """Fail from ``start`` through T0 + ``minutes``, checking every ``every``.

    T0 is the first failure: the last success (or heartbeat) is at T0.
    """

    at = start
    while at <= T0 + timedelta(minutes=minutes):
        path.step(failing=True, at=at)
        at += every
    return at - every


@pytest.mark.parametrize("name", sorted(PATHS))
def test_29_minutes_of_failure_sends_nothing(name: str) -> None:
    path = PATHS[name]()
    _fail_for(path, 29, every=timedelta(seconds=15))
    assert path.alerts() == []
    assert path.recoveries() == []


@pytest.mark.parametrize("name", sorted(PATHS))
def test_30_minutes_or_more_sends_exactly_one_alert(name: str) -> None:
    path = PATHS[name]()
    last = _fail_for(path, 30, every=timedelta(seconds=15))
    assert len(path.alerts()) == 1
    # Still failing much later: still exactly one page for this incident.
    _fail_for(path, 120, every=timedelta(seconds=30), start=last + timedelta(seconds=30))
    assert len(path.alerts()) == 1
    assert path.recoveries() == []


@pytest.mark.parametrize("name", sorted(PATHS))
def test_recovery_after_the_alert_sends_one_back_to_normal(name: str) -> None:
    path = PATHS[name]()
    last = _fail_for(path, 35)
    assert len(path.alerts()) == 1
    for i in range(1, 4):
        path.step(failing=False, at=last + i * MIN)
    assert len(path.recoveries()) == 1
    assert len(path.alerts()) == 1


@pytest.mark.parametrize("name", sorted(PATHS))
def test_recovery_before_30_minutes_sends_nothing(name: str) -> None:
    path = PATHS[name]()
    last = _fail_for(path, 29)
    for i in range(1, 4):
        path.step(failing=False, at=last + i * MIN)
    # A second short outage right after does not add up with the first one.
    restart = last + 5 * MIN
    for i in range(20):
        path.step(failing=True, at=restart + i * MIN)
    path.step(failing=False, at=restart + 21 * MIN)
    assert path.alerts() == []
    assert path.recoveries() == []


# --------------------------------------------------------------------------- loop counts are not time


def test_blofin_backoff_pages_on_the_first_failed_read_past_30_minutes() -> None:
    from app.workers.blofin_demo_snapshot import _BACKOFF_CAP_SECONDS

    settings = _settings()
    telegram = _Telegram()
    streak = om.LoopFailureStreak(settings, key=om.WORKER_BLOFIN_INCIDENT, send=telegram)
    # Failed reads back off 2, 4, 8, ... x the 45 s interval, capped: a read count is not a time.
    interval = settings.blofin_demo_snapshot_sync_seconds
    offsets = [0.0]
    for failures in range(1, 12):
        offsets.append(offsets[-1] + min(_BACKOFF_CAP_SECONDS, interval * 2 ** min(failures, 4)))
    results = [streak.observe(False, T0 + timedelta(seconds=s)) for s in offsets]
    first = results.index("alerted")
    assert offsets[first] >= 1800
    assert offsets[first - 1] < 1800
    assert results.count("alerted") == 1


def test_database_streak_ignores_the_old_loop_count() -> None:
    # 40 loops at the 15 s poll (the old 10-minute page) is no longer enough.
    telegram = _Telegram()
    streak = om.LoopFailureStreak(
        _settings(paper_worker_db_failure_alert_loops=40),
        key=om.WORKER_DATABASE_INCIDENT,
        send=telegram,
    )
    for i in range(41):
        assert streak.observe(False, T0 + timedelta(seconds=15 * i)) is None
    assert telegram.sent == []


def test_api_watch_pages_a_missing_heartbeat_row_after_30_minutes() -> None:
    telegram = _Telegram()
    factory = _factory()
    settings = _settings()
    watch = om.watch_worker_heartbeat_once
    for minute in range(30):
        assert watch(settings, now=T0 + minute * MIN, factory=factory, send=telegram) is None
    assert watch(settings, now=T0 + 30 * MIN, factory=factory, send=telegram) == "alerted"
    assert [a.code for a in telegram.sent] == ["worker_heartbeat_incident"]


def test_route_and_api_watch_share_one_worker_heartbeat_incident() -> None:
    telegram = _Telegram()
    factory = _factory()
    settings = _settings()
    _beat(factory, PAPER_WORKER_COMPONENT, T0)
    _beat(factory, PAPER_EXIT_MONITOR_COMPONENT, T0 + 40 * MIN)
    at = T0 + 31 * MIN
    rows = om.read_runtime_rows(factory)
    assert rows is not None
    om.page_route_heartbeats(
        settings,
        now=at,
        rows=rows,
        factory=factory,
        exit_monitor_expected=False,
        stale_after_seconds=90,
        send=telegram,
    )
    om.watch_worker_heartbeat_once(settings, now=at + MIN, factory=factory, send=telegram)
    assert [a.code for a in telegram.sent] == ["worker_heartbeat_incident"]


def test_market_data_starved_waits_for_the_outage_window(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.market_contracts.adapters import request_budget
    from app.services import market_ban_visibility as mbv

    pages: list[str] = []
    monkeypatch.setattr(
        "app.services.worker_heartbeat.raise_prepared_alert",
        lambda settings, alert, **_: pages.append(alert.code) or True,
    )
    publisher = mbv.MarketBanPublisher(_settings(), _factory())
    monkeypatch.setattr(request_budget, "_STARVED_SINCE", T0.timestamp())
    publisher._check_starved(T0 + 29 * MIN)
    assert pages == []
    publisher._check_starved(T0 + 30 * MIN)
    publisher._check_starved(T0 + 45 * MIN)
    assert pages == ["market_data_starved"]


def test_page_text_states_the_configured_window(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers import paper_worker

    sent: list[ExitMonitorAlert] = []
    monkeypatch.setattr(
        "app.services.safety_alerts.deliver_safety_alert",
        lambda settings, alert, **kw: sent.append(alert) or True,
    )
    settings = _settings()
    paper_worker.page_component_failing(settings, "telegram", 31, "TelegramActivationError: x")
    paper_worker.page_component_failing(settings, "watcher", 99, "OperationalError: x")
    assert all("at least 30 minutes" in alert.message for alert in sent)
    assert "5 minutes" not in sent[1].message
